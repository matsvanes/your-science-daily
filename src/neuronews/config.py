from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .episode_settings import EpisodeSettings, load_episode_settings, load_narrators
from .interest_profile import load_interest_profile

# Curated Kokoro voice pools - British English only (bf_/bm_), grade C or
# better per the model's own quality ratings -
# https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md - which is why
# this is a short list: bf_alice/bf_lily/bm_daniel/bm_lewis exist too but are
# graded D/D+, noticeably weaker. One of `voice_a`/`voice_b` is drawn from each
# list per episode (see audio.py) so detailed papers keep alternating
# male/female voices, while the specific voices vary day to day. To tune this
# later - drop a voice you don't like, add one (including the lower-graded
# ones above, if you want more variety over strict quality), or switch back to
# American voices (af_/am_) - just edit these lists, or override entirely with
# the NEURONEWS_KOKORO_FEMALE_VOICES / NEURONEWS_KOKORO_MALE_VOICES env vars
# (comma-separated voice codes), no code change required.
DEFAULT_KOKORO_FEMALE_VOICES = ["bf_emma", "bf_isabella"]
DEFAULT_KOKORO_MALE_VOICES = ["bm_fable", "bm_george"]


@dataclass(frozen=True)
class AppConfig:
    keywords: List[str]
    output_dir: Path
    data_dir: Path
    max_results_per_source: int = 20
    summary_model: Optional[str] = None
    tts_model: Optional[str] = None
    openai_api_key: Optional[str] = None
    openai_base_url: Optional[str] = None
    podcast_public_url: Optional[str] = None
    podcast_email: Optional[str] = None
    podcast_cover_art_url: Optional[str] = None
    # "owner/name" - used to build GitHub Release asset URLs for episode
    # audio (see site.py), which persist across every GitHub Pages redeploy
    # unlike site/archive/<date>/podcast.mp3 (wiped and rebuilt every time).
    github_repo: Optional[str] = None
    podcast_title: str = "Your Science Daily"
    podcast_author: str = "Your Science Daily"
    podcast_description: str = "A daily digest of new research papers."
    # The episode format - data/episode_settings.json (set from the
    # dashboard/app) overrides these; see episode_settings.py.
    max_papers_total: int = 10
    max_detailed_papers: int = 4
    target_episode_minutes: int = 30
    # 0-1: about how much of an episode may be preprints (1 = no limit).
    max_preprint_share: float = 1.0
    # Kokoro voice per role (host / voice_a / voice_b) chosen in the
    # dashboard/app; roles not set rotate daily. See episode_settings.py.
    narrators: Dict[str, str] = field(default_factory=dict)
    # Measured on Kokoro episodes (Jul-Aug 2026): 118-139 words a minute,
    # median ~130. Sets both the word budgets and the chapter timestamps.
    speaking_wpm: int = 130
    voice_host_openai: str = "alloy"
    voice_a_openai: str = "nova"
    voice_b_openai: str = "echo"
    voice_host_edge: str = "en-GB-RyanNeural"
    voice_a_edge: str = "en-US-AriaNeural"
    voice_b_edge: str = "en-US-GuyNeural"
    kokoro_female_voices: List[str] = field(default_factory=lambda: list(DEFAULT_KOKORO_FEMALE_VOICES))
    kokoro_male_voices: List[str] = field(default_factory=lambda: list(DEFAULT_KOKORO_MALE_VOICES))


# Read when no other file is given - so the GitHub Actions runs use it too.
DEFAULT_CONFIG_FILE = Path("config.json")


