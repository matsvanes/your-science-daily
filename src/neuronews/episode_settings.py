"""Episode format: how many papers get the in-depth treatment, how many get a
quick mention, how long an episode should run and how much of it can be
preprints - plus the narrators and how often episodes come out (schedule.py).

Set from the dashboard or the Android app and stored in
data/episode_settings.json - committed like the reading list, so the GitHub
Actions runs pick it up. Until it's first saved, the config file / env vars
(NEURONEWS_MAX_DETAILED_PAPERS, NEURONEWS_MAX_PAPERS, NEURONEWS_MAX_MINUTES)
supply the format.
"""
from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Mapping, Optional, Tuple

from .schedule import EPISODE_SETTINGS_FILE, Schedule, load_schedule

# Kokoro voices worth choosing (quality grades from its VOICES.md; the
# lower-graded ones are left out). Order = how the dropdowns list them.
VOICES: Dict[str, str] = {
    "af_heart": "Heart - American, female",
    "af_bella": "Bella - American, female",
    "af_nicole": "Nicole - American, female, soft",
    "af_sarah": "Sarah - American, female",
    "af_kore": "Kore - American, female",
    "af_aoede": "Aoede - American, female",
    "am_michael": "Michael - American, male",
    "am_fenrir": "Fenrir - American, male",
    "am_puck": "Puck - American, male",
    "bf_emma": "Emma - British, female",
    "bf_isabella": "Isabella - British, female",
    "bm_george": "George - British, male",
    "bm_fable": "Fable - British, male",
}
# Who reads what: the host does the intro, quick mentions and sign-off;
# the two narrators alternate the in-depth papers.
NARRATOR_ROLES: Dict[str, str] = {
    "host": "Host - intro, quick mentions, sign-off",
    "voice_a": "Narrator 1 - in-depth papers 1, 3, 5...",
    "voice_b": "Narrator 2 - in-depth papers 2, 4...",
}
LIMITS: Dict[str, Tuple[int, int]] = {
    "detailed_papers": (1, 8),
    "brief_papers": (0, 10),
    "target_minutes": (5, 60),
    "preprint_percent": (0, 100),
}
# For settings saved before the field existed.
DEFAULTS: Dict[str, int] = {"preprint_percent": 100}


@dataclass(frozen=True)
class EpisodeSettings:
    detailed_papers: int
    brief_papers: int
    target_minutes: int
    # At most about this share of an episode's papers are preprints - a soft
    # limit (relevance.balance_preprints); 100 = no limit.
    preprint_percent: int = 100

    @property
    def total_papers(self) -> int:
        return self.detailed_papers + self.brief_papers


def load_episode_settings(data_dir: Path) -> Optional[EpisodeSettings]:
    """None when nothing has been saved yet."""
    path = data_dir / EPISODE_SETTINGS_FILE
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return _clamped({key: int(data[key]) if key in data or key not in DEFAULTS else DEFAULTS[key] for key in LIMITS})
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"[neuronews] Ignoring unreadable {path} ({exc!r}) - using the default episode format.", file=sys.stderr)
        return None


def load_narrators(data_dir: Path) -> Dict[str, str]:
    """Voice chosen per role; a role left out rotates daily (audio.py)."""
    data = _read(data_dir)
    narrators = data.get("narrators") if isinstance(data.get("narrators"), dict) else {}
    return {role: voice for role, voice in narrators.items() if role in NARRATOR_ROLES and voice in VOICES}


def save_episode_settings(
    data_dir: Path,
    settings: EpisodeSettings,
    narrators: Optional[Dict[str, str]] = None,
    schedule: Optional[Schedule] = None,
) -> EpisodeSettings:
    """Narrators or schedule left as None keep whatever was saved before."""
    settings = _clamped(asdict(settings))
    data_dir.mkdir(parents=True, exist_ok=True)
    if narrators is None:
        narrators = load_narrators(data_dir)
    if schedule is None:
        schedule = load_schedule(data_dir)
    payload = {
        **asdict(settings),
        "narrators": {role: voice for role, voice in narrators.items() if voice},
        "schedule": asdict(schedule),
        "changed_at": datetime.now(timezone.utc).isoformat(),
    }
    (data_dir / EPISODE_SETTINGS_FILE).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return settings


def narrators_from_form(form: Mapping[str, str], current: Dict[str, str]) -> Optional[Dict[str, str]]:
    """Fields "narrator_<role>": a voice id, or empty for the daily rotation.
    Roles not sent keep their current voice. None for an unknown voice."""
    narrators = dict(current)
    for role in NARRATOR_ROLES:
        key = f"narrator_{role}"
        if key not in form:
            continue
        voice = str(form[key]).strip()
        if voice and voice not in VOICES:
            return None
        narrators[role] = voice
    return {role: voice for role, voice in narrators.items() if voice}


def _read(data_dir: Path) -> dict:
    path = data_dir / EPISODE_SETTINGS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def settings_from_form(form: Mapping[str, str], current: EpisodeSettings) -> Optional[EpisodeSettings]:
    """Fields left out keep their current value; out-of-range numbers are
    pulled into range. None if a field isn't a whole number."""
    values = asdict(current)
    for key in LIMITS:
        raw = str(form.get(key, "")).strip()
        if not raw:
            continue
        try:
            values[key] = int(raw)
        except ValueError:
            return None
    return _clamped(values)


def _clamped(values: Mapping[str, int]) -> EpisodeSettings:
    return EpisodeSettings(**{key: min(max(int(values[key]), low), high) for key, (low, high) in LIMITS.items()})
