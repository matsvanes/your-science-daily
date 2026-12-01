"""Listening test: the same two passages from a full-text test episode, read
by Kokoro (what the daily run uses) and by open GPU voice models on Modal -
which clone the same two Kokoro voices, so what differs is the engine, not
the voice.

    ~/.venvs/modal/bin/modal run tools/tts_listening_test.py               # all
    ~/.venvs/modal/bin/modal run tools/tts_listening_test.py --only breeze

Modal refuses an app with GPU functions until the account has a payment
method (the free monthly credit still applies). Without one, run the CPU
parts only - the Kokoro baseline, plus a check that the GPU images build:

    NEURONEWS_TTS_CPU_ONLY=1 ~/.venvs/modal/bin/modal run tools/tts_listening_test.py

Writes one WAV per engine and passage to ~/Downloads/NeuroNews-voices/ and
prints how long synthesis took, to estimate the GPU cost of a whole
episode. Model weights are cached in the Modal volume "neuronews-tts-cache",
so only the first run downloads them. GPU functions need a payment method
on the Modal account (the free monthly credit still applies). Nothing here
touches the pipeline.
"""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import time
import wave
from pathlib import Path

import modal

# From the 2026-10-17 full-text test episode: an in-depth segment's opening
# (acronyms and numbers included, on purpose) and a quick mention.
PASSAGES = {
    "in-depth": (
        "Multilayer MEG source modelling enables depth-resolved laminar inference in humans, published in Nature "
        "communications, by Maciej J Szul and James J Bonaiuto. Neural dynamics at the laminar level are critical for "
        "cortical computation, yet non-invasive methods in humans have been limited to coarse deep versus superficial "
        "distinctions. This gap matters because understanding how information flows across cortical layers, such as "
        "feedforward versus feedback signaling, is essential for linking human neuroimaging to invasive "
        "electrophysiology and for probing mechanisms of perception, cognition, and disease. Without depth-resolved "
        "inference, we cannot test whether canonical microcircuit models operate in humans as they do in animals, "
        "limiting our ability to interpret MEG and EEG signals at the level of cortical computation. To address this, "
        "the authors developed a multilayer high-precision MEG framework. They began by generating subject-specific "
        "cortical surfaces from MRI using FreeSurfer, creating 11 equidistant layers between the pial and white matter "
        "boundaries to sample cortical depth. For each layer, they constructed a forward model and performed source "
        "reconstruction using multiple sparse priors inversion within a 50 ms Hann window centered on the simulated or "
        "empirical peak."
    ),
    "quick-mention": (
        "Highly stretchable, hair-compatible multichannel neural interface with time-stable hydrogel for high-fidelity "
        "long-term EEG sensing, published in Science advances, by Ju-Chun Hsieh and Huiliang Wang. MindStretcH is a "
        "stretchable EEG sensor that works through hair and repeated use. It uses kirigami mesh, liquid metal "
        "interconnects, and hydrogel electrodes. The system maintained signal quality over long-term motor-imagery "
        "tests. No decline in recording stability was observed. It supports reliable brain-computer interface use in "
        "varied settings. This could enable durable, at-home neural monitoring."
    ),
}
# The daily episode alternates a female and a male narrator.
VOICE_FOR_PASSAGE = {"in-depth": "female", "quick-mention": "male"}
KOKORO_VOICES = {"female": "bf_emma", "male": "bm_george"}
REFERENCE_TEXT = (
    "Welcome back. Today we're looking at three new studies on how the brain keeps track of time, "
    "and what they mean for the way we measure neural activity."
)
SAMPLE_RATE = 24_000
MODAL_GPU_DOLLARS_PER_HOUR = {"L4": 0.80, "A100-80GB": 2.50, "H100": 3.95}
DRAMA_SAMPLE_RATE = 44_100

GPU = os.environ.get("NEURONEWS_TTS_CPU_ONLY") != "1"

