from __future__ import annotations

import html
import json
import sys
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Iterable, List, Optional, Sequence, Tuple

from . import openalex
from .interest_profile import InterestProfile
from .models import Paper


ARXIV_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
PUBMED_NS = {"atom": "http://www.w3.org/2005/Atom"}


def fetch_recent_papers(
    keywords: Iterable[str], max_results_per_source: int = 20, field_name: str = "", openalex_fields: Sequence[str] = ()
) -> List[Paper]:
    """Candidates for the automatic picks: only papers whose full text can be
    fetched can air, so the journal side comes from Europe PMC's open-access
    set rather than a plain PubMed search - a day's newest PubMed records
    are never in PubMed Central yet (0 of 150 checked, Oct 2026), while an
    open-access paper shows up in Europe PMC once its full text is there."""
    # No keywords: the field's name is the search.
    keywords = list(keywords) or ([field_name] if field_name.strip() else [])
    if not keywords:
        print("[neuronews] No keywords and no field name in the interest profile - nothing to search for.", file=sys.stderr)
        return []
    papers = []
    papers.extend(_safe_fetch(fetch_arxiv_papers, "arXiv", keywords, max_results_per_source))
    papers.extend(_safe_fetch(fetch_europe_pmc_papers, "Europe PMC", keywords, max_results_per_source))
    if openalex.enabled():
        papers.extend(_safe_fetch(
            lambda words, max_results_per_source: fetch_openalex_preprints(words, max_results_per_source, fields=openalex_fields),
            "OpenAlex", keywords, max_results_per_source,
        ))
    return papers


def _safe_fetch(fetcher, source_name: str, keywords: Iterable[str], max_results_per_source: int) -> List[Paper]:
    try:
        return fetcher(keywords, max_results_per_source=max_results_per_source)
    except Exception as exc:
        print(f"[neuronews] Warning: {source_name} fetch failed, continuing without it: {exc}", file=sys.stderr)
        return []


def fetch_arxiv_papers(keywords: Iterable[str], max_results_per_source: int = 20) -> List[Paper]:
    query_terms = [f'all:"{keyword}"' for keyword in keywords]
    if not query_terms:
        return []
    search_query = " OR ".join(query_terms)
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({
        "search_query": search_query,
        "start": 0,
        "max_results": max_results_per_source,
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    })
    xml_text = _http_get(url)
    root = ET.fromstring(xml_text)
    papers = (_paper_from_arxiv_entry(entry) for entry in root.findall("atom:entry", ARXIV_NS))
    return [paper for paper in papers if paper is not None]


def fetch_arxiv_paper_by_id(arxiv_id: str) -> Optional[Paper]:
    """Look up a single, already-known arXiv paper by id (e.g. from a URL like
    arxiv.org/abs/2607.19316 saved via the Firefox extension) - a direct
    id_list lookup, not a keyword search, so it works for any paper regardless
    of whether it matches the configured keywords."""
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({"id_list": arxiv_id})
    try:
        xml_text = _http_get(url)
        root = ET.fromstring(xml_text)
    except Exception:
        return None
    entry = root.find("atom:entry", ARXIV_NS)
    return _paper_from_arxiv_entry(entry) if entry is not None else None


def _paper_from_arxiv_entry(entry) -> Optional[Paper]:
    title = _clean_text(entry.findtext("atom:title", default="", namespaces=ARXIV_NS))
    if not title:
        return None
    published_text = entry.findtext("atom:published", default="", namespaces=ARXIV_NS)
    published_at = _parse_datetime(published_text)
    summary = _clean_text(entry.findtext("atom:summary", default="", namespaces=ARXIV_NS))
    links = entry.findall("atom:link", ARXIV_NS)
    url = next((link.attrib.get("href") for link in links if link.attrib.get("rel") == "alternate"), None)
    identifier = _clean_text(entry.findtext("atom:id", default="", namespaces=ARXIV_NS))
    authors = [
        _clean_text(author.findtext("atom:name", default="", namespaces=ARXIV_NS))
        for author in entry.findall("atom:author", ARXIV_NS)
    ]
    return Paper(
        title=title,
        abstract=summary,
        url=url or identifier,
        source="arXiv",
        published_at=published_at,
        authors=[author for author in authors if author],
        venue="arXiv",
        identifier=identifier,
    )