def load_config(config_path: Optional[Path] = None) -> AppConfig:
    file_data = {}
    config_path = config_path or DEFAULT_CONFIG_FILE
    if config_path.exists():
        file_data = json.loads(config_path.read_text(encoding="utf-8"))

    # Before the interest profile is first saved (dashboard or app).
    keywords = _split_keywords(os.getenv("NEURONEWS_KEYWORDS") or file_data.get("keywords") or "")
    output_dir = Path(os.getenv("NEURONEWS_OUTPUT_DIR") or file_data.get("output_dir") or "out")
    data_dir = Path(os.getenv("NEURONEWS_DATA_DIR") or file_data.get("data_dir") or "data")
    # Once saved from the dashboard/app, your interest profile's keywords are the keywords.
    profile = load_interest_profile(data_dir)
    if profile.saved and profile.keywords:
        keywords = profile.keywords
    default_detailed = int(os.getenv("NEURONEWS_MAX_DETAILED_PAPERS", file_data.get("max_detailed_papers", 4)))
    default_total = int(os.getenv("NEURONEWS_MAX_PAPERS", file_data.get("max_papers_total", 10)))
    episode = load_episode_settings(data_dir) or EpisodeSettings(
        detailed_papers=default_detailed,
        brief_papers=max(default_total - default_detailed, 0),
        target_minutes=int(os.getenv("NEURONEWS_MAX_MINUTES", file_data.get("max_episode_minutes", 30))),
    )
    public_url = os.getenv("NEURONEWS_PUBLIC_URL") or file_data.get("podcast_public_url") or _github_pages_url()
    return AppConfig(
        keywords=keywords,
        output_dir=output_dir,
        data_dir=data_dir,
        max_results_per_source=int(os.getenv("NEURONEWS_MAX_RESULTS", file_data.get("max_results_per_source", 20))),
        summary_model=os.getenv("OPENAI_MODEL") or file_data.get("summary_model"),
        tts_model=os.getenv("OPENAI_TTS_MODEL") or file_data.get("tts_model"),
        openai_api_key=os.getenv("OPENAI_API_KEY") or file_data.get("openai_api_key"),
        openai_base_url=os.getenv("OPENAI_BASE_URL") or file_data.get("openai_base_url"),
        podcast_public_url=public_url,
        podcast_email=os.getenv("NEURONEWS_PODCAST_EMAIL") or file_data.get("podcast_email"),
        podcast_cover_art_url=os.getenv("NEURONEWS_COVER_ART_URL") or file_data.get("podcast_cover_art_url") or (f"{public_url}/cover.png" if public_url else None),
        github_repo=os.getenv("GITHUB_REPO") or file_data.get("github_repo"),
        # The narrator says it too ("Welcome to ..."). Settable on the dashboard's Keys page.
        podcast_title=os.getenv("NEURONEWS_PODCAST_TITLE") or file_data.get("podcast_title") or "Your Science Daily",
        podcast_author=file_data.get("podcast_author") or os.getenv("NEURONEWS_PODCAST_TITLE") or file_data.get("podcast_title") or "Your Science Daily",
        podcast_description=file_data.get("podcast_description")
        or f"A daily digest of new research papers{' in ' + profile.field_name if profile.field_name else ''}.",
        max_papers_total=episode.total_papers,
        max_preprint_share=episode.preprint_percent / 100,
        max_detailed_papers=episode.detailed_papers,
        target_episode_minutes=episode.target_minutes,
        narrators=load_narrators(data_dir),
        speaking_wpm=int(os.getenv("NEURONEWS_SPEAKING_WPM", file_data.get("speaking_wpm", 130))),
        voice_host_openai=os.getenv("NEURONEWS_VOICE_HOST_OPENAI", file_data.get("voice_host_openai", "alloy")),
        voice_a_openai=os.getenv("NEURONEWS_VOICE_A_OPENAI", file_data.get("voice_a_openai", "nova")),
        voice_b_openai=os.getenv("NEURONEWS_VOICE_B_OPENAI", file_data.get("voice_b_openai", "echo")),
        voice_host_edge=os.getenv("NEURONEWS_VOICE_HOST_EDGE", os.getenv("NEURONEWS_EDGE_VOICE", file_data.get("voice_host_edge", "en-GB-RyanNeural"))),
        voice_a_edge=os.getenv("NEURONEWS_VOICE_A_EDGE", file_data.get("voice_a_edge", "en-US-AriaNeural")),
        voice_b_edge=os.getenv("NEURONEWS_VOICE_B_EDGE", file_data.get("voice_b_edge", "en-US-GuyNeural")),
        kokoro_female_voices=_split_voice_list(
            os.getenv("NEURONEWS_KOKORO_FEMALE_VOICES"), file_data.get("kokoro_female_voices"), DEFAULT_KOKORO_FEMALE_VOICES
        ),
        kokoro_male_voices=_split_voice_list(
            os.getenv("NEURONEWS_KOKORO_MALE_VOICES"), file_data.get("kokoro_male_voices"), DEFAULT_KOKORO_MALE_VOICES
        ),
    )


def _split_keywords(value: object) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in str(value).split(",") if item.strip()]


def _split_voice_list(env_value: Optional[str], file_value: object, default: List[str]) -> List[str]:
    if env_value:
        return [voice.strip() for voice in env_value.split(",") if voice.strip()]
    if file_value:
        return _split_keywords(file_value)
    return list(default)


def _github_pages_url() -> Optional[str]:
    """https://<owner>.github.io/<repo> inside GitHub Actions (which sets
    GITHUB_REPOSITORY), where the daily run publishes the feed."""
    owner, _, name = os.getenv("GITHUB_REPOSITORY", "").partition("/")
    return f"https://{owner.lower()}.github.io/{name}" if owner and name else None
