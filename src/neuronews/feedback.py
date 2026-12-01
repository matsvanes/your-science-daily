from __future__ import annotations

import json
from pathlib import Path
from typing import Dict


FEEDBACK_FILE = "feedback.json"


def load_feedback(run_dir: Path) -> Dict[str, float]:
    feedback_path = run_dir / FEEDBACK_FILE
    if not feedback_path.exists():
        return {}
    data = json.loads(feedback_path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return {str(key): float(value) for key, value in data.items()}
    return {}


def save_feedback(run_dir: Path, feedback: Dict[str, float]) -> Path:
    feedback_path = run_dir / FEEDBACK_FILE
    feedback_path.write_text(json.dumps(feedback, indent=2, ensure_ascii=False), encoding="utf-8")
    return feedback_path


def update_feedback_from_ratings(feedback: Dict[str, float], ratings: Dict[str, float]) -> Dict[str, float]:
    updated = dict(feedback)
    for key, value in ratings.items():
        updated[key] = float(value)
    return updated