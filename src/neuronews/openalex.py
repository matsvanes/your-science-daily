"""OpenAlex (openalex.org): a scholarly index of nearly every paper and
preprint, used when OPENALEX_API_KEY is set. It adds what the keyless
sources can't do:
- full text of preprints the day they're posted (bioRxiv, medRxiv,
  PsyArXiv, Research Square...) and of open-access papers outside PubMed
  Central - OpenAlex's own parse of the PDF (GROBID TEI XML), where Europe
  PMC has a bioRxiv preprint's text only weeks later, if at all;
- researchers by OpenAlex author ID (which knows their institutions), not
  name + affiliation;
- newer papers citing a key paper, including arXiv-only ones.

Without the key every function here returns None / [] and the keyless
sources (arXiv, Europe PMC, ORCID, Crossref) do the job alone - as they do
when OpenAlex fails.

Cost against the free key's $1/day: a list or filter query $0.0001, a
search $0.001, a single record by ID nothing, a full-text download $0.01.
A day's selection uses a few cents.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from typing import Dict, Iterable, List, Optional

from .models import Paper

API = "https://api.openalex.org"
CONTENT = "https://content.openalex.org"
USER_AGENT = "neuronews/0.1 (personal research-paper podcast)"
_TIMEOUT = 30
MAX_PER_PAGE = 200
DOI_BATCH_SIZE = 50
WORK_FIELDS = "id,doi,title,type,publication_date,ids,authorships,primary_location,abstract_inverted_index,has_content"
_ARXIV_DOI_RE = re.compile(r"^10\.48550/arxiv\.(.+)$", re.IGNORECASE)
_ARXIV_URL_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})", re.IGNORECASE)
_ID_RE = re.compile(r"\b([WAS]\d+)\b")


def api_key() -> str:
    return os.environ.get("OPENALEX_API_KEY", "").strip()


def enabled() -> bool:
    return bool(api_key())


def get(path: str, params: Optional[Dict[str, object]] = None) -> Optional[dict]:
    """GET <API><path> as JSON; None without a key, for a missing record, or
    on failure (with a warning - never the URL, which carries the key)."""
    body = _fetch(API + path, params)
    if body is None:
        return None
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        print(f"[neuronews] OpenAlex sent something that isn't JSON for {path}.", file=sys.stderr)
        return None


def short_id(value: str) -> str:
    """"https://openalex.org/W123" -> "W123"; "" if there's no ID in it."""
    match = _ID_RE.search(value or "")
    return match.group(1) if match else ""


def author_by_orcid(orcid: str) -> Optional[dict]:
    return get(f"/authors/orcid:{orcid}") if orcid else None


def search_authors(name: str, per_page: int = 5) -> List[dict]:
    data = get("/authors", {"search": name, "per-page": per_page})
    return (data or {}).get("results") or []


def work_by_doi(doi: str) -> Optional[dict]:
    return get(f"/works/doi:{doi.lower()}", {"select": WORK_FIELDS}) if doi else None


def search_works(title: str, per_page: int = 5) -> List[dict]:
    data = get("/works", {"search": title, "per-page": per_page, "select": WORK_FIELDS + ",cited_by_count"})
    return (data or {}).get("results") or []


def works(filters: Dict[str, str], limit: int = 25, sort: str = "publication_date:desc") -> Optional[List[dict]]:
    """Works matching every filter (values already in OpenAlex syntax,
    "a|b" for either), newest first; None if OpenAlex couldn't be asked."""
    filter_text = ",".join(f"{key}:{value}" for key, value in filters.items())
    found: List[dict] = []
    page = 1
    while len(found) < limit:
        data = get("/works", {"filter": filter_text, "sort": sort, "per-page": min(limit, MAX_PER_PAGE), "page": page, "select": WORK_FIELDS})
        if data is None:
            return found or None
        results = data.get("results") or []
        found += results
        if len(results) < min(limit, MAX_PER_PAGE):
            break
        page += 1
    return found[:limit]


def works_with_full_text(dois: Iterable[str]) -> Optional[Dict[str, str]]:
    """DOI -> work ID for those of the DOIs whose full text OpenAlex has;
    None if it couldn't be asked."""
    dois = sorted({doi.lower() for doi in dois if doi and "|" not in doi and "," not in doi})
    found: Dict[str, str] = {}
    for start in range(0, len(dois), DOI_BATCH_SIZE):
        batch = dois[start : start + DOI_BATCH_SIZE]
        data = get("/works", {"filter": f"doi:{'|'.join(batch)},has_content.grobid_xml:true", "per-page": DOI_BATCH_SIZE, "select": "id,doi"})
        if data is None:
            return None
        for work in data.get("results") or []:
            doi = _bare_doi(work.get("doi"))
            if doi:
                found[doi] = short_id(work.get("id"))
    return found