app = modal.App("neuronews-tts-test")
cache = modal.Volume.from_name("neuronews-tts-cache", create_if_missing=True)

kokoro_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("espeak-ng")
    # CPU torch first, as daily.yml installs it.
    .pip_install("torch", index_url="https://download.pytorch.org/whl/cpu")
    .pip_install("kokoro==0.9.4", "soundfile", "numpy")
)

drama_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git", "ffmpeg", "libsndfile1")
    .pip_install("uv")
    .run_commands(
        "uv pip install --system vllm==0.31.0 hf_transfer requests",
        "uv pip install --system git+https://github.com/vllm-project/vllm-omni.git",
    )
    .env({"HF_HOME": "/cache/hf", "HF_HUB_ENABLE_HF_TRANSFER": "1"})
)

breeze_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("git", "ffmpeg", "libsndfile1", "sox")
    .run_commands(
        "git clone --depth 1 https://github.com/breezeblue-ai/breeze-tts.git /opt/breeze-tts",
        "pip install -r /opt/breeze-tts/requirements.txt requests",
    )
    .env({"HF_HOME": "/cache/hf"})
)


def _chunks(text: str, max_words: int = 60) -> list:
    """Sentence-aligned chunks - one model call each, well under any
    per-call audio cap."""
    out, current = [], []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        if current and len(" ".join(current + [sentence]).split()) > max_words:
            out.append(" ".join(current))
            current = []
        current.append(sentence)
    if current:
        out.append(" ".join(current))
    return out


def _wav(pcm: bytes, rate: int = SAMPLE_RATE) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buffer.getvalue()


def _seconds(pcm: bytes, rate: int = SAMPLE_RATE) -> float:
    return len(pcm) / 2 / rate


@app.function(image=kokoro_image, cpu=2.0, memory=4096, timeout=1800)
def kokoro_tts() -> dict:
    """On CPU, like the GitHub Actions runner the daily episode uses."""
    import numpy as np
    from kokoro import KPipeline

    pipeline = KPipeline(lang_code="b")

    def speak(text: str, voice: str) -> bytes:
        audio = np.concatenate([chunk for _, _, chunk in pipeline(text, voice=voice)])
        return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()

    results = {}
    for name, text in PASSAGES.items():
        voice = KOKORO_VOICES[VOICE_FOR_PASSAGE[name]]
        started = time.time()
        pcm = speak(text, voice)
        results[name] = {"wav": _wav(pcm), "audio_s": _seconds(pcm), "synth_s": time.time() - started, "voice": voice}
    # What the GPU models clone, so all engines read with the same voices.
    results["_references"] = {kind: _wav(speak(REFERENCE_TEXT, voice)) for kind, voice in KOKORO_VOICES.items()}
    return results


def _start_server(command: list, ready_url: str, cwd: str = None, minutes: int = 40) -> subprocess.Popen:
    import requests

    server = subprocess.Popen(command, cwd=cwd)
    for _ in range(minutes * 30):
        try:
            if requests.get(ready_url, timeout=5).ok:
                return server
        except requests.RequestException:
            pass
        if server.poll() is not None:
            raise RuntimeError(f"{command[0]} server exited with {server.returncode}")
        time.sleep(2)
    server.terminate()
    raise RuntimeError(f"server not ready after {minutes} minutes")


