from __future__ import annotations

import json
import asyncio
import io
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from .config import AppConfig
from .speech import spoken
from .summarize import VoiceSegment

try:
    import edge_tts
except Exception:  # pragma: no cover - handled at runtime with a clearer message.
    edge_tts = None

try:
    from pydub import AudioSegment
except Exception:  # pragma: no cover - handled at runtime with a clearer message.
    AudioSegment = None

try:
    from kokoro import KPipeline
    import soundfile as sf
except Exception:  # pragma: no cover - optional dependency, see pyproject.toml
    KPipeline = None
    sf = None

SEGMENT_SILENCE_MS = 500
CHUNK_GAP_MS = 120
# Conservative per-request word budget for the openai-compatible TTS path. Some
# free/on-demand tiers (Groq's Orpheus, at least) enforce a low tokens-per-minute
# limit per request (observed: 1200 TPM) that a full ~700-word detailed-paper
# segment blows through in one call. Chunking well under that keeps every
# request comfortably inside the limit regardless of the provider's exact
# token-counting method.
MAX_TTS_CHUNK_WORDS = 120
# If a rate-limit response suggests waiting longer than this, it's a structural
# quota wall (e.g. a daily-token-cap reset, sometimes 15-20+ minutes away), not
# a brief transient throttle - retrying would hang a local run or a CI job for
# a long time for no benefit, so give up immediately instead of sleeping.
MAX_RETRY_WAIT_SECONDS = 90.0


def generate_tts_audio(segments: List[VoiceSegment], config: AppConfig, output_path: Path) -> Optional[List[float]]:
    """Writes the episode to output_path. Returns when each segment starts in
    it, in seconds (chapter marks), or None if no provider could do it."""
    # Kokoro goes first: it's free with no quota/cost risk (a local model, not
    # an API call), so there's no reason to spend time discovering that a
    # rate-limited/paid TTS provider isn't going to work today before reaching
    # it. The OPENAI_* env vars are also used for the (separately free, on
    # Groq) text LLM, so having a key set there doesn't imply you want to pay
    # for TTS too - if you ever do want a specific paid TTS provider to take
    # priority over Kokoro, that's the one case to hand-edit this order for.
    if KPipeline is not None:
        clip_groups = _synthesize_all(segments, config, provider="kokoro")
        if clip_groups is not None:
            starts = _concatenate_and_write(clip_groups, output_path, input_format="wav")
            if starts is not None:
                return starts
        print("[neuronews] Kokoro TTS failed; trying your configured OPENAI_BASE_URL provider next.", file=sys.stderr)
    else:
        print("[neuronews] Kokoro not installed; trying your configured OPENAI_BASE_URL provider next.", file=sys.stderr)

    api_key, _ = _tts_credentials(config)
    if api_key:
        clip_groups = _synthesize_all(segments, config, provider="openai")
        if clip_groups is not None:
            starts = _concatenate_and_write(clip_groups, output_path, input_format="wav")
            if starts is not None:
                return starts
        print("[neuronews] OpenAI-compatible TTS failed for at least one segment; falling back to free edge-tts synthesis for the whole episode.", file=sys.stderr)
    else:
        print("[neuronews] No voice API key set; falling back to free edge-tts synthesis.", file=sys.stderr)

    clip_groups = _synthesize_all(segments, config, provider="edge")
    if clip_groups is None:
        return None
    return _concatenate_and_write(clip_groups, output_path, input_format="mp3")


def _synthesize_all(segments: List[VoiceSegment], config: AppConfig, provider: str) -> Optional[List[List[bytes]]]:
    clip_groups: List[List[bytes]] = []
    kokoro_pipeline = None
    kokoro_voice_map: Dict[str, str] = {}
    kokoro_pipelines: Dict[str, object] = {}
    if provider == "kokoro":
        kokoro_voice_map = _daily_kokoro_voice_map(config)
        try:
            # One pipeline per accent (American and British voices need their
            # own pronunciation rules), sharing one loaded model.
            for lang_code in sorted({_kokoro_lang_code(voice) for voice in kokoro_voice_map.values()}):
                first = next(iter(kokoro_pipelines.values()), None)
                kokoro_pipelines[lang_code] = KPipeline(lang_code=lang_code, model=first.model if first else True)
        except Exception as exc:
            print(f"[neuronews] Failed to load Kokoro model: {exc}", file=sys.stderr)
            return None
        print(f"[neuronews] Today's Kokoro voices: host={kokoro_voice_map['host']} voice_a={kokoro_voice_map['voice_a']} voice_b={kokoro_voice_map['voice_b']}", file=sys.stderr)

    for segment in segments:
        text = spoken(segment.text)
        if provider == "kokoro":
            voice = kokoro_voice_map.get(segment.role, kokoro_voice_map["host"])
            kokoro_pipeline = kokoro_pipelines[_kokoro_lang_code(voice)]
        else:
            voice = _voice_for(segment.role, config, provider)

        if provider == "openai":
            chunk_clips: List[bytes] = []
            for chunk in _split_into_chunks(text, MAX_TTS_CHUNK_WORDS):
                audio_bytes = _synthesize_openai_with_retry(chunk, voice, config)
                if audio_bytes is None:
                    return None
                chunk_clips.append(audio_bytes)
            clip_groups.append(chunk_clips)
        elif provider == "kokoro":
            audio_bytes = _synthesize_kokoro(kokoro_pipeline, text, voice)
            if audio_bytes is None:
                return None
            clip_groups.append([audio_bytes])
        else:
            audio_bytes = _synthesize_edge(text, voice)
            if audio_bytes is None:
                return None
            clip_groups.append([audio_bytes])
    return clip_groups


