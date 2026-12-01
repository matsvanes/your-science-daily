from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .archive import iter_aired_papers
from .curation import CurationItem
from .models import Paper

# Turns star ratings into a preference signal for picking papers.
#
# A rating used to count only for that exact paper - which, once aired, is
# never picked again - so ratings had no effect on what came next (and a
# 1-star rating even nudged its paper *up*). Instead, every rated paper now
# pulls similar candidates up (4-5 stars) or pushes them down (1-2 stars),
# scaled by how similar they are. Similarity is TF-IDF cosine over title +
# abstract: in a field this narrow everything shares "EEG"/"brain"/"neural",
# so it's the rarer, topic-specific words ("sleep", "seizure", "meditation")
# that decide what counts as the same kind of paper.

# Calibrated on the 584 aired papers in out/*/digest.json (Oct 2026): random
# pairs have median similarity 0.02 and 99% fall below 0.10 (shared field
# vocabulary only); 0.12-0.17 is the same sub-area (e.g. two tDCS studies);
# 0.20+ is the same topic (two papers on dynamic connectivity in Alzheimer's,
# two on sleep oscillations). The effect starts at LOW and is full by HIGH.
SIMILARITY_LOW = 0.10
SIMILARITY_HIGH = 0.25

_TOKEN = re.compile(r"[a-z][a-z0-9\-]{2,}")
_STOPWORDS = frozenset(
    """
    the and for with from that this these those into onto over under using used use uses based
    our their there here which while where when what who whom whose than then them they its
    are was were been being have has had not but can could may might must shall should will would
    also such more most less least very much many some any each other both between among within
    without across after before during through about above below via per vs versus however thus
    therefore whereas although because since toward towards upon
    study studies paper results result findings finding method methods approach approaches analysis
    analyses data dataset datasets model models modeling modelling proposed propose present presents
    show shows shown showed demonstrate demonstrates demonstrated suggest suggests suggested reveal
    revealed reveals investigate investigated examine examined provide provides provided compared
    comparison significant significantly different difference differences effect effects new novel
    two three one first second however participants subjects patients healthy control controls
    group groups total including include includes included respectively associated association
    related higher lower increased decreased increase decrease across overall potential role key
    important well found observed level levels high low performance task tasks system systems
    """.split()
)


@dataclass(frozen=True)
class RatedPaper:
    title: str
    abstract: str
    rating: float

    @property
    def preference(self) -> float:
        """-1..+1: 1 star -1, 2 stars -0.75, 3 neutral, 4 stars +0.5, 5 +1.
        Low ratings weigh more than high ones - a low rating means "not at
        all relevant", which should steer picks away firmly."""
        if self.rating < 3.0:
            return -min(1.0, (3.0 - self.rating) * 0.75)
        return min(1.0, (self.rating - 3.0) / 2.0)


def collect_rated_papers(data_dir: Path, output_dir: Path, curation_items: Iterable[CurationItem]) -> List[RatedPaper]:
    """Every rating there is: aired papers rated in the dashboard/app
    (data/feedback.json, resolved to their text via the episode archives)
    plus reading-list items given a rating."""
    rated: List[RatedPaper] = []
    feedback = _load_feedback(data_dir)
    if feedback:
        aired = _aired_papers_by_key(output_dir)
        for key, rating in feedback.items():
            paper = aired.get(key) or aired.get(key.strip().lower())
            if paper is not None:
                rated.append(RatedPaper(paper.title, paper.abstract, rating))
    for item in curation_items:
        if item.rating is not None:
            rated.append(RatedPaper(item.paper_title or item.title, item.abstract, float(item.rating)))
    return rated


