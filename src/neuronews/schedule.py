"""How often an episode comes out: every N days, optionally weekdays only.

Stored in data/episode_settings.json under "schedule" (set from the
dashboard or the app). The GitHub Actions still wake up every day; their
first step asks this module whether today is an episode day (daily.yml) or
tomorrow will be (preview.yml) and skip the rest if not:

    python -m neuronews.schedule today|tomorrow

prints the verdict and, under GitHub Actions, writes `run=true|false` to
$GITHUB_OUTPUT. Standard library only, so it runs before anything is
installed.

Days are counted from the last episode that actually came out, so a failed
or skipped run is caught up the next day rather than shifting the rhythm
for good.
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping, Optional

EPISODE_SETTINGS_FILE = "episode_settings.json"
EVERY_DAYS_LIMITS = (1, 14)
_DATE_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class Schedule:
    every_days: int = 1
    weekends: bool = True

    def describe(self) -> str:
        often = "every day" if self.every_days == 1 else f"every {self.every_days} days"
        return often + ("" if self.weekends else ", weekdays only")


def load_schedule(data_dir: Path) -> Schedule:
    path = data_dir / EPISODE_SETTINGS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        return Schedule()
    raw = data.get("schedule") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return Schedule()
    try:
        return _clamped(int(raw.get("every_days", 1)), bool(raw.get("weekends", True)))
    except (TypeError, ValueError):
        return Schedule()


def schedule_from_form(form: Mapping[str, str], current: Schedule) -> Optional[Schedule]:
    """Fields "every_days" (whole number) and "weekends" ("true"/"false");
    left out = unchanged. None if a value isn't understood."""
    every_days, weekends = current.every_days, current.weekends
    raw_days = str(form.get("every_days", "")).strip()
    if raw_days:
        try:
            every_days = int(raw_days)
        except ValueError:
            return None
    raw_weekends = str(form.get("weekends", "")).strip().lower()
    if raw_weekends:
        if raw_weekends not in ("true", "false", "1", "0", "yes", "no"):
            return None
        weekends = raw_weekends in ("true", "1", "yes")
    return _clamped(every_days, weekends)


def last_episode_date(output_dir: Path, before: date) -> Optional[date]:
    """The newest episode that came out before `before`."""
    days = [
        date.fromisoformat(path.name)
        for path in output_dir.glob("*")
        if _DATE_DIR.match(path.name) and (path / "digest.json").exists() and path.name < before.isoformat()
    ]
    return max(days, default=None)


def is_episode_day(schedule: Schedule, day: date, last_episode: Optional[date]) -> bool:
    if not schedule.weekends and day.weekday() >= 5:
        return False
    return last_episode is None or (day - last_episode).days >= schedule.every_days


def next_episode_day(schedule: Schedule, today: date, output_dir: Path) -> date:
    """The next day an episode is due - today if it hasn't come out yet."""
    aired_today = (output_dir / today.isoformat() / "digest.json").exists()
    last = today if aired_today else last_episode_date(output_dir, today)
    day = today + timedelta(days=1) if aired_today else today
    while not is_episode_day(schedule, day, last):
        day += timedelta(days=1)
    return day


def _clamped(every_days: int, weekends: bool) -> Schedule:
    low, high = EVERY_DAYS_LIMITS
    return Schedule(every_days=min(max(every_days, low), high), weekends=weekends)


def main(argv: list) -> int:
    which = argv[1] if len(argv) > 1 else "today"
    if which not in ("today", "tomorrow"):
        print("usage: python -m neuronews.schedule today|tomorrow", file=sys.stderr)
        return 2
    root = Path(os.environ.get("NEURONEWS_ROOT", "."))
    schedule = load_schedule(root / "data")
    today = datetime.now(timezone.utc).date()
    day = today if which == "today" else today + timedelta(days=1)
    run = is_episode_day(schedule, day, last_episode_date(root / "out", day))
    print(f"[neuronews] Schedule: {schedule.describe()}. {day:%a %d %b} is {'an' if run else 'not an'} episode day.")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"run={'true' if run else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
