"""Finding the researchers, journals and papers to put in your interest
profile - what the dashboard's and the app's "add" boxes search with.

All free, keyless APIs: ORCID's public search (who someone is), Europe PMC
(their papers; papers by DOI/title), Crossref (journals by name). Google
Scholar and university pages are read for a name, affiliation and - when
the page links one - an ORCID iD. With an OpenAlex key, OpenAlex adds its
author and work IDs (what paper selection then follows), people ORCID
doesn't find, and papers Europe PMC doesn't index.

Each finder returns (candidates, note): the note says what went wrong or
what to try instead when nothing (useful) turned up.
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import List, Optional, Tuple

from . import openalex
from .interest_profile import Journal, KeyPaper, Researcher, split_name
from .titlefetch import USER_AGENT, enrich_paper_metadata

ORCID_SEARCH = "https://pub.orcid.org/v3.0/expanded-search/"
EUROPE_PMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
CROSSREF_JOURNALS = "https://api.crossref.org/journals"
_ORCID_RE = re.compile(r"\b(\d{4}-\d{4}-\d{4}-\d{3}[\dX])\b")
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s?#\"'<>]+", re.IGNORECASE)
_PMID_RE = re.compile(r"(?:pubmed\.ncbi\.nlm\.nih\.gov/|^)(\d{6,9})/?$")
_PMCID_RE = re.compile(r"\b(PMC\d+)\b", re.IGNORECASE)
_ARXIV_RE = re.compile(r"(?:arxiv\.org/(?:abs|pdf)/|^arxiv:)(\d{4}\.\d{4,5})", re.IGNORECASE)
_TIMEOUT = 15
MAX_CANDIDATES = 6


@dataclass(frozen=True)
class ResearcherCandidate:
    researcher: Researcher
    # Where they've worked, per ORCID - to tell namesakes apart.
    institutions: List[str] = field(default_factory=list)
    # Their papers in Europe PMC (or OpenAlex), and the newest one's title.
    paper_count: Optional[int] = None
    latest_paper: str = ""
    counted_in: str = "Europe PMC"


@dataclass(frozen=True)
class JournalCandidate:
    journal: Journal
    publisher: str = ""
    paper_count: Optional[int] = None


@dataclass(frozen=True)
class PaperCandidate:
    paper: KeyPaper
    cited_by: Optional[int] = None


def find_researchers(query: str, affiliation: str = "") -> Tuple[List[ResearcherCandidate], str]:
    """By name (+ affiliation), ORCID iD, or a Google Scholar / university page URL."""
    query, affiliation = query.strip(), affiliation.strip()
    if not query:
        return [], "Type a name, or paste an ORCID iD, Google Scholar or university page link."
    page_url = ""
    orcid_match = _ORCID_RE.search(query)
    if not orcid_match and query.lower().startswith(("http://", "https://")):
        page_url = query
        page = _read_profile_page(query)
        if page is None:
            hint = " Google Scholar often blocks servers." if "scholar.google" in query else ""
            return [], f"Couldn't read that page.{hint} Type the name and university instead."
        name, page_affiliation, page_orcid = page
        if page_orcid:
            orcid_match = _ORCID_RE.search(page_orcid)
        elif not name:
            return [], "Couldn't find a name on that page - type the name and university instead."
        query, affiliation = name or query, affiliation or page_affiliation
    if orcid_match:
        candidates = _orcid_search(f"orcid:{orcid_match.group(1)}")
        if not candidates:
            return [], f"ORCID has no public record for {orcid_match.group(1)}."
    else:
        name_query = f'given-and-family-names:"{_quote(query)}"'
        candidates = _orcid_search(f'{name_query} AND affiliation-org-name:"{_quote(affiliation)}"') if affiliation else []
        if not candidates:
            candidates = _orcid_search(name_query)
        candidates += _openalex_authors(query, {c.researcher.orcid for c in candidates})
        candidates.sort(key=lambda c: not _mentions(c.institutions, affiliation))
        # Not everyone has an ORCID iD (or a public one): name + affiliation works too, less precisely.
        given, family = split_name(query)
        candidates = candidates[: MAX_CANDIDATES - 1] + [
            ResearcherCandidate(Researcher(name=query, affiliation=affiliation, given_names=given, family_name=family))
        ]
    candidates = [_with_url(c, page_url) for c in candidates[:MAX_CANDIDATES]]
    with ThreadPoolExecutor(max_workers=MAX_CANDIDATES) as pool:
        candidates = list(pool.map(_with_paper_count, candidates))
    return candidates, ""


def find_journals(query: str) -> Tuple[List[JournalCandidate], str]:
    query = query.strip()
    if not query:
        return [], "Type a journal name."
    body = _get(CROSSREF_JOURNALS + "?" + urllib.parse.urlencode({"query": query, "rows": MAX_CANDIDATES}))
    if body is None:
        return [], "Couldn't reach Crossref's journal list - try again in a moment."
    candidates = []
    for item in json.loads(body).get("message", {}).get("items", []):
        title = html.unescape(item.get("title") or "").strip()
        if title:
            candidates.append(JournalCandidate(
                Journal(title=title, issns=list(dict.fromkeys(item.get("ISSN") or []))),
                publisher=html.unescape(item.get("publisher") or ""),
                paper_count=(item.get("counts") or {}).get("total-dois"),
            ))
    return candidates, "" if candidates else f"No journal called \"{query}\" found."


def find_papers(query: str) -> Tuple[List[PaperCandidate], str]:
    """By DOI, a link (PubMed, PMC, arXiv, doi.org, a journal page) or a title."""
    query = query.strip()
    if not query:
        return [], "Paste a DOI or link, or type the title."
    europe_pmc_query = _paper_query(query)
    if europe_pmc_query is None and query.lower().startswith(("http://", "https://")):
        metadata = enrich_paper_metadata(query)
        if metadata.doi:
            europe_pmc_query = f'DOI:"{metadata.doi}"'
        elif metadata.title:
            europe_pmc_query = f'TITLE:"{_quote(metadata.title)}"'
        else:
            return [], "Couldn't read that page - paste the paper's DOI or title instead."
    results = _europe_pmc(europe_pmc_query or f'TITLE:"{_quote(query)}"', MAX_CANDIDATES)
    if results is None:
        return [], "Couldn't reach Europe PMC - try again in a moment."
    arxiv = _ARXIV_RE.search(query)
    if not results and arxiv:
        return _arxiv_candidate(arxiv.group(1))
    if not results and europe_pmc_query is None:
        # Not the exact title: Europe PMC's own ranking of the words.
        results = _europe_pmc(query, MAX_CANDIDATES) or []
    candidates = [_paper_candidate(result) for result in results]
    candidates = [c for c in candidates if c is not None]
    if not candidates and openalex.enabled():
        doi = _DOI_RE.search(query)
        works = [w for w in [openalex.work_by_doi(doi.group(0).rstrip("."))] if w] if doi else openalex.search_works(query, MAX_CANDIDATES)
        candidates = [c for c in map(_openalex_paper_candidate, works) if c is not None]
        if candidates:
            return candidates, ""
    if openalex.enabled():
        with ThreadPoolExecutor(max_workers=MAX_CANDIDATES) as pool:
            candidates = list(pool.map(_with_openalex_work, candidates))
    return candidates, "" if candidates else "Europe PMC doesn't have that paper - try its DOI or exact title."


def _arxiv_candidate(arxiv_id: str) -> Tuple[List[PaperCandidate], str]:
    """A preprint Europe PMC doesn't index (most non-biology arXiv): kept for
    the screener to see; newer papers citing it are only found through
    OpenAlex."""
    from .sources import fetch_arxiv_paper_by_id

    paper = fetch_arxiv_paper_by_id(arxiv_id)
    if paper is None:
        return [], f"arXiv has no paper {arxiv_id}."
    authors = paper.authors[0] + (" et al." if len(paper.authors) > 1 else "") if paper.authors else ""
    key_paper = KeyPaper(
        title=paper.title.rstrip("."), url=f"https://arxiv.org/abs/{arxiv_id}", doi=f"10.48550/arXiv.{arxiv_id}",
        authors=authors, year=str(paper.published_at.year), venue="arXiv",
    )
    candidate = _with_openalex_work(PaperCandidate(key_paper))
    if candidate.paper.openalex_id:
        return [candidate], ""
    return [candidate], "Europe PMC doesn't index this preprint, so newer papers citing it won't be looked for."


def _with_openalex_work(candidate: PaperCandidate) -> PaperCandidate:
    work = openalex.work_by_doi(candidate.paper.doi) if candidate.paper.doi and openalex.enabled() else None
    if not work:
        return candidate
    return replace(candidate, paper=replace(candidate.paper, openalex_id=openalex.short_id(work.get("id", ""))))


def _openalex_paper_candidate(work: dict) -> Optional[PaperCandidate]:
    title = re.sub(r"<[^>]+>", "", work.get("title") or "").strip().rstrip(".")
    if not title:
        return None
    names = [a["author"]["display_name"] for a in work.get("authorships") or [] if (a.get("author") or {}).get("display_name")]
    doi = re.sub(r"^https?://doi\.org/", "", work.get("doi") or "").lower()
    location = work.get("primary_location") or {}
    return PaperCandidate(
        KeyPaper(
            title=title,
            doi=doi,
            url=f"https://doi.org/{doi}" if doi else location.get("landing_page_url") or work.get("id", ""),
            authors=names[0] + (" et al." if len(names) > 1 else "") if names else "",
            year=(work.get("publication_date") or "")[:4],
            venue=((location.get("source") or {}).get("display_name") or ""),
            openalex_id=openalex.short_id(work.get("id", "")),
        ),
        cited_by=work.get("cited_by_count"),
    )


def _paper_query(query: str) -> Optional[str]:
    arxiv = _ARXIV_RE.search(query)
    if arxiv:
        return f'DOI:"10.48550/arxiv.{arxiv.group(1)}"'
    doi = _DOI_RE.search(query)
    if doi:
        return f'DOI:"{doi.group(0).rstrip(".")}"'
    pmcid = _PMCID_RE.search(query)
    if pmcid:
        return f"PMCID:{pmcid.group(1).upper()}"
    pmid = _PMID_RE.search(query)
    if pmid:
        return f"EXT_ID:{pmid.group(1)} AND SRC:MED"
    return None


def _paper_candidate(result: dict) -> Optional[PaperCandidate]:
    title = html.unescape(re.sub(r"<[^>]+>", "", result.get("title") or "")).strip().rstrip(".")
    if not title or not result.get("id") or not result.get("source"):
        return None
    doi = result.get("doi") or ""
    pmid = result.get("pmid")
    url = f"https://doi.org/{doi}" if doi else (f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "")
    authors = result.get("authorString") or ""
    if authors.count(",") > 2:
        authors = authors.split(",")[0] + " et al."
    return PaperCandidate(
        KeyPaper(
            title=title,
            doi=doi,
            url=url,
            europe_pmc_id=f"{result['source']}:{result['id']}",
            authors=authors.rstrip("."),
            year=str(result.get("pubYear") or ""),
            venue=result.get("journalTitle") or result.get("bookOrReportDetails", {}).get("publisher", "") or "",
        ),
        cited_by=result.get("citedByCount"),
    )


def _orcid_search(query: str) -> List[ResearcherCandidate]:
    body = _get(ORCID_SEARCH + "?" + urllib.parse.urlencode({"q": query, "rows": MAX_CANDIDATES}), accept="application/json")
    if body is None:
        return []
    candidates = []
    for record in json.loads(body).get("expanded-result") or []:
        given = _capitalised((record.get("given-names") or "").strip())
        family = _capitalised((record.get("family-names") or "").strip())
        if not family:
            continue
        institutions = list(dict.fromkeys(record.get("institution-name") or []))
        candidates.append(ResearcherCandidate(
            Researcher(
                name=f"{given} {family}".strip(),
                affiliation=institutions[-1] if institutions else "",
                orcid=record.get("orcid-id") or "",
                given_names=given,
                family_name=family,
            ),
            institutions=institutions,
        ))
    return candidates


def _openalex_authors(name: str, known_orcids) -> List[ResearcherCandidate]:
    """OpenAlex's people by this name that ORCID didn't turn up - with the
    institutions OpenAlex has seen them at."""
    candidates = []
    for author in openalex.search_authors(name, MAX_CANDIDATES) if openalex.enabled() else []:
        orcid_match = _ORCID_RE.search(author.get("orcid") or "")
        orcid = orcid_match.group(1) if orcid_match else ""
        if (orcid and orcid in known_orcids) or not author.get("display_name"):
            continue
        institutions = [i.get("display_name") for i in author.get("last_known_institutions") or [] if i.get("display_name")]
        institutions = list(dict.fromkeys(
            [(a.get("institution") or {}).get("display_name") for a in reversed(author.get("affiliations") or [])] + institutions
        ))
        institutions = [i for i in institutions if i]
        given, family = split_name(author["display_name"])
        candidates.append(ResearcherCandidate(
            Researcher(
                name=author["display_name"], affiliation=institutions[-1] if institutions else "", orcid=orcid,
                given_names=given, family_name=family, openalex_id=openalex.short_id(author.get("id", "")),
            ),
            institutions=institutions,
            paper_count=author.get("works_count"),
            counted_in="OpenAlex",
        ))
    return candidates


def _with_url(candidate: ResearcherCandidate, url: str) -> ResearcherCandidate:
    if not url:
        return candidate
    return replace(candidate, researcher=replace(candidate.researcher, url=url))


def _with_paper_count(candidate: ResearcherCandidate) -> ResearcherCandidate:
    # Only papers linked to the ORCID iD where there is one, so namesakes don't all show the same count.
    researcher = candidate.researcher
    if researcher.orcid and not researcher.openalex_id and openalex.enabled():
        author = openalex.author_by_orcid(researcher.orcid)
        if author:
            researcher = replace(researcher, openalex_id=openalex.short_id(author.get("id", "")))
            candidate = replace(candidate, researcher=researcher)
    if candidate.counted_in == "OpenAlex":
        return _with_openalex_latest(candidate)
    query = f'AUTHORID:"{researcher.orcid}"' if researcher.orcid else researcher_query(researcher)
    body = _get(EUROPE_PMC_SEARCH + "?" + urllib.parse.urlencode({
        "query": query, "format": "json", "resultType": "lite", "pageSize": 1, "sort": "FIRST_PDATE_D desc",
    }))
    if body is None:
        return candidate
    data = json.loads(body)
    results = data.get("resultList", {}).get("result", [])
    latest = ""
    if results:
        latest = html.unescape(re.sub(r"<[^>]+>", "", results[0].get("title") or "")).strip()
        if results[0].get("pubYear"):
            latest += f" ({results[0]['pubYear']})"
    return replace(candidate, paper_count=data.get("hitCount"), latest_paper=latest)


def _with_openalex_latest(candidate: ResearcherCandidate) -> ResearcherCandidate:
    works = openalex.works({"authorships.author.id": candidate.researcher.openalex_id, "type": "article|preprint|review"}, limit=1)
    if not works:
        return candidate
    latest = re.sub(r"<[^>]+>", "", works[0].get("title") or "").strip()
    year = (works[0].get("publication_date") or "")[:4]
    return replace(candidate, latest_paper=f"{latest} ({year})" if year else latest)


def researcher_query(researcher: Researcher) -> str:
    """Europe PMC query for someone's papers: their ORCID iD where papers are
    linked to it, plus name + affiliation (which also catches papers not
    linked yet). A name alone only when there's nothing else to go on - it
    picks up namesakes."""
    by_name = f'AUTH:"{_quote(researcher.surname_and_initials())}"'
    if researcher.affiliation:
        by_name += f' AND AFF:"{_quote(_short_affiliation(researcher.affiliation))}"'
    if not researcher.orcid:
        return f"({by_name})"
    if not researcher.affiliation:
        return f'(AUTHORID:"{researcher.orcid}")'
    return f'(AUTHORID:"{researcher.orcid}" OR ({by_name}))'


def _short_affiliation(affiliation: str) -> str:
    """The distinctive part: "University of Oxford" -> "Oxford"; "Radboud
    Universiteit" -> "Radboud". Affiliation strings in papers vary a lot."""
    words = [w for w in re.split(r"[\s,]+", affiliation) if w]
    generic = {"university", "universiteit", "universität", "universite", "université", "of", "the", "institute", "college", "school", "and"}
    distinctive = [w for w in words if w.lower() not in generic]
    return " ".join(distinctive[:2]) or affiliation