EUROPE_PMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
# Europe PMC records whose full text can be fetched: open-access journal
# papers, preprints whose full text Europe PMC holds, and arXiv preprints
# (their text comes from arXiv; _preprint_from_europe_pmc sorts them out).
FULL_TEXT_SCOPE = "((SRC:MED AND OPEN_ACCESS:y) OR (SRC:PPR AND HAS_FT:y) OR (SRC:PPR AND DOI:10.48550*))"


def fetch_europe_pmc_papers(keywords: Iterable[str], max_results_per_source: int = 20, days: int = 45) -> List[Paper]:
    """The most recent open-access PubMed papers - and preprints whose full
    text Europe PMC has - with a keyword in the title or abstract, newest
    first. PubMed-indexed only (SRC:MED) for journal papers: an article
    that's in PubMed Central before PubMed has indexed it comes without its
    abstract here, so it's left until PubMed has it, usually days later."""
    terms = " OR ".join(f'TITLE:"{keyword}" OR ABSTRACT:"{keyword}"' for keyword in keywords)
    if not terms:
        return []
    today = datetime.now(timezone.utc).date()
    query = f"({terms}) AND {FULL_TEXT_SCOPE} AND FIRST_PDATE:[{today - timedelta(days=days)} TO {today}]"
    url = EUROPE_PMC_SEARCH + "?" + urllib.parse.urlencode({
        "query": query,
        "format": "json",
        "resultType": "core",
        "pageSize": min(max_results_per_source, 1000),
        "sort": "FIRST_PDATE_D desc",
    })
    results = json.loads(_http_get(url)).get("resultList", {}).get("result", [])
    papers = (_paper_from_europe_pmc(result) for result in results)
    return [paper for paper in papers if paper is not None]


# Not peer reviews, datasets, software...
OPENALEX_TYPES = "article|preprint|review"
# arXiv, whose papers come from arXiv itself.
OPENALEX_ARXIV = "S4306400194"


def fetch_openalex_preprints(
    keywords: Iterable[str], max_results_per_source: int = 20, days: int = 45, fields: Sequence[str] = ()
) -> List[Paper]:
    """The most recent preprints with a keyword in the title or abstract
    whose full text OpenAlex has - bioRxiv, medRxiv, PsyArXiv, Research
    Square... the day they're posted, where Europe PMC has a few of them
    weeks later. arXiv's come from arXiv itself.

    fields: OpenAlex field ids (the profile's openalex_fields) to keep to -
    without them a keyword search for neuroscience was half chemistry,
    engineering and AI preprints (Oct 2026), whose full text OpenAlex has
    less often, too. None: every field."""
    terms = openalex.keyword_filter(keywords)
    if not terms:
        return []
    today = datetime.now(timezone.utc).date()
    filters = {
        "type": "preprint",
        "has_content.grobid_xml": "true",
        "primary_location.source.id": f"!{OPENALEX_ARXIV}",
        "title_and_abstract.search": terms,
        "from_publication_date": str(today - timedelta(days=days)),
        "to_publication_date": str(today),
    }
    if fields:
        filters["primary_topic.field.id"] = "|".join(fields)
    results = openalex.works(filters, limit=max_results_per_source)
    if results is None:
        raise RuntimeError("OpenAlex didn't answer")
    papers = (openalex.paper_from_work(work) for work in results)
    return [paper for paper in papers if paper is not None and paper.source != "arXiv"]


