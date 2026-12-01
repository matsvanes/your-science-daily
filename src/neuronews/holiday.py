from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

HOLIDAY_MODE_FILE = "holiday_mode.json"


def is_holiday_mode(data_dir: Path) -> bool:
    """Whether automatic generation (daily run + afternoon preview staging)
    should be skipped. Deliberately does NOT affect `regenerate --date` -
    that's an explicit, one-off action you asked for, not the automatic
    daily churn holiday mode exists to pause."""
    path = data_dir / HOLIDAY_MODE_FILE
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return False
    return bool(data.get("enabled"))


def set_holiday_mode(data_dir: Path, enabled: bool) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / HOLIDAY_MODE_FILE
    path.write_text(
        json.dumps({"enabled": enabled, "changed_at": datetime.now(timezone.utc).isoformat()}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
