from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .models import Paper


CURATION_FILE = "reading_list.json"
URGENCY_ORDER = {"tomorrow": 0, "this_week": 1, "general": 2}
DEFAULT_URGENCY = "general"
STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "into",
    "using",
    "based",
    "study",
    "paper",
    "result",
    "results",
    "analysis",
    "model",
    "data",
}


@dataclass(frozen=True)
class CurationItem:
    id: str
    title: str
    url: str
    urgency: str = DEFAULT_URGENCY
    note: str = ""
    source: str = "manual"
    paper_identifier: Optional[str] = None
    paper_title: Optional[str] = None
    added_at: str = ""
    rating: Optional[float] = None
    # Populated when the full source paper was available at add-time (e.g. the
    # automated "tomorrow" preview, or "add to reading list" from today's digest).
    # Left empty for URL-only adds (Firefox extension, manual quick-add) since we
    # don't have the abstract without an extra fetch. Needed so a curated "tomorrow"
    # item can actually be narrated by the next morning's run without refetching.
    abstract: str = ""
    authors: List[str] = field(default_factory=list)
    venue: Optional[str] = None
    published_at: Optional[str] = None
    doi: Optional[str] = None
    # Fetched automatically (fulltext.py) when an openly available paper is
    # staged for an episode, or captured with the extension's "capture full
    # text" action (reading the live, SSO-authenticated tab) - see
    # attach_full_text() below. A paper without it is never narrated.
    full_text: str = ""


@dataclass(frozen=True)
class CurationProfile:
    exact_keys: Set[str]
    term_weights: Dict[str, float]


def load_curation(data_dir: Path) -> List[CurationItem]:
    curation_path = data_dir / CURATION_FILE
    if not curation_path.exists():
        return []
    data = json.loads(curation_path.read_text(encoding="utf-8"))
    items = data.get("items", []) if isinstance(data, dict) else []
    return [_item_from_json(item) for item in items]