def _voice_for(role: str, config: AppConfig, provider: str) -> str:
    mapping = {
        "openai": {
            "host": config.voice_host_openai,
            "voice_a": config.voice_a_openai,
            "voice_b": config.voice_b_openai,
        },
        "edge": {
            "host": config.voice_host_edge,
            "voice_a": config.voice_a_edge,
            "voice_b": config.voice_b_edge,
        },
    }
    return mapping[provider].get(role, mapping[provider]["host"])


def _daily_kokoro_voice_map(config: AppConfig) -> Dict[str, str]:
    """Pick 3 distinct voices for today's episode (host/voice_a/voice_b),
    seeded by today's date so it's stable across reruns on the same day but
    varies day to day. voice_a/voice_b are always opposite genders, preserving
    the male/female alternation across detailed papers; host can be either."""
    episode_date = datetime.now(timezone.utc).date().isoformat()
    rng = random.Random(f"kokoro-{episode_date}")

    female_pool = list(config.kokoro_female_voices) or ["bf_emma"]
    male_pool = list(config.kokoro_male_voices) or ["bm_george"]
    rng.shuffle(female_pool)
    rng.shuffle(male_pool)

    voice_a_is_female = rng.random() < 0.5
    voice_a = female_pool[0] if voice_a_is_female else male_pool[0]
    voice_b = male_pool[0] if voice_a_is_female else female_pool[0]

    remaining = [voice for voice in female_pool[1:] + male_pool[1:] if voice not in (voice_a, voice_b)]
    host = rng.choice(remaining) if remaining else rng.choice([voice_a, voice_b])

    voices = {"host": host, "voice_a": voice_a, "voice_b": voice_b}
    # Narrators chosen in the dashboard/app replace the rotation, role by role.
    voices.update({role: voice for role, voice in (config.narrators or {}).items() if voice})
    return voices


def _kokoro_lang_code(voice: str) -> str:
    # Pronunciation rules matching the voice's accent: British voices with
    # American rules (or vice versa) sound subtly off.
    return "b" if voice[:2] in {"bf", "bm"} else "a"


class _RateLimited(Exception):
    def __init__(self, delay_seconds: float):
        super().__init__(f"rate limited, retry after {delay_seconds}s")
        self.delay_seconds = delay_seconds


def _synthesize_openai_with_retry(text: str, voice: str, config: AppConfig, max_attempts: int = 6) -> Optional[bytes]:
    for attempt in range(1, max_attempts + 1):
        try:
            return _synthesize_openai(text, voice, config)
        except _RateLimited as exc:
            if exc.delay_seconds > MAX_RETRY_WAIT_SECONDS:
                print(f"[neuronews] TTS rate-limited with a {exc.delay_seconds:.0f}s suggested wait - that's a quota wall, not a brief throttle, so giving up rather than blocking this long.", file=sys.stderr)
                return None
            if attempt == max_attempts:
                print(f"[neuronews] TTS rate-limited repeatedly ({max_attempts} attempts); giving up on this chunk.", file=sys.stderr)
                return None
            print(f"[neuronews] TTS rate-limited; waiting {exc.delay_seconds:.1f}s and retrying ({attempt}/{max_attempts}).", file=sys.stderr)
            time.sleep(exc.delay_seconds)
    return None