def fetch_profile_papers(profile: InterestProfile, keywords: Iterable[str], days: int = 45, per_query: int = 25) -> List[Tuple[Paper, str]]:
    """Recent papers found through your interest profile, each with why:
    by a researcher you follow, in a journal you follow (and matching a
    keyword - a whole journal would swamp everything else), or citing one of
    your key papers. One Europe PMC query per entry - and, with an OpenAlex
    key, one OpenAlex query; a failed one is skipped with a warning, like
    the keyword sources. The same paper can come back from both: the
    caller merges duplicates."""
    from .profile_lookup import researcher_query

    keyword_terms = " OR ".join(f'TITLE:"{k}" OR ABSTRACT:"{k}"' for k in keywords)
    # Longer look-backs than the keyword search's: a followed researcher's
    # paper is worth hearing about even a few months on (it only airs once),
    # and Europe PMC adds citations and preprint full text weeks late.
    queries = [(researcher_query(r), f"by {r.name}, whom you follow", 3 * days) for r in profile.researchers]
    queries += [
        ("(" + " OR ".join(f'ISSN:"{issn}"' for issn in j.issns) + f") AND ({keyword_terms})", f"in {j.title}, a journal you follow", days)
        for j in profile.journals if j.issns and keyword_terms
    ]
    queries += [
        (f"CITES:{p.europe_pmc_id.split(':', 1)[1]}_{p.europe_pmc_id.split(':', 1)[0]}", f"citing your key paper '{_short(p.title)}'", 3 * days)
        for p in profile.papers if ":" in p.europe_pmc_id
    ]
    today = datetime.now(timezone.utc).date()
    found = []
    for query, reason, window in queries:
        scope = f"{FULL_TEXT_SCOPE} AND FIRST_PDATE:[{today - timedelta(days=window)} TO {today}]"
        url = EUROPE_PMC_SEARCH + "?" + urllib.parse.urlencode({
            "query": f"{query} AND {scope}", "format": "json", "resultType": "core",
            "pageSize": per_query, "sort": "FIRST_PDATE_D desc",
        })
        try:
            results = json.loads(_http_get(url)).get("resultList", {}).get("result", [])
        except Exception as exc:
            print(f"[neuronews] Warning: Europe PMC fetch for papers {reason} failed, continuing without it: {exc}", file=sys.stderr)
            continue
        found += [(paper, reason) for paper in map(_paper_from_europe_pmc, results) if paper is not None]
    return found + _openalex_profile_papers(profile, keywords, days, per_query)


def _openalex_profile_papers(profile: InterestProfile, keywords: Iterable[str], days: int, per_query: int) -> List[Tuple[Paper, str]]:
    """The same three kinds through OpenAlex, when there's a key: by
    author ID (looked up from the ORCID iD for researchers added without
    one), by ISSN, and citing the key paper (looked up by DOI) - which also
    covers arXiv-only key papers and preprints Europe PMC doesn't have."""
    if not openalex.enabled():
        return []
    queries = []
    for researcher in profile.researchers:
        author = researcher.openalex_id or openalex.short_id((openalex.author_by_orcid(researcher.orcid) or {}).get("id", ""))
        if author:
            queries.append(({"authorships.author.id": author}, f"by {researcher.name}, whom you follow", 3 * days))
    terms = openalex.keyword_filter(keywords)
    queries += [
        ({"primary_location.source.issn": "|".join(j.issns), "title_and_abstract.search": terms}, f"in {j.title}, a journal you follow", days)
        for j in profile.journals if j.issns and terms
    ]
    for paper in profile.papers:
        work = paper.openalex_id or openalex.short_id((openalex.work_by_doi(paper.doi) or {}).get("id", ""))
        if work:
            queries.append(({"cites": work}, f"citing your key paper '{_short(paper.title)}'", 3 * days))
    today = datetime.now(timezone.utc).date()
    found = []
    for filters, reason, window in queries:
        filters.update({"type": OPENALEX_TYPES, "from_publication_date": str(today - timedelta(days=window)), "to_publication_date": str(today)})
        results = openalex.works(filters, limit=per_query)
        if results is None:
            print(f"[neuronews] Warning: OpenAlex fetch for papers {reason} failed, continuing without it.", file=sys.stderr)
            continue
        found += [(paper, reason) for paper in map(openalex.paper_from_work, results) if paper is not None]
    return found


def _short(title: str, limit: int = 60) -> str:
    title = title.rstrip(".")
    return title if len(title) <= limit else title[:limit].rsplit(" ", 1)[0] + "..."


