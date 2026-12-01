"""Automatic full text for openly available papers.

Sources, in the order they're tried:
- arXiv: the HTML rendering of the paper's LaTeX (arxiv.org/html/<id>). It
  exists for about 96% of papers - the rest were submitted as PDF only.
- PubMed Central's open-access subset (and preprints whose text Europe PMC
  holds), via Europe PMC's JATS XML. Roughly half of the PubMed papers
  NeuroNews picks are in it (checked Oct 2026). Europe PMC is also how a
  DOI or PMID gets matched to its PMC copy.
- With an OpenAlex key (openalex.py): OpenAlex's parse of the PDF, for new
  preprints (about 85% of bioRxiv's within days, checked Oct 2026) and
  open-access papers outside PMC. Last, since a PDF parse is rougher than
  publisher XML.

Anything else (paywalled journals) only has full text if it was captured
with the Firefox extension. Papers with no full text are never narrated -
see pipeline.py.

Stored text is plain text with "## Section" and "### Subsection" heading
lines, condensed to at most MAX_STORED_CHARS so reading_list.json and
out/<date>/digest.json stay a manageable size. excerpt() condenses it
further to whatever a prompt can afford.
"""
from __future__ import annotations

import html
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Dict, Iterable, List, Optional, Sequence, Set

from . import openalex
from .models import Paper

USER_AGENT = "neuronews/0.1 (personal research-paper podcast)"
EUROPE_PMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
MAX_STORED_CHARS = 40_000
# Less body text than this after cleaning is an erratum, an editorial or a
# failed parse, not a paper worth narrating in depth.
MIN_FULL_TEXT_CHARS = 3_000
MAX_DOWNLOAD_BYTES = 15_000_000
LOOKUP_BATCH_SIZE = 40
# arxiv.org asks automated clients to keep it slow.
ARXIV_DELAY_SECONDS = 1.0

_ARXIV_URL_RE = re.compile(r"arxiv\.org/(?:abs|pdf|html)/([a-z\-]+(?:\.[A-Z]{2})?/\d{7}|\d{4}\.\d{4,5})(v\d+)?", re.IGNORECASE)
_ARXIV_DOI_RE = re.compile(r"^10\.48550/arxiv\.(.+)$", re.IGNORECASE)
_PMCID_RE = re.compile(r"\b(PMC\d{5,})\b", re.IGNORECASE)
_PPR_RE = re.compile(r"\b(PPR\d+)\b", re.IGNORECASE)
_OPENALEX_WORK_RE = re.compile(r"openalex\.org/(W\d+)", re.IGNORECASE)
_PUBMED_URL_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", re.IGNORECASE)
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s?#\"'<>]+", re.IGNORECASE)
# Publishers whose article URLs encode the DOI without spelling it out.
_PUBLISHER_DOI_PATTERNS = [
    (re.compile(r"nature\.com/articles/([a-z0-9][a-z0-9.\-]+)", re.IGNORECASE), "10.1038/{}"),
    (re.compile(r"elifesciences\.org/(?:articles|reviewed-preprints)/(\d+)", re.IGNORECASE), "10.7554/elife.{}"),
]

