"""Your research interest profile: what paper selection looks for.

- description: your interests in your own words - what the relevance
  screener (an LLM) is told about you;
- keywords: what the arXiv / Europe PMC searches look for, and what the
  keyword ranking scores;
- researchers: people you follow - their new papers are fetched and ranked up;
- journals: their new papers matching your keywords are fetched and ranked up;
- papers: key papers that define your interests - new papers citing them are
  fetched and ranked up, and the screener sees their titles;
- your field: its name, and the word lists the keyword ranking uses before
  the LLM screens the shortlist (core terms, broader field words, off-topic
  words, usually-less-relevant words), notes for the screener, and which
  OpenAlex fields its preprint search covers. NEUROSCIENCE_EXAMPLE shows a
  filled-in one - what NeuroNews was originally tuned with.

Edited from the dashboard (/profile) or the app, stored in
data/interest_profile.json and committed like the reading list. Until it's
first saved, the configured keywords stand in and everything else is empty.
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

INTEREST_PROFILE_FILE = "interest_profile.json"

DEFAULT_DESCRIPTION = ""

# OpenAlex's 26 fields (https://docs.openalex.org/api-entities/topics): id -> name.
OPENALEX_FIELDS = {
    "11": "Agricultural and Biological Sciences", "12": "Arts and Humanities",
    "13": "Biochemistry, Genetics and Molecular Biology", "14": "Business, Management and Accounting",
    "15": "Chemical Engineering", "16": "Chemistry", "17": "Computer Science", "18": "Decision Sciences",
    "19": "Earth and Planetary Sciences", "20": "Economics, Econometrics and Finance", "21": "Energy",
    "22": "Engineering", "23": "Environmental Science", "24": "Immunology and Microbiology",
    "25": "Materials Science", "26": "Mathematics", "27": "Medicine", "28": "Neuroscience", "29": "Nursing",
    "30": "Pharmacology, Toxicology and Pharmaceutics", "31": "Physics and Astronomy", "32": "Psychology",
    "33": "Social Sciences", "34": "Veterinary", "35": "Dentistry", "36": "Health Professions",
}

# The lists of the field-specific settings (chips on the profile page).
TERM_LISTS = ("keywords", "core_terms", "broad_terms", "off_topic_terms", "caution_terms")
_SURNAME_PARTICLES = {"van", "von", "der", "den", "de", "del", "della", "di", "da", "du", "le", "la", "dos", "das", "ten", "ter", "bin", "al"}


@dataclass(frozen=True)
class Researcher:
    name: str
    affiliation: str = ""
    # Bare ORCID iD ("0000-0002-7133-509X") - the most reliable way to find
    # someone's papers; without it, name + affiliation.
    orcid: str = ""
    # Their Google Scholar / university page, if that's how they were added.
    url: str = ""
    given_names: str = ""
    family_name: str = ""
    # OpenAlex author ID ("A5044106193"), when found through OpenAlex.
    openalex_id: str = ""

    @property
    def key(self) -> str:
        return self.orcid or self.openalex_id.lower() or self.name.lower()

    def surname_and_initials(self) -> str:
        """As Europe PMC writes authors: "van Es M"."""
        given, family = self.given_names, self.family_name
        if not family:
            given, family = split_name(self.name)
        initials = "".join(part[0].upper() for part in re.split(r"[\s.\-]+", given) if part)
        return f"{family} {initials}".strip()


@dataclass(frozen=True)
class Journal:
    title: str
    issns: List[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return (self.issns[0] if self.issns else self.title).lower()


@dataclass(frozen=True)
class KeyPaper:
    title: str
    doi: str = ""
    url: str = ""
    # Europe PMC's id for it ("MED:30061566", "PPR:PPR123") - what finding
    # newer papers that cite it needs.
    europe_pmc_id: str = ""
    authors: str = ""
    year: str = ""
    venue: str = ""
    # OpenAlex work ID ("W2963403868") - finds citing papers Europe PMC
    # doesn't know of (arXiv-only key papers, newer preprints).
    openalex_id: str = ""

    @property
    def key(self) -> str:
        return (self.europe_pmc_id or self.doi or self.openalex_id or self.title).lower()


@dataclass(frozen=True)
class InterestProfile:
    description: str = DEFAULT_DESCRIPTION
    keywords: List[str] = field(default_factory=list)
    researchers: List[Researcher] = field(default_factory=list)
    journals: List[Journal] = field(default_factory=list)
    papers: List[KeyPaper] = field(default_factory=list)
    # Your field, in a word or two ("neuroscience"): the podcast's default
    # description, and what the searches look for when there are no keywords.
    field_name: str = ""
    # Ranking terms (lower case, matched anywhere in title + abstract):
    # core_terms mark a paper as squarely in your area - each ranks it up,
    # and a paper with none of them (or of your keywords) is ranked down;
    # broad_terms are the field's general words - a small lift, and never
    # learned as a dislike from your ratings; off_topic_terms rank a paper
    # well down; caution_terms a little, unless it has a core term too.
    core_terms: List[str] = field(default_factory=list)
    broad_terms: List[str] = field(default_factory=list)
    off_topic_terms: List[str] = field(default_factory=list)
    caution_terms: List[str] = field(default_factory=list)
    # Told to the LLM screener: what the keyword search finds in the wrong
    # sense, or kinds of papers to score low.
    screening_notes: str = ""
    # OpenAlex field ids (OPENALEX_FIELDS) its preprint search is limited
    # to; none = every field.
    openalex_fields: List[str] = field(default_factory=list)
    # False until it's been saved once (defaults standing in).
    saved: bool = False

    def is_empty_beyond_keywords(self) -> bool:
        return not (self.researchers or self.journals or self.papers)


def load_interest_profile(data_dir: Path, default_keywords: Optional[List[str]] = None) -> InterestProfile:
    path = data_dir / INTEREST_PROFILE_FILE
    defaults = InterestProfile(keywords=list(default_keywords or []))
    if not path.exists():
        return defaults
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return InterestProfile(
            description=str(data.get("description") or "").strip() or DEFAULT_DESCRIPTION,
            keywords=clean_keywords(data.get("keywords") or []) or defaults.keywords,
            researchers=[_known(Researcher, entry) for entry in data.get("researchers") or []],
            journals=[_known(Journal, entry) for entry in data.get("journals") or []],
            papers=[_known(KeyPaper, entry) for entry in data.get("papers") or []],
            field_name=" ".join(str(data.get("field_name") or "").split()),
            core_terms=clean_keywords(data.get("core_terms") or []),
            broad_terms=clean_keywords(data.get("broad_terms") or []),
            off_topic_terms=clean_keywords(data.get("off_topic_terms") or []),
            caution_terms=clean_keywords(data.get("caution_terms") or []),
            screening_notes=str(data.get("screening_notes") or "").strip(),
            openalex_fields=[str(f) for f in data.get("openalex_fields") or [] if str(f) in OPENALEX_FIELDS],
            saved=True,
        )
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        print(f"[neuronews] Ignoring unreadable {path} ({exc!r}) - using the default interest profile.", file=sys.stderr)
        return defaults


def save_interest_profile(data_dir: Path, profile: InterestProfile) -> InterestProfile:
    profile = replace(profile, **{name: clean_keywords(getattr(profile, name)) for name in TERM_LISTS}, saved=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    payload = {key: value for key, value in asdict(profile).items() if key != "saved"}
    payload["changed_at"] = datetime.now(timezone.utc).isoformat()
    (data_dir / INTEREST_PROFILE_FILE).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return profile


def clean_keywords(values) -> List[str]:
    """Trimmed, lower-cased, de-duplicated; commas split one entry into several."""
    seen, keywords = set(), []
    for value in values:
        for part in str(value).split(","):
            keyword = " ".join(part.split()).lower()
            if keyword and keyword not in seen:
                seen.add(keyword)
                keywords.append(keyword)
    return keywords


def split_name(name: str):
    """("Mats W.J.", "van Es") from "Mats W.J. van Es" - particles stay with the surname."""
    parts = name.split()
    if len(parts) < 2:
        return "", name.strip()
    start = len(parts) - 1
    while start > 1 and parts[start - 1].lower() in _SURNAME_PARTICLES:
        start -= 1
    return " ".join(parts[:start]), " ".join(parts[start:])


def _known(cls, entry: dict):
    """Only the fields the class has - a newer file's extras don't break an older reader."""
    fields = cls.__dataclass_fields__
    return cls(**{key: value for key, value in dict(entry).items() if key in fields})


# How far each kind of match moves a candidate at the keyword stage (scores
# there run ~5-20; the strongest topical signal is a few points).
REASON_BONUS = {"researcher": 5.0, "cites": 3.0, "journal": 1.5}


class InterestMatcher:
    """Why a candidate paper matches your profile beyond its keywords: who
    wrote it, where it appeared, and - for papers the profile search found -
    which key paper it cites."""

    def __init__(self, profile: InterestProfile, found_because: Optional[dict] = None):
        self.profile = profile
        # paper URL -> reasons from fetch_profile_papers
        self.found_because = found_because or {}
        self._journals = {_squash(j.title): j.title for j in profile.journals}

    def reasons(self, paper) -> List[str]:
        reasons = list(self.found_because.get(paper.url, []))
        for researcher in self.profile.researchers:
            reason = f"by {researcher.name}, whom you follow"
            if reason not in reasons and any(_same_person(author, researcher) for author in paper.authors):
                reasons.append(reason)
        journal = self._journals.get(_squash(paper.venue or ""))
        if journal and not any(r.startswith(f"in {journal}") for r in reasons):
            reasons.append(f"in {journal}, a journal you follow")
        return reasons

    def bonus(self, paper) -> float:
        kinds = {_reason_kind(reason) for reason in self.reasons(paper)}
        return sum(REASON_BONUS[kind] for kind in kinds if kind)


def _reason_kind(reason: str) -> Optional[str]:
    if reason.startswith("by "):
        return "researcher"
    if reason.startswith("citing "):
        return "cites"
    if reason.startswith("in "):
        return "journal"
    return None


def _same_person(author: str, researcher: Researcher) -> bool:
    """"Mark W. Woolrich", "Woolrich MW" and "M. Woolrich" all match Mark
    Woolrich: the surname as whole words plus the first initial."""
    given, family = researcher.given_names, researcher.family_name
    if not family:
        given, family = split_name(researcher.name)
    words = re.findall(r"[^\W\d_]+", author.lower())
    family_words = re.findall(r"[^\W\d_]+", family.lower())
    if not family_words or not given:
        return False
    for start in range(len(words) - len(family_words) + 1):
        if words[start : start + len(family_words)] == family_words:
            others = words[:start] + words[start + len(family_words):]
            initial = given.strip()[0].lower()
            # "Woolrich MW" keeps its initials together.
            return any(word[0] == initial for word in others)
    return False


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower().replace("&", "and").removeprefix("the "))


# What NeuroNews was first tuned with (MEG/EEG, cognitive and computational
# neuroscience): an example of a filled-in field, which the profile page
# offers as a starting point while a profile has no field terms.
NEUROSCIENCE_EXAMPLE = {
    "field_name": "neuroscience",
    "description": (
        "MEG/EEG, cognitive neuroscience, computational neuroscience, functional connectivity and network "
        "analysis of brain activity, decoding of neural/brain signals, brain dynamics and oscillations, "
        "and source reconstruction methods."
    ),
    "keywords": [
        "meg", "eeg", "fmri", "neuroimaging", "cognitive neuroscience", "computational neuroscience",
        "brain dynamics", "connectivity", "decoding", "representation",
    ],
    "core_terms": [
        "meg", "eeg", "m/eeg", "magnetoencephalography", "electroencephalography", "cognitive neuroscience",
        "computational neuroscience", "brain dynamics", "connectivity", "source reconstruction", "decoding",
        "representational", "time-frequency", "oscillation", "oscillatory",
    ],
    "broad_terms": [
        "brain", "neural", "neuron", "cognition", "cognitive", "network", "dynamics", "attention",
        "fmri", "mri", "neuroimaging",
    ],
    "off_topic_terms": [
        "erectile dysfunction", "prostate", "oncology", "cancer", "cardiology", "diabetes", "kidney", "renal",
        "gastrointestinal", "orthopedic",
    ],
    "caution_terms": ["alzheimer", "dementia", "parkinson", "stroke", "schizophrenia", "autism", "depression"],
    "screening_notes": (
        "- \"decoding\" meaning speculative/video/text decoding in ML or signal compression, or used metaphorically "
        "(\"decoding disease pathogenesis\")\n"
        "- \"connectivity\" meaning fluid/porous-media, telecom or financial connectivity - anything not about brain "
        "functional/structural connectivity\n"
        "- \"representation\" meaning mathematical/physics representation theory, not neural representations of information\n"
        "- MRI/neuroimaging studies of a clinical condition (dental, orthopedic, oncology, rare syndromes, case reports) "
        "that don't involve cognitive/computational neuroscience methods or brain dynamics/connectivity analysis"
    ),
    "openalex_fields": ["28", "32"],
}


def has_field_terms(profile: InterestProfile) -> bool:
    return bool(profile.core_terms or profile.broad_terms or profile.off_topic_terms or profile.caution_terms or profile.screening_notes)


def protected_terms(profile: InterestProfile, keywords: List[str]) -> List[str]:
    """Your core interests - never learned as likes or dislikes from your
    ratings (preferences.py): a disliked paper that shares your main method
    says nothing about that method."""
    return list(keywords) + profile.core_terms + profile.broad_terms + ([profile.field_name] if profile.field_name else [])