def breeze_tts(references: dict) -> dict:
    """Breeze TTS 2 (BreezeBlue, Aug 2026; weights for research and
    non-commercial use only) through its own HTTP server, eager mode."""
    import requests

    started = time.time()
    server = _start_server(
        ["python", "-m", "breeze_infer.api", "BreezeBlue/Breeze-TTS-2", "--host", "127.0.0.1", "--port", "7860"],
        "http://127.0.0.1:7860/v1/model",
        cwd="/opt/breeze-tts",
    )
    try:
        cache.commit()
        results = {"_load_s": time.time() - started}
        for name, text in PASSAGES.items():
            voice = VOICE_FOR_PASSAGE[name]
            started = time.time()
            # Voice clone: reference audio plus its exact transcript.
            fields = {"texts": json.dumps(_chunks(text)), "ref_text": REFERENCE_TEXT, "seed": "7", "max_new_tokens": "1500"}
            response = requests.post(
                "http://127.0.0.1:7860/v1/audio/speech/batch",
                files={**{key: (None, value) for key, value in fields.items()}, "ref_audio": ("reference.wav", references[voice], "audio/wav")},
                timeout=1800,
            )
            response.raise_for_status()
            synth_s = time.time() - started
            sizes = [int(size) for size in response.headers.get("X-Segment-Bytes", str(len(response.content))).split(",")]
            parts, offset = [], 0
            for size in sizes:
                parts.append(response.content[offset : offset + size])
                offset += size
            pcm = (b"\x00\x00" * int(SAMPLE_RATE * 0.12)).join(parts)
            results[name] = {"wav": _wav(pcm), "audio_s": _seconds(pcm), "synth_s": synth_s, "voice": f"clone of {KOKORO_VOICES[voice]}"}
        return results
    finally:
        server.terminate()


def drama_tts(references: dict) -> dict:
    """Fish Audio Drama 3 (Oct 2026; Fish Audio Community License - free
    for non-commercial use) served by vLLM-Omni, as in its vLLM recipe."""
    import concurrent.futures
    import functools
    import http.server
    import tempfile
    import threading

    import requests

    # The speech API takes reference audio as a URL: serve the two clips
    # from inside the container.
    folder = tempfile.mkdtemp()
    for voice, wav in references.items():
        Path(folder, f"{voice}.wav").write_bytes(wav)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=folder)
    threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", 8765), handler).serve_forever, daemon=True).start()

    started = time.time()
    server = _start_server(["vllm", "serve", "fishaudio/drama-3", "--omni", "--port", "8000"], "http://127.0.0.1:8000/v1/models")
    try:
        cache.commit()

        def speak(text: str, voice: str) -> bytes:
            response = requests.post(
                "http://127.0.0.1:8000/v1/audio/speech",
                json={
                    "model": "fishaudio/drama-3",
                    "input": text,
                    "voice": "default",
                    "ref_audio": f"http://127.0.0.1:8765/{voice}.wav",
                    "ref_text": REFERENCE_TEXT,
                    "response_format": "wav",
                },
                timeout=900,
            )
            response.raise_for_status()
            with wave.open(io.BytesIO(response.content)) as clip:
                return _without_trailing_silence(clip.readframes(clip.getnframes()), clip.getframerate())

        speak("This is a warm-up sentence.", "female")  # the first request compiles kernels
        results = {"_load_s": time.time() - started}
        for name, text in PASSAGES.items():
            voice = VOICE_FOR_PASSAGE[name]
            started = time.time()
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                parts = list(pool.map(lambda chunk: speak(chunk, voice), _chunks(text)))
            synth_s = time.time() - started
            pcm = (b"\x00\x00" * int(DRAMA_SAMPLE_RATE * 0.12)).join(parts)
            results[name] = {
                "wav": _wav(pcm, DRAMA_SAMPLE_RATE),
                "audio_s": _seconds(pcm, DRAMA_SAMPLE_RATE),
                "synth_s": synth_s,
                "voice": f"clone of {KOKORO_VOICES[voice]}",
            }
        return results
    finally:
        server.terminate()