def save_curation(data_dir: Path, items: List[CurationItem]) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    curation_path = data_dir / CURATION_FILE
    payload = {
        "items": [asdict(item) for item in sorted(items, key=_sort_key)],
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    curation_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return curation_path


def add_curation_item(
    data_dir: Path,
    title: str,
    url: str,
    urgency: str = DEFAULT_URGENCY,
    note: str = "",
    source: str = "manual",
    paper_identifier: Optional[str] = None,
    paper_title: Optional[str] = None,
    abstract: str = "",
    authors: Optional[List[str]] = None,
    venue: Optional[str] = None,
    published_at: Optional[str] = None,
    doi: Optional[str] = None,
    full_text: str = "",
) -> CurationItem:
    items = load_curation(data_dir)
    item = CurationItem(
        id=uuid.uuid4().hex,
        title=title.strip(),
        url=url.strip(),
        urgency=_normalize_urgency(urgency),
        note=note.strip(),
        source=source,
        paper_identifier=paper_identifier,
        paper_title=paper_title,
        added_at=datetime.now(timezone.utc).isoformat(),
        abstract=abstract.strip(),
        authors=list(authors) if authors else [],
        venue=venue,
        published_at=published_at,
        doi=doi,
        full_text=full_text.strip(),
    )
    items = _upsert_item(items, item)
    save_curation(data_dir, items)
    # _upsert_item may have merged this into a pre-existing entry (keeping
    # ITS id, not the fresh one just constructed above) - return whichever
    # entry actually ended up persisted, not the possibly-stale local object.
    new_values = _item_identifying_values(item)
    return next((entry for entry in items if _item_identifying_values(entry) & new_values), item)


def attach_full_text(data_dir: Path, url: str, full_text: str) -> Optional[CurationItem]:
    """Enrich an EXISTING pending item with captured full text, matched by
    URL - never creates a new item. Used by the extension's "capture full
    text" action: the paper must already be in the reading list (staged by
    the automated preview or added manually) before its full text can be
    attached, so this can never result in the same paper being staged twice
    (once without full text, once with). Returns None if no matching item is
    found, so the caller can surface that clearly rather than silently
    dropping the captured text."""
    items = load_curation(data_dir)
    key = _normalize_key(url)
    updated_item: Optional[CurationItem] = None
    updated_items: List[CurationItem] = []
    for item in items:
        # Matched on the item's own URL specifically - auto-staged items
        # (arXiv/PubMed) are often keyed by their paper_identifier instead,
        # which the extension has no way to know; the URL the user is
        # actually looking at is always the reliable match point here.
        if _normalize_key(item.url) != key or updated_item is not None:
            updated_items.append(item)
            continue
        updated_item = CurationItem(
            id=item.id,
            title=item.title,
            url=item.url,
            urgency=item.urgency,
            note=item.note,
            source=item.source,
            paper_identifier=item.paper_identifier,
            paper_title=item.paper_title,
            added_at=item.added_at,
            rating=item.rating,
            abstract=item.abstract,
            authors=item.authors,
            venue=item.venue,
            published_at=item.published_at,
            doi=item.doi,
            full_text=full_text.strip(),
        )
        updated_items.append(updated_item)
    if updated_item is None:
        return None
    save_curation(data_dir, updated_items)
    return updated_item


def find_item_by_url(data_dir: Path, url: str) -> Optional[CurationItem]:
    """Used by the extension to check, before showing its 'capture full text'
    button, whether the tab it's looking at matches something already staged
    in the reading list - and if so, whether it still needs full text."""
    key = _normalize_key(url)
    for item in load_curation(data_dir):
        if _normalize_key(item.url) == key:
            return item
    return None


def update_curation_item(
    data_dir: Path,
    item_id: str,
    urgency: Optional[str] = None,
    note: Optional[str] = None,
    rating: Optional[float] = None,
    full_text: Optional[str] = None,
) -> Optional[CurationItem]:
    items = load_curation(data_dir)
    updated: List[CurationItem] = []
    result: Optional[CurationItem] = None
    for item in items:
        if item.id != item_id:
            updated.append(item)
            continue
        new_item = CurationItem(
            id=item.id,
            title=item.title,
            url=item.url,
            urgency=_normalize_urgency(urgency or item.urgency),
            note=(note if note is not None else item.note).strip(),
            source=item.source,
            paper_identifier=item.paper_identifier,
            paper_title=item.paper_title,
            added_at=item.added_at,
            rating=rating if rating is not None else item.rating,
            abstract=item.abstract,
            authors=item.authors,
            venue=item.venue,
            published_at=item.published_at,
            doi=item.doi,
            full_text=full_text.strip() if full_text is not None else item.full_text,
        )
        updated.append(new_item)
        result = new_item
    save_curation(data_dir, updated)
    return result


def enrich_curation_item(
    data_dir: Path,
    item_id: str,
    abstract: str,
    authors: Optional[List[str]],
    venue: Optional[str],
    published_at: Optional[str],
    doi: Optional[str],
) -> Optional[CurationItem]:
    """Backfill abstract/authors/venue/doi/published_at for an item that
    predates automatic enrichment (added before titlefetch.enrich_paper_metadata
    existed, or where it failed at add-time) - matched by id, since the
    dashboard already knows exactly which item it's re-fetching for. Only
    overwrites fields the caller actually found something for; never clears
    a field back to empty just because this particular fetch came up short
    on it. Returns None if no item with that id exists."""
    items = load_curation(data_dir)
    updated_item: Optional[CurationItem] = None
    updated_items: List[CurationItem] = []
    for item in items:
        if item.id != item_id:
            updated_items.append(item)
            continue
        updated_item = CurationItem(
            id=item.id,
            title=item.title,
            url=item.url,
            urgency=item.urgency,
            note=item.note,
            source=item.source,
            paper_identifier=item.paper_identifier,
            paper_title=item.paper_title,
            added_at=item.added_at,
            rating=item.rating,
            abstract=abstract.strip() or item.abstract,
            authors=list(authors) if authors else item.authors,
            venue=venue or item.venue,
            published_at=published_at or item.published_at,
            doi=doi or item.doi,
            full_text=item.full_text,
        )
        updated_items.append(updated_item)
    if updated_item is None:
        return None
    save_curation(data_dir, updated_items)
    return updated_item


def remove_curation_item(data_dir: Path, item_id: str) -> None:
    items = [item for item in load_curation(data_dir) if item.id != item_id]
    save_curation(data_dir, items)


def add_paper_to_curation(
    data_dir: Path,
    paper,
    urgency: str = DEFAULT_URGENCY,
    note: str = "",
    source: str = "latest-digest",
) -> CurationItem:
    return add_curation_item(
        data_dir=data_dir,
        title=paper.title,
        url=paper.url,
        urgency=urgency,
        note=note,
        source=source,
        paper_identifier=getattr(paper, "identifier", None),
        paper_title=paper.title,
        abstract=getattr(paper, "abstract", "") or "",
        authors=getattr(paper, "authors", None),
        venue=getattr(paper, "venue", None),
        published_at=_paper_published_at_str(paper),
        doi=getattr(paper, "doi", None),
        full_text=getattr(paper, "full_text", "") or "",
    )


def build_curation_profile(items: Iterable[CurationItem], generic_terms: Iterable[str] = ()) -> CurationProfile:
    """generic_terms: your field's general words (the profile's broader
    field words and field name) - shared by everything you save, so not
    worth learning from."""
    generic = {word for term in generic_terms for word in re.split(r"[^a-z0-9]+", (term or "").lower()) if word}
    exact_keys: Set[str] = set()
    term_weights: Dict[str, float] = {}
    for item in items:
        if item.rating is not None and item.rating < 3:
            # Rated down: it shouldn't boost look-alikes. preferences.py pushes
            # them down instead.
            continue
        urgency_weight = _urgency_weight(item.urgency)
        rating_weight = 1.0
        if item.rating is not None:
            rating_weight = max(0.4, min(item.rating / 5.0, 1.4))
        item_weight = urgency_weight * rating_weight
        for value in [item.id, item.title, item.url, item.paper_identifier, item.paper_title]:
            if value:
                exact_keys.add(_normalize_key(value))
        for token in _extract_terms(" ".join(filter(None, [item.title, item.paper_title, item.note]))) - generic:
            term_weights[token] = max(term_weights.get(token, 0.0), item_weight)
    return CurationProfile(exact_keys=exact_keys, term_weights=term_weights)


def recommend_items(items: Iterable[CurationItem], limit: int = 10) -> List[CurationItem]:
    return sorted(items, key=_sort_key)[:limit]


def parse_curation_urgency(value: str) -> str:
    return _normalize_urgency(value)


def paper_dedupe_key(paper: Paper) -> str:
    for value in [paper.identifier, paper.doi, paper.url, paper.title]:
        if value:
            return _normalize_key(value)
    return ""


def paper_identifying_values(paper: Paper) -> Set[str]:
    """Every non-empty identifying value for a paper, normalized - unlike
    paper_dedupe_key()'s single reduced key, matching on this whole set
    catches e.g. a paper known by PMID here and by DOI there as the same
    paper. Used specifically for reading-list dedup (find_existing_item,
    _upsert_item), where a missed match means a real duplicate row the user
    has to clean up by hand - not just a cosmetic ranking quirk."""
    return {_normalize_key(value) for value in (paper.identifier, paper.doi, paper.url, paper.title) if value}


def _item_identifying_values(item: CurationItem) -> Set[str]:
    values = {
        _normalize_key(value)
        for value in (item.paper_identifier, item.doi, item.url, item.title, item.paper_title)
        if value
    }
    return values


def find_existing_item(items: Iterable[CurationItem], paper: Paper) -> Optional[CurationItem]:
    """Check whether a paper is already anywhere in the pool (any urgency).

    Used by the automated "tomorrow" preview generator, which must never
    clobber a decision you already made about a paper (e.g. you moved it to
    "general" yesterday) - it should only ever add genuinely new suggestions.
    Matches on ANY shared identifying value (identifier/doi/url/title), not
    just whichever one happens to be highest-priority for both sides - a
    paper you first saved from PubMed (keyed by PMID) and later re-added
    from the publisher's page (keyed by DOI, no PMID) is still the same
    paper even though neither side's single "preferred" key matches the
    other's.
    """
    paper_values = paper_identifying_values(paper)
    if not paper_values:
        return None
    for item in items:
        if _item_identifying_values(item) & paper_values:
            return item
    return None


def match_items_for_full_text(
    items: Iterable[CurationItem], text: str, doi: Optional[str] = None, limit: int = 5
) -> List[Tuple[CurationItem, str]]:
    """Which reading-list papers a captured full text (a shared PDF or page
    selection) belongs to: same DOI, or the paper's title near the start of
    the text. Compared with all punctuation and spacing removed, so line
    breaks and hyphenation in a PDF don't get in the way. DOI matches first,
    then by urgency. Returns (item, "doi" | "title") pairs."""
    head = _squashed(text[:8000])
    doi = (doi or "").lower()
    matches: List[Tuple[CurationItem, str]] = []
    for item in items:
        item_doi = (item.doi or "").lower()
        if doi and item_doi == doi:
            matches.append((item, "doi"))
            continue
        title = _squashed(_title_without_site(item.paper_title or item.title))
        # Short titles ("Editorial", "Reply") would match far too much.
        if len(title) >= 25 and title in head:
            matches.append((item, "title"))
    matches.sort(key=lambda match: (0 if match[1] == "doi" else 1, _urgency_rank(match[0].urgency)))
    return matches[:limit]


def _squashed(text: str) -> str:
    return "".join(character for character in text.lower() if character.isalnum())


def _title_without_site(title: str) -> str:
    # Page titles saved from the browser: "Title | Nature Communications",
    # "Title - ScienceDirect".
    title = title.split(" | ")[0]
    head, separator, tail = title.rpartition(" - ")
    if separator and len(tail.split()) <= 4 and len(head) > len(tail):
        title = head
    return title.strip()


def curation_item_to_paper(item: CurationItem, require_content: bool = True) -> Optional[Paper]:
    """Reconstruct a Paper from a curated item, if there's anything to judge
    or narrate it by - an abstract or full text. Items added by URL only,
    where the page's metadata couldn't be scraped, have neither; with
    require_content=False they still come back, as a reference to look the
    paper up by (e.g. for its full text)."""
    if require_content and not item.abstract and not item.full_text:
        return None
    published_at = _parse_iso_datetime(item.published_at) or datetime.now(timezone.utc)
    return Paper(
        title=item.paper_title or item.title,
        abstract=item.abstract,
        url=item.url,
        source=item.source,
        published_at=published_at,
        authors=list(item.authors),
        venue=item.venue,
        doi=item.doi,
        identifier=item.paper_identifier,
        full_text=item.full_text,
    )


def _paper_published_at_str(paper) -> Optional[str]:
    published_at = getattr(paper, "published_at", None)
    if published_at is None:
        return None
    try:
        return published_at.isoformat()
    except AttributeError:
        return str(published_at)


def _parse_iso_datetime(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _item_from_json(payload: dict) -> CurationItem:
    return CurationItem(
        id=str(payload.get("id") or uuid.uuid4().hex),
        title=str(payload.get("title") or "").strip(),
        url=str(payload.get("url") or "").strip(),
        urgency=_normalize_urgency(str(payload.get("urgency") or DEFAULT_URGENCY)),
        note=str(payload.get("note") or "").strip(),
        source=str(payload.get("source") or "manual"),
        paper_identifier=payload.get("paper_identifier"),
        paper_title=payload.get("paper_title"),
        added_at=str(payload.get("added_at") or ""),
        rating=float(payload["rating"]) if payload.get("rating") is not None else None,
        abstract=str(payload.get("abstract") or ""),
        authors=list(payload.get("authors") or []),
        venue=payload.get("venue"),
        published_at=payload.get("published_at"),
        doi=payload.get("doi"),
        full_text=str(payload.get("full_text") or ""),
    )


def _upsert_item(items: List[CurationItem], new_item: CurationItem) -> List[CurationItem]:
    # Matches on ANY shared identifying value, not one reduced key (see
    # find_existing_item's docstring for why) - so this can now match more
    # than one existing item at once (e.g. two older entries for the same
    # paper added under different identifiers before this fix existed).
    # Merge the new item into the FIRST match and fold any others into it
    # too, rather than leaving lingering duplicates behind.
    new_values = _item_identifying_values(new_item)
    matches = [item for item in items if new_values and (_item_identifying_values(item) & new_values)]
    if not matches:
        return items + [new_item]

    merged = new_item
    for item in matches:
        urgency = item.urgency if _urgency_rank(item.urgency) <= _urgency_rank(merged.urgency) else merged.urgency
        merged = CurationItem(
            id=matches[0].id,
            title=merged.title or item.title,
            url=merged.url or item.url,
            urgency=urgency,
            note=merged.note or item.note,
            source=merged.source or item.source,
            paper_identifier=merged.paper_identifier or item.paper_identifier,
            paper_title=merged.paper_title or item.paper_title,
            added_at=item.added_at or merged.added_at,
            rating=merged.rating if merged.rating is not None else item.rating,
            abstract=merged.abstract or item.abstract,
            authors=merged.authors or item.authors,
            venue=merged.venue or item.venue,
            published_at=merged.published_at or item.published_at,
            doi=merged.doi or item.doi,
            full_text=merged.full_text or item.full_text,
        )

    match_ids = {item.id for item in matches}
    updated = [item for item in items if item.id not in match_ids]
    updated.append(merged)
    return updated


def _sort_key(item: CurationItem):
    return (_urgency_rank(item.urgency), item.added_at or "", item.title.lower())


def _normalize_urgency(value: str) -> str:
    value = str(value or DEFAULT_URGENCY).strip().lower().replace(" ", "_")
    return value if value in URGENCY_ORDER else DEFAULT_URGENCY


def _urgency_rank(value: str) -> int:
    return URGENCY_ORDER.get(_normalize_urgency(value), URGENCY_ORDER[DEFAULT_URGENCY])


def _urgency_weight(value: str) -> float:
    return {"tomorrow": 1.4, "this_week": 1.0, "general": 0.6}.get(_normalize_urgency(value), 0.6)


def _normalize_key(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def _extract_terms(text: str) -> Set[str]:
    tokens = set()
    for raw_token in re.split(r"[^a-z0-9]+", text.lower()):
        token = raw_token.strip()
        if len(token) < 4 or token in STOPWORDS:
            continue
        tokens.add(token)
    return tokens