# Back matter, whether a JATS sec-type or a heading - never narrated.
_SKIP_SEC_TYPES = {
    "ack", "fn-group", "ref-list", "supplementary-material", "coi-statement", "data-availability",
    "funding-information", "author-contributions", "ethics-statement", "abbreviations",
}
_SKIP_TITLE_RE = re.compile(
    r"^(acknowledg|funding|financial (support|disclosure)|author(s'?)? contributions?|contributions|"
    r"credit authorship|conflicts? of interest|competing (financial )?interests?|declarations?|ethic|"
    r"(data|code|software|resource)( and (code|data|materials))? availability|availability of|"
    r"supplementa|supporting information|references|bibliography|literature cited|abbreviations|"
    r"footnotes|publisher|generative ai|consent|informed consent|institutional review|disclosure|"
    r"additional information|electronic supplementary|appendi|key resources table|lead contact|"
    r"materials availability|impact statement|broader impact|reproducibility statement|"
    r"llm usage|use of (large language models|llms)|peer review|contributor information|author information|"
    r"reporting summary|source data|extended data|associated data|inclusion and ethics)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Section:
    title: str
    text: str


@dataclass(frozen=True)
class PaperRefs:
    arxiv_id: Optional[str] = None  # including the version (v2) when known
    pmcid: Optional[str] = None
    pmid: Optional[str] = None
    doi: Optional[str] = None
    # A preprint whose full text Europe PMC holds (bioRxiv, medRxiv...).
    ppr_id: Optional[str] = None
    # An OpenAlex work ("W123") - papers found through OpenAlex.
    openalex_id: Optional[str] = None


def paper_refs(paper: Paper) -> PaperRefs:
    """Every identifier a full-text route can use, from whatever the paper
    carries - fetched papers have a structured identifier, reading-list adds
    often just a URL and a scraped DOI."""
    candidates = [value for value in (paper.identifier, paper.url, paper.doi) if value]
    arxiv_id = None
    for value in candidates:
        match = _ARXIV_URL_RE.search(value)
        if match:
            arxiv_id = match.group(1) + (match.group(2) or "")
            break
    doi = _clean_doi(paper.doi) or next((_clean_doi(m.group(0)) for v in candidates if (m := _DOI_RE.search(v))), None)
    if doi is None and paper.url:
        doi = next((template.format(m.group(1)).lower() for pattern, template in _PUBLISHER_DOI_PATTERNS if (m := pattern.search(paper.url))), None)
    if arxiv_id is None and doi:
        doi_match = _ARXIV_DOI_RE.match(doi)
        if doi_match:
            arxiv_id = doi_match.group(1)
    pmcid = next((m.group(1).upper() for v in candidates if (m := _PMCID_RE.search(v))), None)
    pmid = None
    if paper.identifier and paper.identifier.strip().isdigit():
        pmid = paper.identifier.strip()
    else:
        pmid = next((m.group(1) for v in candidates if (m := _PUBMED_URL_RE.search(v))), None)
    ppr_id = next((m.group(1).upper() for v in candidates if (m := _PPR_RE.search(v))), None)
    openalex_id = next((m.group(1) for v in candidates if (m := _OPENALEX_WORK_RE.search(v))), None)
    return PaperRefs(arxiv_id=arxiv_id, pmcid=pmcid, pmid=pmid, doi=doi, ppr_id=ppr_id, openalex_id=openalex_id)


def _clean_doi(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    match = _DOI_RE.search(value)
    if not match:
        return None
    doi = match.group(0).rstrip(".,;)")
    # Publisher URLs glue suffixes onto the DOI (bioRxiv: ...680057v1.full.pdf).
    doi = re.sub(r"(\.full|\.abstract|\.pdf|\.full-text|/full|/abstract|/pdf)+$", "", doi, flags=re.IGNORECASE)
    if doi.lower().startswith("10.1101/"):
        doi = re.sub(r"v\d+$", "", doi)
    return doi.lower()


@dataclass(frozen=True)
class People:
    authors: List[str]
    corresponding: List[str]


def people_from_jats(xml_text: str) -> People:
    """Authors in order, and which are corresponding - marked by
    corresp="yes", by a link to the correspondence note, or (Frontiers) only
    by that note naming them."""
    try:
        root = ET.fromstring(_UNKNOWN_ENTITY_RE.sub(" ", xml_text).encode("utf-8"))
    except ET.ParseError:
        return People([], [])
    meta = next((el for el in root.iter() if _local(el.tag) == "article-meta"), None)
    if meta is None:
        return People([], [])
    authors, corresponding = [], []
    for contrib in meta.iter():
        if _local(contrib.tag) != "contrib" or contrib.get("contrib-type") not in (None, "author"):
            continue
        name = next((child for child in contrib if _local(child.tag) == "name"), None)
        if name is None:
            continue
        given = _squash(_jats_inline(next((c for c in name if _local(c.tag) == "given-names"), None)))
        surname = _squash(_jats_inline(next((c for c in name if _local(c.tag) == "surname"), None)))
        full = f"{given} {surname}".strip()
        if not surname or full in authors:
            continue
        authors.append(full)
        if contrib.get("corresp") == "yes" or any(
            _local(child.tag) == "xref" and child.get("ref-type") == "corresp" for child in contrib
        ):
            corresponding.append(full)
    if not corresponding:
        notes = " ".join(
            "".join(el.itertext()) for el in meta.iter()
            if _local(el.tag) == "corresp" or (_local(el.tag) in {"fn", "p"} and "orrespond" in "".join(el.itertext()))
        )
        corresponding = [author for author in authors if author.split()[-1] in notes]
    return People(authors, corresponding)


class FullTextFinder:
    """Answers "can this paper's full text be had?" for a batch of
    candidates with a handful of Europe PMC requests instead of one per
    paper, then fetches the chosen ones. One instance per run."""

    def __init__(self) -> None:
        self._pmcid_by_pmid: Dict[str, str] = {}
        self._pmcid_by_doi: Dict[str, str] = {}
        self._looked_up: Set[str] = set()
        self._last_arxiv_fetch = 0.0
        self._xml: Dict[str, Optional[str]] = {}
        self._openalex_by_doi: Dict[str, str] = {}
        self._openalex_looked_up: Set[str] = set()

    def prefetch(self, papers: Iterable[Paper]) -> None:
        self._lookup_refs([paper_refs(paper) for paper in papers if not paper.full_text])

    def _lookup_refs(self, refs: Sequence[PaperRefs]) -> None:
        pmids = sorted({r.pmid for r in refs if r.pmid and not r.arxiv_id and not r.pmcid} - self._looked_up)
        dois = sorted({r.doi for r in refs if r.doi and not r.pmid and not r.arxiv_id and not r.pmcid} - self._looked_up)
        for start in range(0, len(pmids), LOOKUP_BATCH_SIZE):
            batch = pmids[start : start + LOOKUP_BATCH_SIZE]
            self._lookup(f"EXT_ID:({' OR '.join(batch)}) AND SRC:MED", batch)
        for start in range(0, len(dois), LOOKUP_BATCH_SIZE // 2):
            batch = dois[start : start + LOOKUP_BATCH_SIZE // 2]
            self._lookup(" OR ".join(f'DOI:"{doi}"' for doi in batch), batch)
        # What PubMed Central doesn't have, OpenAlex might.
        if openalex.enabled():
            missing = sorted({
                r.doi for r in refs
                if r.doi and not (r.arxiv_id or r.ppr_id or r.openalex_id or self._known_pmcid(r))
            } - self._openalex_looked_up)
            found = openalex.works_with_full_text(missing) if missing else {}
            if found is not None:
                self._openalex_looked_up.update(missing)
                self._openalex_by_doi.update(found)

    def available(self, paper: Paper) -> bool:
        """Optimistic for arXiv (the rare PDF-only paper fails at fetch
        time and is skipped there) and for Europe PMC preprints (only ones
        it has the text of are fetched) and OpenAlex (whose search
        index lists the odd preprint's text before it's there); exact for
        PubMed Central."""
        if paper.full_text:
            return True
        refs = paper_refs(paper)
        return bool(refs.arxiv_id or refs.ppr_id or self._pmcid(refs) or self._openalex_work(refs))

    def fetch(self, paper: Paper) -> str:
        """The paper's full text in the stored format, or "" if none can be
        retrieved. Text that's already there (e.g. captured with the
        extension) is returned as-is."""
        if paper.full_text:
            return paper.full_text
        refs = paper_refs(paper)
        if not (refs.arxiv_id or refs.pmcid or refs.pmid or refs.doi) and (paper.url or "").startswith("http"):
            # Saved from a publisher page without a DOI on record: the page's
            # own citation_doi tag usually has it. Only here, not in
            # available(): one page fetch per paper is fine for a few picks,
            # not for a whole candidate pool.
            from .titlefetch import enrich_paper_metadata

            scraped = _clean_doi(enrich_paper_metadata(paper.url).doi)
            if scraped:
                refs = PaperRefs(doi=scraped)
        sections: List[Section] = []
        if refs.arxiv_id:
            sections = self._arxiv_sections(refs.arxiv_id)
        if not sections and refs.ppr_id:
            xml_text = self._jats(refs.ppr_id)
            sections = sections_from_jats(xml_text) if xml_text else []
        if not sections:
            pmcid = self._pmcid(refs)
            if pmcid:
                xml_text = self._jats(pmcid)
                sections = sections_from_jats(xml_text) if xml_text else []
        if not sections:
            work = self._openalex_work(refs)
            xml_text = openalex.full_text_xml(work) if work else None
            sections = sections_from_tei(xml_text) if xml_text else []
        text = condense(sections, MAX_STORED_CHARS)
        return text if len(text) >= MIN_FULL_TEXT_CHARS else ""

    def people(self, paper: Paper) -> People:
        """Who wrote it, and who's corresponding, as far as can be found:
        the open-access XML says both; otherwise Europe PMC (which indexes
        paywalled papers too) at least has the author list."""
        refs = paper_refs(paper)
        if not refs.arxiv_id:
            pmcid = refs.ppr_id or self._pmcid(refs)
            xml_text = self._jats(pmcid) if pmcid else None
            if xml_text:
                found = people_from_jats(xml_text)
                if found.authors:
                    return found
        if paper.authors:
            return People(list(paper.authors), list(paper.corresponding_authors))
        return People(self._europe_pmc_authors(refs.doi, paper.title), [])

    def _jats(self, pmcid: str) -> Optional[str]:
        if pmcid not in self._xml:
            self._xml[pmcid] = _http_get(f"{EUROPE_PMC}/{pmcid}/fullTextXML")
        return self._xml[pmcid]

    def _europe_pmc_authors(self, doi: Optional[str], title: str) -> List[str]:
        clean_title = re.split(r" \| | - ", title)[0].strip(" .")
        query = f'DOI:"{doi}"' if doi else f'TITLE:"{clean_title}"'
        body = _http_get(f"{EUROPE_PMC}/search?" + urllib.parse.urlencode({"query": query, "format": "json", "resultType": "core", "pageSize": 3}))
        try:
            results = json.loads(body or "{}").get("resultList", {}).get("result", [])
        except json.JSONDecodeError:
            return []
        squashed = lambda text: re.sub(r"[^a-z0-9]", "", (text or "").lower())
        for result in results:
            if not doi and squashed(result.get("title")) != squashed(clean_title):
                continue
            names = []
            for author in (result.get("authorList") or {}).get("author", []):
                if author.get("firstName") and author.get("lastName"):
                    names.append(f"{author['firstName']} {author['lastName']}")
                elif author.get("fullName"):
                    names.append(author["fullName"])
            return names
        return []

    def _pmcid(self, refs: PaperRefs) -> Optional[str]:
        if refs.pmcid:
            return refs.pmcid
        key = refs.pmid or refs.doi
        if key and key not in self._looked_up:
            self._lookup_refs([refs])
        return self._known_pmcid(refs)

    def _known_pmcid(self, refs: PaperRefs) -> Optional[str]:
        if refs.pmcid:
            return refs.pmcid
        if refs.pmid and refs.pmid in self._pmcid_by_pmid:
            return self._pmcid_by_pmid[refs.pmid]
        if refs.doi:
            return self._pmcid_by_doi.get(refs.doi)
        return None

    def _openalex_work(self, refs: PaperRefs) -> Optional[str]:
        if refs.openalex_id:
            return refs.openalex_id
        if not refs.doi or not openalex.enabled():
            return None
        if refs.doi not in self._openalex_looked_up:
            self._lookup_refs([refs])
        return self._openalex_by_doi.get(refs.doi)

    def _lookup(self, query: str, keys: Sequence[str]) -> None:
        url = f"{EUROPE_PMC}/search?" + urllib.parse.urlencode({
            "query": query, "format": "json", "resultType": "lite", "pageSize": 1000,
        })
        body = _http_get(url)
        if body is None:
            # Not marked as looked up: a later call may get through.
            print(f"[neuronews] Europe PMC lookup failed for {len(keys)} paper(s) - treating them as having no full text for now.", file=sys.stderr)
            return
        self._looked_up.update(keys)
        try:
            results = json.loads(body).get("resultList", {}).get("result", [])
        except (json.JSONDecodeError, AttributeError):
            return
        for result in results:
            # isOpenAccess, not just inPMC: Europe PMC only serves full-text
            # XML for the open-access subset (others return a 500).
            pmcid = result.get("pmcid")
            if not pmcid or result.get("isOpenAccess") != "Y":
                continue
            if result.get("pmid"):
                self._pmcid_by_pmid[str(result["pmid"])] = pmcid
            if result.get("doi"):
                self._pmcid_by_doi[str(result["doi"]).lower()] = pmcid

    def _arxiv_sections(self, arxiv_id: str) -> List[Section]:
        wait = ARXIV_DELAY_SECONDS - (time.monotonic() - self._last_arxiv_fetch)
        if wait > 0:
            time.sleep(wait)
        page = _http_get(f"https://arxiv.org/html/{arxiv_id}")
        self._last_arxiv_fetch = time.monotonic()
        return sections_from_arxiv_html(page) if page else []


def _http_get(url: str, timeout: float = 45.0) -> Optional[str]:
    """None for a missing page or a network failure; one retry for the
    transient kind (Europe PMC answers the odd request with a 5xx)."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read(MAX_DOWNLOAD_BYTES).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code < 500 or attempt == 2:
                if exc.code != 404:
                    print(f"[neuronews] Full-text request failed ({exc.code}): {url}", file=sys.stderr)
                return None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt == 2:
                print(f"[neuronews] Full-text request failed ({exc}): {url}", file=sys.stderr)
                return None
        time.sleep(2.0)
    return None


# ---------------------------------------------------------------------------
# arXiv HTML (LaTeXML output)
# ---------------------------------------------------------------------------

_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_ARXIV_SKIP_TAGS = {"script", "style", "header", "nav", "footer", "button", "svg", "table", "noscript", "dialog", "form", "img"}
_ARXIV_SKIP_CLASSES = {
    "ltx_bibliography", "ltx_appendix", "ltx_authors", "ltx_abstract", "ltx_note", "ltx_TOC", "ltx_toclist",
    "ltx_tabular", "ltx_equation", "ltx_equationgroup", "ltx_eqn_table", "ltx_acknowledgements",
    "ltx_dates", "ltx_page_footer", "ltx_page_header", "ltx_pagination", "ltx_classification",
    "ltx_keywords", "ltx_title_document", "ltx_role_footnote", "ltx_listing", "ltx_algorithm",
    # Bracketed and parenthetical citations; textual ones (\citet: "Smith et
    # al. (2020) showed") are part of the sentence and stay.
    "ltx_citemacro_cite", "ltx_citemacro_citep", "ltx_citemacro_parencite", "ltx_citemacro_autocite",
}
_ARXIV_BLOCK_TAGS = {"p", "div", "li", "figcaption", "blockquote", "dd", "dt"}


class _ArxivHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sections: List[Section] = []
        self._title = ""
        self._paragraphs: List[str] = []
        self._buffer: List[str] = []
        self._stack: List[str] = []
        self._skip_depth: Optional[int] = None
        self._heading: Optional[str] = None  # "##" or "###" while inside one
        self._heading_text: List[str] = []
        self._in_article = False

    def handle_starttag(self, tag, attrs):
        if tag in _VOID_TAGS:
            if tag == "br" and self._skip_depth is None:
                self._buffer.append(" ")
            return
        self._stack.append(tag)
        if self._skip_depth is not None:
            return
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if tag == "article":
            self._in_article = True
        if tag == "math":
            # Inline maths is often where the numbers are ("82.37\%"); keep
            # its LaTeX source. Display equations are skipped.
            if attributes.get("display") != "block" and self._in_article:
                (self._heading_text if self._heading else self._buffer).append(_clean_latex(attributes.get("alttext") or ""))
            self._skip_depth = len(self._stack)
            return
        if tag in _ARXIV_SKIP_TAGS or classes & _ARXIV_SKIP_CLASSES:
            self._skip_depth = len(self._stack)
            return
        if not self._in_article:
            return
        if tag in {"h2", "h3", "h4", "h5", "h6"}:
            self._flush_paragraph()
            if "ltx_title_section" in classes:
                self._heading = "##"
            elif classes & {"ltx_title_subsection", "ltx_title_subsubsection"}:
                self._heading = "###"
            else:
                # Run-in paragraph titles ("Participants.") stay inline.
                return
            self._heading_text = []
            return
        if tag in _ARXIV_BLOCK_TAGS:
            self._flush_paragraph()

    def handle_endtag(self, tag):
        if tag in _VOID_TAGS or tag not in self._stack:
            return
        skipping = self._skip_depth is not None
        while self._stack:
            open_tag = self._stack.pop()
            if self._skip_depth is not None and len(self._stack) < self._skip_depth:
                self._skip_depth = None
            if open_tag == tag:
                break
        # Closing a skipped element (a footnote mid-sentence) mustn't split
        # the paragraph around it.
        if skipping or not self._in_article:
            return
        if tag in {"h2", "h3", "h4"} and self._heading:
            title = _strip_numbering(_squash("".join(self._heading_text)))
            if self._heading == "##":
                self._close_section()
                self._title = title
            elif title:
                self._paragraphs.append(f"### {title}")
            self._heading = None
            return
        if tag in _ARXIV_BLOCK_TAGS:
            self._flush_paragraph()
        if tag == "article":
            self._in_article = False

    def handle_data(self, data):
        if self._skip_depth is not None or not self._in_article:
            return
        (self._heading_text if self._heading else self._buffer).append(data)

    def close(self):
        super().close()
        self._close_section()

    def _flush_paragraph(self):
        text = _tidy_citations(_squash("".join(self._buffer)))
        self._buffer = []
        if text:
            self._paragraphs.append(text)

    def _close_section(self):
        self._flush_paragraph()
        if self._paragraphs:
            self.sections.append(Section(self._title, "\n\n".join(self._paragraphs)))
        self._paragraphs = []


def sections_from_arxiv_html(page: str) -> List[Section]:
    parser = _ArxivHtmlParser()
    try:
        parser.feed(page)
        parser.close()
    except Exception as exc:  # malformed markup shouldn't take the run down
        print(f"[neuronews] Couldn't parse an arXiv HTML page: {exc!r}", file=sys.stderr)
        return []
    sections = [section for section in parser.sections if not _is_back_matter(section.title)]
    if any(section.title for section in sections):
        # Untitled fragments next to real sections are the title repeated,
        # a row of project links and the like.
        sections = [section for section in sections if section.title or len(section.text) >= 400]
    return sections


_LATEX_SYMBOLS = {
    "times": "×", "pm": "±", "leq": "≤", "geq": "≥", "le": "≤", "ge": "≥", "neq": "≠", "approx": "≈",
    "sim": "~", "cdot": "·", "in": "∈", "to": "→", "rightarrow": "→", "infty": "∞", "alpha": "α",
    "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "theta": "θ", "kappa": "κ", "mu": "μ",
    "sigma": "σ", "rho": "ρ", "chi": "χ", "eta": "η", "lambda": "λ", "tau": "τ", "phi": "φ", "psi": "ψ",
    "omega": "ω", "Delta": "Δ", "Sigma": "Σ", "Omega": "Ω", "sum": "Σ", "partial": "∂", "nabla": "∇",
    "ell": "ℓ", "circ": "°", "prime": "′", "ldots": "…", "cdots": "…", "dots": "…", "mid": "|",
    "left": "", "right": "", "big": "", "Big": "", "quad": " ", "qquad": " ",
}


def _clean_latex(latex: str) -> str:
    def operand(value: str) -> str:
        return value if re.fullmatch(r"[\w.]+", value) else f"({value})"

    text = re.sub(r"\\frac\{([^{}]*)\}\{([^{}]*)\}", lambda m: f"{operand(m.group(1))}/{operand(m.group(2))}", latex)
    # Symbols first, while "\in\mathbb{R}" still has its command boundaries.
    text = re.sub(r"\\([A-Za-z]+)", lambda m: _LATEX_SYMBOLS.get(m.group(1), m.group(0)), text)
    text = re.sub(r"\\(?:mathrm|text|textbf|mathbf|mathit|textit|operatorname|mathcal|mathbb|bm|boldsymbol)\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"\\([%,;!_&# ])", lambda m: {",": " ", ";": " ", "!": "", " ": " "}.get(m.group(1), m.group(1)), text)
    text = re.sub(r"\\([A-Za-z]+)", r"\1", text)
    text = text.replace("{", "").replace("}", "")
    text = _squash(text)
    # A long formula reads as noise in a narration source.
    return text if len(text) <= 80 else "[formula]"


# ---------------------------------------------------------------------------
# PubMed Central JATS XML (Europe PMC)
# ---------------------------------------------------------------------------

_JATS_SKIP = {
    "table", "graphic", "media", "supplementary-material", "fn", "fn-group", "ref-list", "disp-formula",
    "object-id", "inline-graphic", "alternatives", "ack", "app-group", "glossary", "notes",
}
_UNKNOWN_ENTITY_RE = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)([A-Za-z][A-Za-z0-9]*);")


def sections_from_jats(xml_text: str) -> List[Section]:
    try:
        # Entities defined in the JATS DTD (&nbsp; ...) aren't known to a
        # parser that doesn't load DTDs - resolve them up front.
        xml_text = _UNKNOWN_ENTITY_RE.sub(lambda m: html.unescape(m.group(0)) if html.unescape(m.group(0)) != m.group(0) else " ", xml_text)
        root = ET.fromstring(xml_text.encode("utf-8"))
    except ET.ParseError as exc:
        print(f"[neuronews] Couldn't parse Europe PMC full-text XML: {exc}", file=sys.stderr)
        return []
    body = next((el for el in root.iter() if _local(el.tag) == "body"), None)
    if body is None:
        return []
    sections: List[Section] = []
    loose: List[str] = []
    for child in body:
        if _local(child.tag) == "sec":
            title = _jats_title(child)
            if _skip_jats_sec(child, title):
                continue
            paragraphs: List[str] = []
            _jats_blocks(child, paragraphs)
            if paragraphs:
                sections.append(Section(title, "\n\n".join(paragraphs)))
        else:
            _jats_block(child, loose)
    if loose:
        sections.insert(0, Section("", "\n\n".join(loose)))
    return sections


def _jats_blocks(element, paragraphs: List[str]) -> None:
    for child in element:
        name = _local(child.tag)
        if name in {"title", "label"}:
            continue
        if name == "sec":
            title = _jats_title(child)
            if _skip_jats_sec(child, title):
                continue
            if title:
                paragraphs.append(f"### {title}")
            _jats_blocks(child, paragraphs)
            continue
        _jats_block(child, paragraphs)


def _jats_block(element, paragraphs: List[str]) -> None:
    name = _local(element.tag)
    if name in _JATS_SKIP:
        return
    if name in {"fig", "table-wrap"}:
        label = _squash(_jats_inline(element.find("label"))) if element.find("label") is not None else ""
        caption = element.find("caption")
        text = _squash(_jats_inline(caption)) if caption is not None else ""
        if text:
            paragraphs.append(f"{label}: {text}" if label else text)
        return
    if name == "list":
        for item in element:
            if _local(item.tag) == "list-item":
                text = _squash(_jats_inline(item))
                if text:
                    paragraphs.append(f"- {text}")
        return
    if name in {"disp-quote", "boxed-text", "statement"}:
        _jats_blocks(element, paragraphs)
        return
    floats: List = []
    text = _tidy_citations(_squash(_jats_inline(element, floats)))
    if text:
        paragraphs.append(text)
    # Figures and tables anchored inside a paragraph follow it as their own.
    for float_element in floats:
        _jats_block(float_element, paragraphs)


# ---------------------------------------------------------------------------
# GROBID TEI XML (OpenAlex's parse of a PDF)
# ---------------------------------------------------------------------------

# Headings that start a section of their own; GROBID gives every heading a
# flat <div>, so other unnumbered ones are subsections of the one before.
_TEI_TOP_LEVEL_RE = re.compile(
    r"^(introduction|background|(materials,? and |materials & )?methods?( and materials)?|methodology|"
    r"(experimental )?procedures|results?( and discussion)?|(general )?discussion|conclusions?|summary)\b",
    re.IGNORECASE,
)


def sections_from_tei(xml_text: str) -> List[Section]:
    """A heading numbered "2.1" - or, unnumbered, one that isn't a usual
    top-level heading - becomes a "### " subsection of the section before
    it. After an introduction, though, it starts a section of its own: in
    papers with results first, those are the results' headings. Figure
    captions (GROBID moves them to the end) follow as "Figures"."""
    try:
        root = ET.fromstring(xml_text.encode("utf-8"))
    except ET.ParseError as exc:
        print(f"[neuronews] Couldn't parse OpenAlex full-text XML: {exc}", file=sys.stderr)
        return []
    body = next((el for el in root.iter() if _local(el.tag) == "body"), None)
    if body is None:
        return []
    sections: List[Section] = []
    title, paragraphs, captions = "", [], []

    def close() -> None:
        if paragraphs:
            sections.append(Section(title, "\n\n".join(paragraphs)))

    for div in body:
        name = _local(div.tag)
        if name == "figure":
            caption = next((child for child in div if _local(child.tag) == "figDesc"), None)
            text = _squash(_tei_inline(caption)) if caption is not None else ""
            if text:
                captions.append(text)
            continue
        if name != "div":
            continue
        head = next((child for child in div if _local(child.tag) == "head"), None)
        heading = _strip_numbering(_squash(_tei_inline(head))) if head is not None else ""
        if _is_back_matter(heading):
            continue
        number = (head.get("n") or "").strip(".") if head is not None else ""
        subsection = bool(sections or paragraphs) and (
            "." in number if number else bool(heading) and not _TEI_TOP_LEVEL_RE.match(heading) and _category(title) != "intro"
        )
        if heading and not subsection:
            close()
            title, paragraphs = heading, []
        elif heading:
            paragraphs.append(f"### {heading}")
        for child in div:
            if _local(child.tag) == "head":
                continue
            text = _tidy_citations(_squash(_tei_inline(child)))
            if _local(child.tag) == "formula":
                text = text if len(text) <= 40 else "[formula]"
            if text:
                paragraphs.append(text)
        if paragraphs and paragraphs[-1].startswith("### "):
            paragraphs.pop()
    close()
    if captions:
        sections.append(Section("Figures", "\n\n".join(captions)))
    return [Section(section.title, _without_line_numbers(section.text)) for section in sections]


_BARE_NUMBER_RE = re.compile(r"(?<![\w.,;=<>±+\-−/(\[])(\d{1,4})(?![\w.,;%:=/)\]])")
_NUMBERED_THINGS = {"figure", "fig", "table", "section", "experiment", "study", "eq", "equation", "step", "session",
                    "run", "day", "week", "block", "trial", "model", "phase", "stage", "level", "wave", "cohort", "and", "to"}


def _without_line_numbers(text: str) -> str:
    """bioRxiv-style line numbers GROBID left in ("mean or 311 variance"):
    three or more bare numbers counting up one by one through the text -
    unless they number something ("Figure 2 ... Figure 3 ... Figure 4")."""
    runs: Dict[int, list] = {}
    for match in _BARE_NUMBER_RE.finditer(text):
        before = text[max(0, match.start() - 15) : match.start()].split()
        value = int(match.group(1))
        # Not years, small numbers (in maths, mostly) or numbered things.
        if value < 10 or 1900 <= value <= 2100 or (before and (
            before[-1].lower().strip("()") in _NUMBERED_THINGS or len(before[-1]) == 1 or not before[-1].isascii()
        )):
            continue
        run = runs.pop(value - 1, []) + [match]
        if len(run) >= len(runs.get(value, [])):
            runs[value] = run
    spans = sorted(m.span() for run in runs.values() if len(run) >= 3 for m in run)
    for start, end in reversed(spans):
        # With the space on one side of it.
        if text[end : end + 1] == " ":
            end += 1
        elif text[start - 1 : start] == " ":
            start -= 1
        text = text[:start] + text[end:]
    return text


def _tei_inline(element) -> str:
    parts = [element.text or ""]
    for child in element:
        name = _local(child.tag)
        if name == "ref" and child.get("type") == "bibr":
            text = "".join(child.itertext())
            if not _NUMERIC_CITATION_RE.match(text.strip()):
                parts.append(text)
        elif name in {"figure", "note"}:
            pass
        else:
            parts.append(_tei_inline(child))
            if name == "s":
                parts.append(" ")
        parts.append(child.tail or "")
    return "".join(parts)


_NUMERIC_CITATION_RE = re.compile(r"^[\[\(]?\s*\d{1,3}(?:\s*[,–\-]\s*\d{1,3})*\s*[\]\)]?$")


def _jats_inline(element, floats: Optional[List] = None) -> str:
    if element is None:
        return ""
    parts = [element.text or ""]
    for child in element:
        name = _local(child.tag)
        if name in _JATS_SKIP:
            pass
        elif name in {"fig", "table-wrap"} and floats is not None:
            floats.append(child)
        elif name == "xref" and child.get("ref-type") == "bibr":
            # "[12]" goes; "(Smith et al., 2003)" keeps its year - in that
            # style only the year is the link.
            text = "".join(child.itertext())
            if not _NUMERIC_CITATION_RE.match(text.strip()):
                parts.append(text)
        elif name == "inline-formula":
            parts.append(_jats_formula(child))
        elif name == "math":
            parts.append(_clean_latex(child.get("alttext") or ""))
        else:
            parts.append(_jats_inline(child, floats))
        parts.append(child.tail or "")
    return "".join(parts)


def _jats_formula(element) -> str:
    for el in element.iter():
        if _local(el.tag) == "tex-math" and el.text:
            return _clean_latex(re.sub(r"\\(?:documentclass|usepackage|begin|end)\{[^}]*\}(\[[^\]]*\])?", "", el.text).strip(" $"))
        if _local(el.tag) == "math" and el.get("alttext"):
            return _clean_latex(el.get("alttext"))
    text = _squash("".join(element.itertext()))
    return text if len(text) <= 40 else "[formula]"


def _jats_title(sec) -> str:
    title = next((child for child in sec if _local(child.tag) == "title"), None)
    return _strip_numbering(_squash(_jats_inline(title))) if title is not None else ""


def _skip_jats_sec(sec, title: str) -> bool:
    sec_type = (sec.get("sec-type") or "").lower()
    return sec_type in _SKIP_SEC_TYPES or _is_back_matter(title)


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


# ---------------------------------------------------------------------------
# Condensing and excerpting
# ---------------------------------------------------------------------------

# How much of the budget a section gets relative to the others; short
# sections are kept whole and their unused share goes to the rest.
_CATEGORY_WEIGHTS = {"intro": 0.5, "related": 0.25, "methods": 1.0, "results": 1.25, "discussion": 0.8, "body": 1.0}
_RELATED_RE = re.compile(r"related work|prior work|previous work|literature review|state of the art", re.IGNORECASE)
_INTRO_RE = re.compile(r"^(introduction|background|motivation|overview|preliminar)", re.IGNORECASE)
_METHODS_FIRST_RE = re.compile(r"experimental (setup|set-up|design|procedures?|protocol)|materials|method", re.IGNORECASE)
_RESULTS_RE = re.compile(r"result|finding|experiment|evaluation|performance|simulation|benchmark|ablation|case stud|validation", re.IGNORECASE)
_DISCUSSION_RE = re.compile(r"discussion|conclu|limitation|future (work|direction)|summary|outlook|implication|perspective", re.IGNORECASE)
_METHODS_RE = re.compile(
    r"participant|subject|patient|procedure|approach|model|framework|implementation|data|recording|acquisition|"
    r"stimul|task|design|analys|formulation|theory|algorithm|architecture|preprocessing|statistic|protocol|setup",
    re.IGNORECASE,
)


def condense(sections: Sequence[Section], max_chars: int) -> str:
    """Join sections into the stored format, trimming them to fit max_chars
    while keeping some of each: results get the largest share, the
    introduction and related work the smallest."""
    sections = [section for section in sections if section.text.strip()]
    if not sections:
        return ""
    rendered_titles = [f"## {section.title}\n\n" if section.title else "" for section in sections]
    # Each section also gets the "\n\n" joining it and, if trimmed, "\n\n[…]".
    overhead = sum(len(title) + 2 + len(_OMISSION) + 2 for title in rendered_titles)
    lengths = [len(section.text) for section in sections]
    if sum(lengths) + overhead <= max_chars:
        allocations = lengths
    else:
        weights = [_CATEGORY_WEIGHTS[_category(section.title)] for section in sections]
        allocations = _allocate(lengths, weights, max(max_chars - overhead, 0))
    parts = []
    for title, section, allocation in zip(rendered_titles, sections, allocations):
        text = _truncate_section(section.text, allocation)
        if text:
            parts.append(title + text)
    return "\n\n".join(parts).strip()


def excerpt(text: str, max_chars: int) -> str:
    """A condensed copy of a stored or extension-captured full text that
    fits max_chars - "[…]" marks where passages were left out."""
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    return condense(sections_from_text(text), max_chars)


def sections_from_text(text: str) -> List[Section]:
    """Back from the stored format, or - for text captured from a publisher
    page with the extension - split on lines that look like the standard
    section headings, dropping the page furniture before the first one and
    the reference list after."""
    if re.search(r"^## ", text, re.MULTILINE):
        sections = []
        for chunk in re.split(r"^## ", text, flags=re.MULTILINE):
            if not chunk.strip():
                continue
            title, _, body = chunk.partition("\n")
            sections.append(Section(title.strip(), body.strip()))
        if not text.startswith("## "):
            first = text.split("\n## ", 1)[0].strip()
            sections[0] = Section("", first)
        return sections
    return _sections_from_plain_text(text)


_PLAIN_HEADING_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s+|[IVX]+\.\s+)?(abstract|introduction|background|materials? and methods|methods?|"
    r"methodology|experimental procedures|star\s*\+?\s*methods|online methods|results(?: and (?:discussion|analysis))?|"
    r"related work|experiments|experimental results|evaluation|"
    r"discussion(?: and conclusions?)?|general discussion|conclusions?(?: and (?:limitations|future work|outlook))?|"
    r"limitations|references(?: and notes)?|"
    r"bibliography|acknowledge?ments?)\s*:?\s*$",
    re.IGNORECASE,
)
_REFERENCES_LINE_RE = re.compile(r"^\s*(?:\d+\.?\s+)?(references(?: and notes)?|bibliography|literature cited)\s*:?\s*$", re.IGNORECASE | re.MULTILINE)


def _sections_from_plain_text(text: str) -> List[Section]:
    lines = text.splitlines()
    headings = [(index, match.group(1)) for index, line in enumerate(lines) if (match := _PLAIN_HEADING_RE.match(line))]
    if len(headings) < 2:
        return _position_sections(text)
    sections = []
    # Before the first heading is page furniture, title and authors - but
    # where the introduction has no heading of its own (Nature, Science),
    # the introduction too.
    preamble = "\n".join(lines[: headings[0][0]]).strip()
    if len(preamble) >= 1500 and headings[0][1].lower() not in {"abstract", "introduction", "background"}:
        sections.append(Section("", re.sub(r"\n{3,}", "\n\n", preamble)))
    for position, (index, title) in enumerate(headings):
        end = headings[position + 1][0] if position + 1 < len(headings) else len(lines)
        title = title.strip().capitalize()
        if title.lower() in {"references", "bibliography"}:
            break
        if title.lower() == "abstract" or _is_back_matter(title):
            continue
        body = "\n".join(lines[index + 1 : end]).strip()
        if body:
            sections.append(Section(title, re.sub(r"\n{3,}", "\n\n", body)))
    return sections or _position_sections(text)


def _position_sections(text: str, chunks: int = 8) -> List[Section]:
    """No recognisable headings: cut the reference list if there is one, then
    split into equal parts so condensing keeps some of every part of the
    paper, not just its first pages."""
    references = list(_REFERENCES_LINE_RE.finditer(text))
    # The last such line, and only in the back half - "References" also
    # turns up in running text and tables of contents.
    if references and references[-1].start() > len(text) / 2:
        text = text[: references[-1].start()]
    text = text.strip()
    if len(text) <= MAX_STORED_CHARS:
        return [Section("", text)]
    size = len(text) // chunks + 1
    parts, start = [], 0
    while start < len(text):
        end = min(start + size, len(text))
        # End each part at a line break near the cut, not mid-word.
        newline = text.rfind("\n", start + size // 2, end) if end < len(text) else -1
        end = newline if newline > 0 else end
        parts.append(Section("", text[start:end].strip()))
        start = end
    return [part for part in parts if part.text]


def _category(title: str) -> str:
    if not title:
        return "body"
    if _RELATED_RE.search(title):
        return "related"
    if _INTRO_RE.search(title):
        return "intro"
    if _METHODS_FIRST_RE.search(title):
        return "methods"
    if _RESULTS_RE.search(title):
        return "results"
    if _DISCUSSION_RE.search(title):
        return "discussion"
    if _METHODS_RE.search(title):
        return "methods"
    return "body"


def _allocate(lengths: Sequence[int], weights: Sequence[float], budget: int) -> List[int]:
    """Water-filling: split budget by weight; whatever fits whole keeps its
    full length and frees its unused share for the rest."""
    allocations = [0] * len(lengths)
    active = set(range(len(lengths)))
    remaining = budget
    while active and remaining > 0:
        total_weight = sum(weights[i] for i in active) or 1.0
        fitting = [i for i in active if lengths[i] <= remaining * weights[i] / total_weight]
        if not fitting:
            for i in active:
                allocations[i] = int(remaining * weights[i] / total_weight)
            break
        for i in fitting:
            allocations[i] = lengths[i]
            remaining -= lengths[i]
            active.discard(i)
    return allocations


_OMISSION = "[…]"


def _truncate_section(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    # Spread the cut across subsections rather than keeping the first few
    # whole: a methods section keeps some of its participants, recording
    # and analysis parts instead of only the first.
    blocks = [block.strip() for block in re.split(r"(?=^### )", text, flags=re.MULTILINE) if block.strip()]
    if len(blocks) > 1:
        allocations = _allocate([len(block) for block in blocks], [1.0] * len(blocks), limit)
        kept = [_truncate_paragraphs(block, allocation) for block, allocation in zip(blocks, allocations) if allocation >= 200]
        return "\n\n".join(block for block in kept if block)
    return _truncate_paragraphs(text, limit)


def _truncate_paragraphs(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    kept: List[str] = []
    used = 0
    for paragraph in text.split("\n\n"):
        if used + len(paragraph) <= limit:
            kept.append(paragraph)
            used += len(paragraph) + 2
            continue
        room = limit - used
        if room >= 200 and not paragraph.startswith("### "):
            cut = paragraph[:room]
            sentence_end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
            if sentence_end >= 100:
                kept.append(cut[: sentence_end + 1])
        break
    # A heading with nothing under it is noise.
    while kept and kept[-1].startswith("### "):
        kept.pop()
    if kept:
        kept.append(_OMISSION)
    return "\n\n".join(kept)


# ---------------------------------------------------------------------------
# Text captured on the phone: a shared PDF or a page's selected text
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PdfText:
    text: str
    pages: int
    title: Optional[str]


# PDFium isn't thread-safe, and the dashboard serves requests on threads.
_PDFIUM_LOCK = threading.Lock()


def text_from_pdf(data: bytes) -> PdfText:
    """Raises ValueError for anything that isn't a readable PDF. PDFium (the
    PDF engine in Chrome) rather than pypdf: on Nature's PDFs pypdf splits a
    fair share of words into letters ("t i m es c a l e s"), PDFium doesn't."""
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # pragma: no cover - a dependency since Oct 2026
        raise ValueError("PDF support (pypdfium2) isn't installed on the server") from exc
    with _PDFIUM_LOCK:
        try:
            document = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            raise ValueError(f"not a readable PDF ({exc})") from exc
        try:
            pages = []
            for index in range(len(document)):
                page = document[index]
                text_page = page.get_textpage()
                pages.append(text_page.get_text_range())
                text_page.close()
                page.close()
            title = (document.get_metadata_dict().get("Title") or "").strip()
        finally:
            document.close()
    # Publisher PDFs often carry junk titles ("untitled", the file name).
    if len(title.split()) < 3 or title.lower().endswith((".pdf", ".doc", ".docx")):
        title = ""
    return PdfText(text=_without_running_heads(pages), pages=len(pages), title=title or None)


def _without_running_heads(pages: Sequence[str]) -> str:
    """Joins pages, minus page numbers and the journal name/running title
    repeated on every page."""
    counts: Dict[str, int] = {}
    for page in pages:
        for line in {line.strip() for line in page.splitlines()}:
            if line and len(line) < 100:
                counts[line] = counts.get(line, 0) + 1
    repeated = {line for line, count in counts.items() if count >= max(3, len(pages) // 2)}
    kept = []
    for page in pages:
        for line in page.splitlines():
            stripped = line.strip()
            if stripped in repeated or re.fullmatch(r"\d{1,4}", stripped):
                continue
            kept.append(line.rstrip())
    return "\n".join(kept)


_LIGATURES = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st"})


def clean_captured_text(text: str) -> str:
    """Line-broken text from a PDF or a web page: re-joins words hyphenated
    across a line break, drops control characters, collapses blank runs."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    # Soft hyphens; PDFium's mark for a word it re-joined across a line break.
    text = text.replace("\u00ad", "").replace("\ufffe", "")
    text = text.translate(_LIGATURES)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    text = re.sub(r"([a-z])-\n([a-z])", r"\1\2", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def doi_in_text(text: str) -> Optional[str]:
    """The paper's own DOI is printed near the start (header, footer of the
    first page, under the abstract); later ones are usually references."""
    match = _DOI_RE.search(text[:12_000])
    return _clean_doi(match.group(0)) if match else None


def full_text_for_storage(text: str) -> str:
    """Captured text in the stored format, condensed like fetched text."""
    return condense(sections_from_text(text), MAX_STORED_CHARS)


def _is_back_matter(title: str) -> bool:
    return bool(title) and bool(_SKIP_TITLE_RE.match(title.strip()))


def _strip_numbering(title: str) -> str:
    return re.sub(r"^(?:\d+(?:\.\d+)*\.?|[IVX]+\.?)\s+", "", title).strip()


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _tidy_citations(text: str) -> str:
    # Left behind by dropped citation links: "(; )", "[ , ]", "shown ( )."
    text = re.sub(r"\s*[\(\[]\s*(?:[,;–\-]\s*)*[\)\]]", "", text)
    return re.sub(r"\s+([.,;:])", r"\1", text)