def _read_profile_page(url: str) -> Optional[Tuple[str, str, str]]:
    """(name, affiliation, orcid) from a Google Scholar or university page."""
    text = _get(url, accept="text/html", user_agent="Mozilla/5.0")
    if not text:
        return None
    orcid = _ORCID_RE.search(text)
    if "scholar.google" in url:
        name = re.search(r'id="gsc_prf_in"[^>]*>(.*?)<', text)
        affiliation = re.search(r'class="gsc_prf_il"[^>]*>(.*?)</div>', text, re.DOTALL)
        if not name:
            return None  # a consent or "unusual traffic" page
        return (
            _strip_tags(name.group(1)),
            _strip_tags(affiliation.group(1)).split(",")[-1].strip() if affiliation else "",
            orcid.group(1) if orcid else "",
        )
    title = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', text) or re.search(r"<title[^>]*>(.*?)</title>", text, re.DOTALL)
    site = re.search(r'<meta[^>]+property="og:site_name"[^>]+content="([^"]+)"', text)
    # "Professor Jane Smith | Department of Psychiatry" -> "Jane Smith"
    name = re.split(r"\s+[|\-–—:]\s+", _strip_tags(title.group(1)))[0] if title else ""
    name = re.sub(r"^(?:Prof(?:essor)?|Dr|Mr|Ms|Mrs)\.?\s+", "", name, flags=re.IGNORECASE).strip()
    return name if len(name.split()) <= 5 else "", _strip_tags(site.group(1)) if site else "", orcid.group(1) if orcid else ""


def _europe_pmc(query: str, page_size: int) -> Optional[List[dict]]:
    body = _get(EUROPE_PMC_SEARCH + "?" + urllib.parse.urlencode({
        "query": query, "format": "json", "resultType": "lite", "pageSize": page_size,
    }))
    return None if body is None else json.loads(body).get("resultList", {}).get("result", [])


def _get(url: str, accept: str = "application/json", user_agent: str = USER_AGENT) -> Optional[str]:
    request = urllib.request.Request(url, headers={"User-Agent": user_agent, "Accept": accept})
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
            return response.read(3_000_000).decode("utf-8", errors="replace")
    except (urllib.error.URLError, ValueError, TimeoutError, ConnectionError):
        return None


def _mentions(institutions: List[str], affiliation: str) -> bool:
    words = [w.lower() for w in re.findall(r"\w{4,}", affiliation)]
    return bool(words) and any(any(w in inst.lower() for w in words) for inst in institutions)


def _capitalised(name: str) -> str:
    """"ole jensen" -> "Ole Jensen"; names with any capitals are left alone ("van Es")."""
    return name.title() if name.islower() else name


def _quote(value: str) -> str:
    return value.replace('"', " ").strip()


def _strip_tags(value: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value)).split())