def _tts_credentials(config: AppConfig):
    """(key, API address) for OpenAI-compatible text-to-speech: its own
    NEURONEWS_TTS_API_KEY when set (the LLM provider, e.g. OpenRouter, may
    have no voices), else the LLM's key and address, as before."""
    tts_key = os.getenv("NEURONEWS_TTS_API_KEY")
    if tts_key:
        return tts_key, (os.getenv("NEURONEWS_TTS_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    api_key = config.openai_api_key or os.getenv("OPENAI_API_KEY")
    return api_key, (config.openai_base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")


def _synthesize_openai(text: str, voice: str, config: AppConfig) -> Optional[bytes]:
    api_key, base_url = _tts_credentials(config)
    if not api_key:
        return None
    model = config.tts_model or os.getenv("OPENAI_TTS_MODEL") or "gpt-4o-mini-tts"
    payload = {
        "model": model,
        "voice": voice,
        "input": text,
        # "wav" rather than "mp3": every provider we've hit so far (OpenAI, Groq's
        # Orpheus) supports wav, but Orpheus specifically rejects mp3 outright, so
        # wav is the safe common denominator. pydub re-encodes to mp3 when it
        # concatenates segments below.
        "response_format": "wav",
    }
    request = urllib.request.Request(
        f"{base_url}/audio/speech",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "neuronews/0.1 (personal research-paper podcast)",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else ""
        if exc.code == 429:
            raise _RateLimited(_parse_retry_delay(error_body))
        print(f"[neuronews] TTS request failed with HTTP {exc.code} {exc.reason}. {error_body}", file=sys.stderr)
        return None
    except (urllib.error.URLError, ValueError) as exc:
        print(f"[neuronews] TTS request failed: {exc}", file=sys.stderr)
        return None
    except Exception as exc:
        print(f"[neuronews] Unexpected TTS failure: {exc}", file=sys.stderr)
        return None


def _parse_retry_delay(error_body: str, default: float = 12.0) -> float:
    # Groq formats this two ways depending on how long the wait is: "12.5s" for
    # short waits, "19m12s" for longer ones (e.g. a daily-quota reset).
    match = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", error_body)
    if not match:
        return default
    try:
        minutes = float(match.group(1)) if match.group(1) else 0.0
        seconds = float(match.group(2))
        return minutes * 60 + seconds + 1.0  # small buffer past what the API suggested
    except ValueError:
        return default


def _synthesize_kokoro(pipeline, text: str, voice: str) -> Optional[bytes]:
    if pipeline is None or sf is None:
        return None
    try:
        chunks = [audio for _, _, audio in pipeline(text, voice=voice)]
        if not chunks:
            return None
        combined = chunks[0] if len(chunks) == 1 else _concatenate_arrays(chunks)
        buffer = io.BytesIO()
        sf.write(buffer, combined, 24000, format="WAV")
        return buffer.getvalue()
    except Exception as exc:
        print(f"[neuronews] Kokoro synthesis failed: {exc}", file=sys.stderr)
        return None


def _concatenate_arrays(arrays):
    import numpy as np

    return np.concatenate(arrays)


def _synthesize_edge(text: str, voice: str) -> Optional[bytes]:
    if edge_tts is None:
        print("[neuronews] edge-tts is not available.", file=sys.stderr)
        return None
    try:
        communicator = edge_tts.Communicate(text, voice=voice)
        chunks = bytearray()

        async def _collect() -> None:
            async for chunk in communicator.stream():
                if chunk["type"] == "audio":
                    chunks.extend(chunk["data"])

        asyncio.run(_collect())
        return bytes(chunks)
    except Exception as exc:
        print(f"[neuronews] edge-tts failed: {exc}", file=sys.stderr)
        return None


def _split_into_chunks(text: str, max_words: int) -> List[str]:
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part.strip()]
    if not sentences:
        return [text.strip()] if text.strip() else []
    chunks: List[str] = []
    current: List[str] = []
    current_words = 0
    for sentence in sentences:
        sentence_words = len(sentence.split())
        if current and current_words + sentence_words > max_words:
            chunks.append(" ".join(current))
            current = []
            current_words = 0
        current.append(sentence)
        current_words += sentence_words
    if current:
        chunks.append(" ".join(current))
    return chunks


def _concatenate_and_write(clip_groups: List[List[bytes]], output_path: Path, input_format: str) -> Optional[List[float]]:
    """Returns each segment's start in the written audio, in seconds - the
    chapter marks, measured rather than estimated from word counts."""
    if AudioSegment is None:
        print("[neuronews] pydub is not available; cannot assemble multi-voice audio.", file=sys.stderr)
        return None
    try:
        combined = AudioSegment.silent(duration=200)
        segment_gap = AudioSegment.silent(duration=SEGMENT_SILENCE_MS)
        chunk_gap = AudioSegment.silent(duration=CHUNK_GAP_MS)
        starts: List[float] = []
        for chunk_clips in clip_groups:
            starts.append(len(combined) / 1000.0)
            for index, clip_bytes in enumerate(chunk_clips):
                if index > 0:
                    combined += chunk_gap
                combined += AudioSegment.from_file(io.BytesIO(clip_bytes), format=input_format)
            combined += segment_gap
        combined.export(output_path, format="mp3", bitrate="128k")
        return starts
    except Exception as exc:
        print(f"[neuronews] Failed to assemble episode audio: {exc}", file=sys.stderr)
        return None