def full_text_xml(work_id: str) -> Optional[str]:
    """OpenAlex's GROBID TEI XML of the paper's PDF ($0.01 a time)."""
    return _fetch(f"{CONTENT}/works/{work_id}.grobid-xml") if work_id else None


def keyword_filter(keywords: Iterable[str]) -> str:
    """Any of the keywords in the title or abstract: '"a b"|c'."""
    terms = [k.replace('"', " ").replace("|", " ").replace(",", " ").strip() for k in keywords]
    return "|".join(f'"{term}"' if " " in term else term for term in terms if term)


def paper_from_work(work: dict) -> Optional[Paper]:
    """A work as a Paper in the shape the other sources give the same paper,
    so duplicates and already-aired papers line up: a PubMed paper by its
    PMID, an arXiv preprint by its arXiv URL. Anything else only if OpenAlex
    has its full text, keyed by the OpenAlex work - full text is what
    fulltext.py then fetches. None for papers whose text can't be had."""
    title = re.sub(r"<[^>]+>", "", work.get("title") or "").strip()
    if not title or not work.get("id"):
        return None
    ids = work.get("ids") or {}
    doi = _bare_doi(work.get("doi"))
    location = work.get("primary_location") or {}
    source = location.get("source") or {}
    authorships = work.get("authorships") or []
    common = dict(
        title=title,
        abstract=abstract_text(work.get("abstract_inverted_index")),
        published_at=_date(work.get("publication_date")),
        authors=[a["author"]["display_name"] for a in authorships if (a.get("author") or {}).get("display_name")],
        corresponding_authors=[
            a["author"]["display_name"] for a in authorships if a.get("is_corresponding") and (a.get("author") or {}).get("display_name")
        ],
        doi=doi,
    )
    pmid = short_number(ids.get("pmid"))
    if pmid:
        return Paper(url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", source="PubMed", venue=source.get("display_name") or "PubMed", identifier=pmid, **common)
    arxiv = _ARXIV_DOI_RE.match(doi or "") or _ARXIV_URL_RE.search(location.get("landing_page_url") or "")
    if arxiv:
        url = f"http://arxiv.org/abs/{arxiv.group(1)}"
        return Paper(url=url, source="arXiv", venue="arXiv", identifier=url, **common)
    if not (work.get("has_content") or {}).get("grobid_xml"):
        return None
    venue = location.get("raw_source_name") or re.sub(r"\s*\(.*\)$", "", source.get("display_name") or "") or "a preprint server"
    return Paper(
        url=f"https://doi.org/{doi}" if doi else location.get("landing_page_url") or work["id"],
        source="Preprint" if work.get("type") == "preprint" else "OpenAlex",
        venue=venue,
        identifier=work["id"],
        **common,
    )


def abstract_text(inverted_index: Optional[Dict[str, List[int]]]) -> str:
    """OpenAlex stores abstracts as word -> positions."""
    if not inverted_index:
        return ""
    words = sorted((position, word) for word, positions in inverted_index.items() for position in positions)
    return " ".join(word for _, word in words)


def short_number(value: Optional[str]) -> str:
    match = re.search(r"(\d+)/?$", value or "")
    return match.group(1) if match else ""


def _bare_doi(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", value, flags=re.IGNORECASE).lower() or None


def _date(value: Optional[str]) -> datetime:
    try:
        return datetime.combine(date.fromisoformat(value or ""), datetime.min.time(), tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def _fetch(url: str, params: Optional[Dict[str, object]] = None) -> Optional[str]:
    key = api_key()
    if not key:
        return None
    query = dict(params or {})
    query["api_key"] = key
    request = urllib.request.Request(url + "?" + urllib.parse.urlencode(query), headers={"User-Agent": USER_AGENT})
    where = url.replace(API, "").replace(CONTENT, "content")
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
            return response.read(15_000_000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            hint = " (today's free allowance is used up)" if exc.code == 429 else ""
            print(f"[neuronews] OpenAlex request failed ({exc.code}){hint}: {where}", file=sys.stderr)
        return None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"[neuronews] OpenAlex request failed ({exc.__class__.__name__}): {where}", file=sys.stderr)
        return None