def _without_trailing_silence(pcm: bytes, rate: int, threshold: int = 300) -> bytes:
    """Drama 3 sometimes keeps generating silence after the text - drop it
    (keeping a quarter second)."""
    import array

    samples = array.array("h", pcm)
    end = len(samples)
    while end > 0 and abs(samples[end - 1]) < threshold:
        end -= 1
    return samples[: min(len(samples), end + rate // 4)].tobytes()


GPU_ENGINES = {}
if GPU:
    GPU_ENGINES = {
        "breeze": (app.function(image=breeze_image, gpu="L4", volumes={"/cache": cache}, timeout=3600)(breeze_tts), "L4"),
        "drama": (app.function(image=drama_image, gpu="H100", volumes={"/cache": cache}, timeout=3600)(drama_tts), "H100"),
    }


@app.function(image=breeze_image, cpu=2.0, memory=8192, timeout=1800)
def check_breeze_image() -> str:
    """CPU-only: the Breeze image installs and its server module imports."""
    out = subprocess.run(["python", "-c", "import breeze_infer.api, torch; print('torch', torch.__version__)"],
                         cwd="/opt/breeze-tts", capture_output=True, text=True)
    return (out.stdout + out.stderr).strip()[-800:]


@app.function(image=drama_image, cpu=2.0, memory=8192, timeout=1800)
def check_drama_image() -> str:
    """CPU-only: vLLM and vLLM-Omni installed, and the CLI knows --omni."""
    out = subprocess.run(["python", "-c", "import vllm, vllm_omni; print('vllm', vllm.__version__)"], capture_output=True, text=True)
    help_text = subprocess.run(["vllm", "serve", "--help=all"], capture_output=True, text=True)
    omni = "--omni" in help_text.stdout + help_text.stderr
    return (out.stdout + out.stderr).strip()[-800:] + f" | 'vllm serve --omni' available: {omni}"


@app.local_entrypoint()
def main(only: str = ""):
    out_dir = Path.home() / "Downloads" / "NeuroNews-voices"
    out_dir.mkdir(parents=True, exist_ok=True)
    # Kokoro first, on CPU: it's the baseline, and its voices are what the
    # GPU models clone.
    kokoro = kokoro_tts.remote()
    _save(out_dir, 1, "kokoro", kokoro, gpu=None)
    for voice, wav in kokoro["_references"].items():
        (out_dir / f"0-reference-{voice}-{KOKORO_VOICES[voice]}.wav").write_bytes(wav)
    if not GPU:
        print("Image check (Breeze):", check_breeze_image.remote())
        print("Image check (Drama 3):", check_drama_image.remote())
        print(f"Files in {out_dir}")
        return
    if only == "kokoro":
        return
    names = [only] if only else list(GPU_ENGINES)
    calls = {}
    for name in names:
        try:
            calls[name] = GPU_ENGINES[name][0].spawn(kokoro["_references"])
        except modal.exception.InvalidError as exc:
            print(f"{name}: not started - {exc}")
    for position, name in enumerate(names, start=2):
        if name not in calls:
            continue
        try:
            _save(out_dir, position, name, calls[name].get(), gpu=GPU_ENGINES[name][1])
        except Exception as exc:
            print(f"{name}: FAILED - {exc!r}")
    print(f"Files in {out_dir}")


def _save(out_dir: Path, position: int, name: str, results: dict, gpu) -> None:
    passages = {key: result for key, result in results.items() if not key.startswith("_")}
    for key, result in passages.items():
        path = out_dir / f"{position}-{name}-{key}.wav"
        path.write_bytes(result["wav"])
        print(f"{name}: {path.name} - {result['audio_s']:.0f}s of audio in {result['synth_s']:.0f}s ({result['voice']})")
    audio_s = sum(result["audio_s"] for result in passages.values())
    speed = sum(result["synth_s"] for result in passages.values()) / audio_s
    line = f"{name}: {speed:.2f}s of compute per second of audio"
    if gpu:
        load_s = results.get("_load_s", 0)
        episode_hours = (26 * 60 * speed + load_s) / 3600
        line += (
            f"; startup {load_s:.0f}s; a 26-minute episode ~{episode_hours * 60:.0f} GPU-minutes"
            f" on {gpu} ~ ${episode_hours * MODAL_GPU_DOLLARS_PER_HOUR[gpu]:.2f}"
        )
    print(line)