def _paper_from_europe_pmc(result: dict) -> Optional[Paper]:
    title = _clean_markup(result.get("title") or "")
    pmid = result.get("pmid")
    if title and not pmid:
        return _preprint_from_europe_pmc(result, title)
    if not title or not pmid:
        return None
    journal = (result.get("journalInfo") or {}).get("journal") or {}
    # Full names where known ("Kai Zhang", not "Zhang, K"): the first and
    # last author are read out at the start of the paper's segment.
    authors = []
    for author in (result.get("authorList") or {}).get("author", []):
        if author.get("firstName") and author.get("lastName"):
            authors.append(f"{author['firstName']} {author['lastName']}")
        elif author.get("fullName"):
            authors.append(author["fullName"])
    return Paper(
        title=title,
        abstract=_clean_markup(result.get("abstractText") or ""),
        # Same shape as fetch_pubmed_papers' papers, so ratings and the
        # already-aired check line up with everything that aired before.
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        source="PubMed",
        published_at=_parse_datetime(result.get("firstPublicationDate") or ""),
        authors=authors,
        # The full title is also what's read out ("eLife", not "Elife";
        # "Nature communications", not "Nat Commun").
        venue=journal.get("title") or journal.get("isoabbreviation") or "PubMed",
        doi=result.get("doi"),
        identifier=pmid,
    )


def _preprint_from_europe_pmc(result: dict, title: str) -> Optional[Paper]:
    """A preprint as Europe PMC lists it: an arXiv one (by its arXiv DOI) in
    the same shape as fetch_arxiv_papers' papers; a bioRxiv/medRxiv one only
    once Europe PMC has its full text ("inEPMC" - usually a few weeks after
    it's posted). Others give None: their full text can't be fetched."""
    authors = [
        f"{a['firstName']} {a['lastName']}" if a.get("firstName") and a.get("lastName") else a.get("fullName", "")
        for a in (result.get("authorList") or {}).get("author", [])
    ]
    common = dict(
        title=title,
        abstract=_clean_markup(result.get("abstractText") or ""),
        published_at=_parse_datetime(result.get("firstPublicationDate") or ""),
        authors=[a for a in authors if a],
        doi=result.get("doi"),
    )
    match = re.match(r"10\.48550/arxiv\.(.+)$", result.get("doi") or "", re.IGNORECASE)
    if match:
        url = f"http://arxiv.org/abs/{match.group(1)}"
        return Paper(url=url, source="arXiv", venue="arXiv", identifier=url, **common)
    ppr_id = result.get("id") or ""
    if result.get("source") == "PPR" and ppr_id.startswith("PPR") and result.get("inEPMC") == "Y":
        server = (result.get("bookOrReportDetails") or {}).get("publisher") or "a preprint server"
        return Paper(url=f"https://europepmc.org/article/PPR/{ppr_id}", source="Preprint", venue=server, identifier=ppr_id, **common)
    return None


def _clean_markup(value: str) -> str:
    # Markup arrives both raw and entity-escapes ("&lt;i&gt;"), so unescape
    # first. Structured abstracts come as "<h4>Background</h4>...".
    value = html.unescape(value or "")
    value = re.sub(r"<h4>(.*?)</h4>", r" \1: ", value, flags=re.IGNORECASE | re.DOTALL)
    value = re.sub(r"<(?:i|b|em|strong|sup|sub|span)\b[^>]*>|</(?:i|b|em|strong|sup|sub|span)>", "", value, flags=re.IGNORECASE)
    return _clean_text(re.sub(r"<[^>]+>", " ", value))


def fetch_pubmed_papers(keywords: Iterable[str], max_results_per_source: int = 20) -> List[Paper]:
    keyword_query = " OR ".join(f'({keyword})' for keyword in keywords)
    if not keyword_query:
        return []
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urllib.parse.urlencode({
        "db": "pubmed",
        "term": keyword_query,
        "retmax": max_results_per_source,
        "sort": "pub+date",
        "retmode": "xml",
    })
    xml_text = _http_get(url)
    root = ET.fromstring(xml_text)
    ids = [node.text for node in root.findall("./IdList/Id") if node.text]
    if not ids:
        return []
    fetch_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?" + urllib.parse.urlencode({
        "db": "pubmed",
        "id": ",".join(ids),
        "retmode": "xml",
    })
    xml_text = _http_get(fetch_url)
    root = ET.fromstring(xml_text)
    return [_paper_from_pubmed_article(article) for article in root.findall(".//PubmedArticle")]