class PreferenceModel:
    """Scores how much a candidate resembles papers you rated up or down.

    [protected_terms] are your core interests (configured keywords, MEG/EEG,
    connectivity, ...) and are left out of the comparison: a 2-star tDCS
    paper that happens to measure directional connectivity says you don't
    want tDCS papers, not that you've gone off connectivity.
    """

    def __init__(self, rated: Iterable[RatedPaper], corpus: Iterable[str] = (), protected_terms: Iterable[str] = ()):
        self.rated = [paper for paper in rated if paper.preference != 0.0]
        self._protected = frozenset(word for term in protected_terms for word in _TOKEN.findall(term.lower()))
        rated_texts = [f"{paper.title} {paper.abstract}" for paper in self.rated]
        # Document frequencies over today's candidates as well as the rated
        # papers, so a term common across *today's* field reads as generic.
        documents = [self._terms(text) for text in list(corpus) + rated_texts]
        self._idf = _idf(documents)
        self._rated_vectors = [_tfidf(self._terms(text), self._idf) for text in rated_texts]

    def _terms(self, text: str) -> List[str]:
        return [term for term in _terms(text) if term not in self._protected]

    def __bool__(self) -> bool:
        return bool(self.rated)

    def strengths(self, paper: Paper) -> Tuple[float, float]:
        """(liked, disliked), each 0..1: resemblance to the closest paper
        rated up / down, scaled by how strongly it was rated."""
        if not self.rated:
            return 0.0, 0.0
        vector = _tfidf(self._terms(f"{paper.title} {paper.abstract}"), self._idf)
        liked = disliked = 0.0
        for rated, rated_vector in zip(self.rated, self._rated_vectors):
            strength = _strength(_cosine(vector, rated_vector)) * abs(rated.preference)
            if rated.preference > 0:
                liked = max(liked, strength)
            else:
                disliked = max(disliked, strength)
        return liked, disliked

    def closest_disliked(self, paper: Paper) -> Optional[RatedPaper]:
        vector = _tfidf(self._terms(f"{paper.title} {paper.abstract}"), self._idf)
        scored = [
            (_cosine(vector, rated_vector), rated)
            for rated, rated_vector in zip(self.rated, self._rated_vectors)
            if rated.preference < 0
        ]
        return max(scored, key=lambda pair: pair[0])[1] if scored else None

    def liked_and_disliked_titles(self, limit: int = 15) -> Tuple[List[str], List[str]]:
        """Titles for the LLM prompt, most clear-cut ratings first."""
        ordered = sorted(self.rated, key=lambda paper: -abs(paper.preference))
        liked = [paper.title for paper in ordered if paper.preference > 0][:limit]
        disliked = [paper.title for paper in ordered if paper.preference < 0][:limit]
        return liked, disliked


def _strength(similarity: float) -> float:
    return max(0.0, min(1.0, (similarity - SIMILARITY_LOW) / (SIMILARITY_HIGH - SIMILARITY_LOW)))


def _terms(text: str) -> List[str]:
    # Single words only: adding word pairs sounds more topic-specific, but on
    # real abstracts it made almost every pair look unrelated (most pairs occur
    # once), squashing same-topic similarity from ~0.3 to ~0.15.
    words = [word.strip("-") for word in _TOKEN.findall(text.lower())]
    return [word for word in words if len(word) >= 3 and word not in _STOPWORDS]


def _idf(documents: List[List[str]]) -> Dict[str, float]:
    count = len(documents)
    frequency: Counter = Counter()
    for terms in documents:
        frequency.update(set(terms))
    return {term: math.log((1 + count) / (1 + df)) + 1.0 for term, df in frequency.items()}


def _tfidf(terms: List[str], idf: Dict[str, float]) -> Dict[str, float]:
    counts = Counter(terms)
    # Unseen terms (not in the corpus the IDF was built from) are maximally rare.
    default = max(idf.values(), default=1.0)
    vector = {term: (1 + math.log(n)) * idf.get(term, default) for term, n in counts.items()}
    norm = math.sqrt(sum(value * value for value in vector.values())) or 1.0
    return {term: value / norm for term, value in vector.items()}


def _cosine(a: Dict[str, float], b: Dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(value * b.get(term, 0.0) for term, value in a.items())


def _load_feedback(data_dir: Path) -> Dict[str, float]:
    path = data_dir / "feedback.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return {str(key): float(value) for key, value in data.items()} if isinstance(data, dict) else {}


def _aired_papers_by_key(output_dir: Path) -> Dict[str, Paper]:
    """Aired papers by every value a rating could be stored under (the
    dashboard keys ratings by identifier > doi > url > title), raw and
    lower-cased."""
    papers: Dict[str, Paper] = {}
    for paper in iter_aired_papers(output_dir):
        for value in (paper.identifier, paper.doi, paper.url, paper.title):
            if value:
                papers.setdefault(value, paper)
                papers.setdefault(value.strip().lower(), paper)
    return papers
