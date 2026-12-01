from __future__ import annotations

import html
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import List, Optional

MAX_BYTES = 2_000_000
USER_AGENT = "Mozilla/5.0 (compatible; NeuroNewsBot/1.0; +https://github.com/)"
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_ARXIV_ID_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([\w.\-]+?)(?:v\d+)?(?:\.pdf)?(?:[?#]|$)", re.IGNORECASE)
_PUBMED_ID_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", re.IGNORECASE)
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s/?#\"']+", re.IGNORECASE)
_META_ABSTRACT_KEYS = ("citation_abstract", "og:description", "description")


@dataclass(frozen=True)
class PageMetadata:
    title: Optional[str] = None
    abstract: str = ""
    authors: List[str] = field(default_factory=list)
    venue: Optional[str] = None
    doi: Optional[str] = None
    published_at: Optional[str] = None


def fetch_page_title(url: str, timeout: float = 6.0) -> Optional[str]:
    text = _fetch_html(url, timeout)
    return _extract_title(text) if text else None


def enrich_paper_metadata(url: str, timeout: float = 6.0) -> PageMetadata:
    """Best-effort: given just a URL (e.g. from the Firefox extension, which
    only ever sends title+URL), try to recover a real abstract/authors/venue.
    Without this, a saved item either can never compete for an episode slot
    at all ("this_week"/"general" require an abstract to be eligible) or gets
    relegated to a thin one-line brief mention ("tomorrow", sorted behind any
    item that does have an abstract). Never raises - any failure just yields
    an empty PageMetadata, so a save is never blocked by this."""
    arxiv_match = _ARXIV_ID_RE.search(url)
    if arxiv_match:
        from .sources import fetch_arxiv_paper_by_id

        paper = _safe_call(fetch_arxiv_paper_by_id, arxiv_match.group(1))
        if paper is not None:
            return _metadata_from_paper(paper)

    pubmed_match = _PUBMED_ID_RE.search(url)
    if pubmed_match:
        from .sources import fetch_pubmed_paper_by_id

        paper = _safe_call(fetch_pubmed_paper_by_id, pubmed_match.group(1))
        if paper is not None:
            return _metadata_from_paper(paper)

    return _scrape_generic_metadata(url, timeout)


def _metadata_from_paper(paper) -> PageMetadata:
    published_at = None
    try:
        published_at = paper.published_at.isoformat()
    except AttributeError:
        pass
    return PageMetadata(
        title=paper.title,
        abstract=paper.abstract,
        authors=list(paper.authors),
        venue=paper.venue,
        doi=paper.doi,
        published_at=published_at,
    )


MIN_ABSTRACT_WORDS = 120


def _scrape_generic_metadata(url: str, timeout: float) -> PageMetadata:
    text = _fetch_html(url, timeout)
    if text:
        abstract = ""
        for key in _META_ABSTRACT_KEYS:
            abstract = _meta_content(text, key) or ""
            if abstract:
                break
        metadata = PageMetadata(
            title=_extract_title(text),
            abstract=abstract,
            authors=_meta_content_all(text, "citation_author"),
            venue=_meta_content(text, "citation_journal_title"),
            doi=_meta_content(text, "citation_doi"),
            published_at=_normalize_citation_date(
                _meta_content(text, "citation_publication_date") or _meta_content(text, "citation_online_date")
            ),
        )
    else:
        # Some publisher sites (MIT Press Direct, at least) block a plain
        # server-side request outright and return nothing at all - fall back
        # to a DOI embedded directly in the URL path itself (common for sites
        # that build the URL as .../doi/10.xxxx/yyyy/...), if there is one.
        metadata = PageMetadata(doi=_extract_doi_from_url(url))

    # Some publishers (Frontiers, at least) truncate their own citation_abstract
    # meta tag to a short teaser rather than the real abstract, and some block
    # scraping entirely. Most indexed biomedical articles are also on PubMed
    # with the full abstract, so use whatever DOI we have to upgrade a
    # suspiciously short (or missing) scrape rather than settle for a stub
    # that's barely more useful than no abstract at all.
    doi = metadata.doi or _extract_doi_from_url(url)
    if doi and len(metadata.abstract.split()) < MIN_ABSTRACT_WORDS:
        from .sources import fetch_pubmed_paper_by_doi

        paper = _safe_call(fetch_pubmed_paper_by_doi, doi)
        if paper is not None and len(paper.abstract.split()) > len(metadata.abstract.split()):
            upgraded = _metadata_from_paper(paper)
            metadata = PageMetadata(
                title=metadata.title or upgraded.title,
                abstract=upgraded.abstract,
                authors=metadata.authors or upgraded.authors,
                venue=metadata.venue or upgraded.venue,
                doi=doi,
                published_at=metadata.published_at or upgraded.published_at,
            )

    return metadata


def _extract_doi_from_url(url: str) -> Optional[str]:
    match = _DOI_RE.search(url)
    return match.group(0) if match else None


def _fetch_html(url: str, timeout: float) -> Optional[str]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type", "")
            if "text/html" not in content_type and content_type:
                return None
            raw = response.read(MAX_BYTES)
    except (urllib.error.URLError, ValueError, TimeoutError):
        return None

    charset = _detect_charset(content_type) or "utf-8"
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _extract_title(text: str) -> Optional[str]:
    match = _TITLE_RE.search(text)
    if not match:
        return None
    title = html.unescape(match.group(1))
    title = re.sub(r"\s+", " ", title).strip()
    return title or None


def _meta_tag_pattern(key: str) -> re.Pattern:
    escaped = re.escape(key)
    return re.compile(
        rf'<meta\s+[^>]*(?:name|property)=["\']{escaped}["\'][^>]*content=["\']([^"\']*)["\']'
        rf'|<meta\s+[^>]*content=["\']([^"\']*)["\'][^>]*(?:name|property)=["\']{escaped}["\']',
        re.IGNORECASE,
    )


def _meta_content(text: str, key: str) -> Optional[str]:
    match = _meta_tag_pattern(key).search(text)
    if not match:
        return None
    raw = match.group(1) or match.group(2)
    cleaned = _clean_meta_text(raw) if raw else ""
    return cleaned or None


def _meta_content_all(text: str, key: str) -> List[str]:
    results = []
    for match in _meta_tag_pattern(key).finditer(text):
        raw = match.group(1) or match.group(2)
        cleaned = _clean_meta_text(raw) if raw else ""
        if cleaned:
            results.append(cleaned)
    return results


def _clean_meta_text(raw: str) -> str:
    text = html.unescape(raw)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^abstract\s*[:.]?\s*", "", text, flags=re.IGNORECASE)
    return text


def _normalize_citation_date(raw: Optional[str]) -> Optional[str]:
    """Highwire citation_publication_date meta tags commonly use 'YYYY/MM/DD'
    or bare 'YYYY', not ISO 8601 - normalize so downstream ISO parsing
    (curation_item_to_paper) doesn't just silently drop the date."""
    if not raw:
        return None
    from datetime import datetime, timezone

    for fmt in ("%Y/%m/%d", "%Y/%m", "%Y-%m-%d", "%Y"):
        try:
            return datetime.strptime(raw.strip(), fmt).replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            continue
    return None


def _detect_charset(content_type: str) -> Optional[str]:
    match = re.search(r"charset=([\w-]+)", content_type, re.IGNORECASE)
    return match.group(1) if match else None


def _safe_call(func, *args):
    try:
        return func(*args)
    except Exception:
        return None