def fetch_pubmed_paper_by_doi(doi: str) -> Optional[Paper]:
    """Look up a PubMed paper by DOI - used when a publisher page's own
    meta tags only expose a short/truncated abstract (Frontiers, e.g.,
    truncates its citation_abstract tag), since most indexed biomedical
    articles are also on PubMed with the full structured abstract."""
    search_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urllib.parse.urlencode({
        "db": "pubmed",
        "term": f"{doi}[doi]",
        "retmode": "json",
    })
    try:
        response_text = _http_get(search_url)
        import json as _json

        ids = _json.loads(response_text).get("esearchresult", {}).get("idlist", [])
    except Exception:
        return None
    if not ids:
        return None
    return fetch_pubmed_paper_by_id(ids[0])


def fetch_pubmed_paper_by_id(pmid: str) -> Optional[Paper]:
    """Look up a single, already-known PubMed paper by PMID (e.g. from a URL
    like pubmed.ncbi.nlm.nih.gov/42484995/ saved via the Firefox extension) -
    a direct efetch, not a keyword search, so it works regardless of whether
    the paper matches the configured keywords."""
    fetch_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?" + urllib.parse.urlencode({
        "db": "pubmed",
        "id": pmid,
        "retmode": "xml",
    })
    try:
        xml_text = _http_get(fetch_url)
        root = ET.fromstring(xml_text)
    except Exception:
        return None
    article = root.find(".//PubmedArticle")
    return _paper_from_pubmed_article(article) if article is not None else None


def _paper_from_pubmed_article(article: ET.Element) -> Paper:
    article_title = _clean_text(article.findtext(".//ArticleTitle", default=""))
    abstract_parts = [
        _clean_text(node.text or "") for node in article.findall(".//Abstract/AbstractText")
    ]
    abstract = " ".join(part for part in abstract_parts if part)
    pub_date_text = _extract_pubmed_date(article)
    published_at = _parse_datetime(pub_date_text)
    pmid = _clean_text(article.findtext(".//PMID", default=""))
    doi = _find_doi(article)
    venue = _clean_text(
        article.findtext(".//Journal/ISOAbbreviation", default="")
        or article.findtext(".//Journal/Title", default="")
        or "PubMed"
    )
    authors = [
        ", ".join(filter(None, [
            _clean_text(author.findtext("LastName", default="")),
            _clean_text(author.findtext("Initials", default="")),
        ]))
        for author in article.findall(".//Author")
        if author.findtext("LastName")
    ]
    return Paper(
        title=article_title,
        abstract=abstract,
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "https://pubmed.ncbi.nlm.nih.gov/",
        source="PubMed",
        published_at=published_at,
        authors=[author for author in authors if author],
        venue=venue,
        doi=doi,
        identifier=pmid,
    )


def _extract_pubmed_date(article: ET.Element) -> str:
    pub_date = article.findtext(".//ArticleDate/Year", default="")
    if pub_date:
        month = article.findtext(".//ArticleDate/Month", default="01")
        day = article.findtext(".//ArticleDate/Day", default="01")
        return f"{pub_date}-{month}-{day}T00:00:00Z"
    year = article.findtext(".//PubDate/Year", default="")
    if year:
        month = article.findtext(".//PubDate/Month", default="01")
        day = article.findtext(".//PubDate/Day", default="01")
        month = _month_to_number(month)
        return f"{year}-{month}-{day}T00:00:00Z"
    return datetime.now(timezone.utc).isoformat()


def _find_doi(article: ET.Element) -> str | None:
    for id_node in article.findall(".//ArticleId"):
        if id_node.attrib.get("IdType") == "doi" and id_node.text:
            return id_node.text.strip()
    return None


def _http_get(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "neuronews/0.1"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8", errors="replace")


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(value or "")).strip()


def _parse_datetime(value: str) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    normalized = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return datetime.now(timezone.utc) - timedelta(days=30)


def _month_to_number(month: str) -> str:
    month = month.strip()
    if month.isdigit():
        return month.zfill(2)
    lookup = {
        "jan": "01", "feb": "02", "mar": "03", "apr": "04", "may": "05", "jun": "06",
        "jul": "07", "aug": "08", "sep": "09", "oct": "10", "nov": "11", "dec": "12",
    }
    return lookup.get(month.lower()[:3], "01")
