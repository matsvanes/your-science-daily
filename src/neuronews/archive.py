from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Iterator, Set

from .curation import paper_identifying_values
from .models import EpisodeChapter, Paper, RankedPaper


def ranked_paper_from_json(payload: dict) -> RankedPaper:
    paper_payload = payload["paper"]
    paper = Paper(
        title=paper_payload["title"],
        abstract=paper_payload["abstract"],
        url=paper_payload["url"],
        source=paper_payload["source"],
        published_at=datetime.fromisoformat(paper_payload["published_at"]),
        authors=paper_payload.get("authors", []),
        venue=paper_payload.get("venue"),
        doi=paper_payload.get("doi"),
        identifier=paper_payload.get("identifier"),
        full_text=paper_payload.get("full_text", ""),
        corresponding_authors=list(paper_payload.get("corresponding_authors", [])),
    )
    return RankedPaper(paper=paper, score=float(payload["score"]), matched_keywords=list(payload.get("matched_keywords", [])))


def already_aired_keys(output_dir: Path) -> Set[str]:
    """Every identifying value (identifier/doi/url/title) of every paper that
    has ever actually aired - used to stop the automatic fetch from
    re-selecting a paper that's already been narrated (it kept picking the
    same paper on separate days with nothing to tell it otherwise). All
    values, not one key per paper: the same paper can come back under a
    different identifier (an arXiv preprint, then its journal version).
    Check with paper_identifying_values(paper) & keys. Deliberately NOT
    applied anywhere in the manual-add paths (Firefox extension, dashboard
    quick-add) - re-adding something on purpose should always be honored."""
    return {value for paper in iter_aired_papers(output_dir) for value in paper_identifying_values(paper)}


def iter_aired_papers(output_dir: Path) -> Iterator[Paper]:
    """Every paper in every dated archive's digest.json, oldest date first. A
    missing/unreadable file for one date is skipped rather than failing the
    whole scan."""
    if not output_dir.exists():
        return
    for run_dir in sorted(output_dir.iterdir()):
        if not run_dir.is_dir():
            continue
        digest_path = run_dir / "digest.json"
        if not digest_path.exists():
            continue
        try:
            digest_data = json.loads(digest_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for item in digest_data.get("ranked_papers", []):
            try:
                yield ranked_paper_from_json(item).paper
            except (KeyError, ValueError, TypeError):
                continue


def chapter_from_json(payload: dict) -> EpisodeChapter:
    chapter_index = int(payload.get("index", 0))
    chapter_id = payload.get("chapter_id") or ("intro" if chapter_index == 0 else f"paper-{chapter_index}")
    return EpisodeChapter(
        chapter_id=chapter_id,
        index=chapter_index,
        title=payload.get("title", ""),
        start_offset_seconds=int(payload.get("start_offset_seconds", 0)),
        paper_identifier=payload.get("paper_identifier"),
        paper_title=payload.get("paper_title", ""),
        paper_url=payload.get("paper_url", ""),
    )


def chapter_to_json(chapter: EpisodeChapter) -> dict:
    return {
        "chapter_id": chapter.chapter_id,
        "index": chapter.index,
        "title": chapter.title,
        "start_offset_seconds": chapter.start_offset_seconds,
        "paper_identifier": chapter.paper_identifier,
        "paper_title": chapter.paper_title,
        "paper_url": chapter.paper_url,
    }