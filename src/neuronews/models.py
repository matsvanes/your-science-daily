from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional


@dataclass(frozen=True)
class Paper:
    title: str
    abstract: str
    url: str
    source: str
    published_at: datetime
    authors: List[str] = field(default_factory=list)
    venue: Optional[str] = None
    doi: Optional[str] = None
    identifier: Optional[str] = None
    # Populated only when the full article text was captured (e.g. via the
    # Firefox extension while logged into a paywalled publisher through SSO -
    # see titlefetch.py/curation.py). Empty for the common case where only
    # the abstract is available.
    full_text: str = ""
    # From the open-access article XML where it says so; empty = unknown.
    corresponding_authors: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class RankedPaper:
    paper: Paper
    score: float
    matched_keywords: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class Digest:
    generated_at: datetime
    keywords: List[str]
    ranked_papers: List[RankedPaper]
    chapters: List[EpisodeChapter]
    summary_markdown: str
    transcript: str


@dataclass(frozen=True)
class EpisodeChapter:
    chapter_id: str
    index: int
    title: str
    start_offset_seconds: int
    paper_identifier: Optional[str]
    paper_title: str
    paper_url: str


@dataclass(frozen=True)
class EpisodePackage:
    digest: Digest
    chapters: List[EpisodeChapter]
    feedback: Dict[str, float]
