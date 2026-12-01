from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence

from .config import AppConfig
from .curation import CurationProfile
from .interest_profile import InterestMatcher, InterestProfile, clean_keywords
from .llm_client import call_chat_completion, parse_json_object
from .models import Paper, RankedPaper
from .preferences import PreferenceModel


# The field's word lists (core terms, broader field words, off-topic and
# usually-less-relevant words) are part of your interest profile - set on the
# dashboard's profile page; see interest_profile.py. Without a profile they're
# empty, and your keywords alone act as core terms.


# How far your ratings move a candidate. Strengths are 0..1 (see
# PreferenceModel.strengths); dislikes deliberately count for more than likes.
# Keyword-stage scores run ~5-20, so a paper on the same topic as a 1-star one
# drops ~8 and usually out of the pool sent to the LLM. On the LLM's 0-10
# scale (6 = selection bar) it loses up to 6, enough to sink an 8.
DISLIKE_WEIGHT_KEYWORD, LIKE_WEIGHT_KEYWORD = 8.0, 3.0
DISLIKE_WEIGHT_LLM, LIKE_WEIGHT_LLM = 6.0, 2.0
# Below the 6.0 relevance bar but at least tangentially on-topic, on the
# prompt's 0-10 scale (0-2: a keyword false positive).
TOP_UP_MIN_SCORE = 4.0


def rank_papers(
    papers: Iterable[Paper],
    keywords: Iterable[str],
    top_n: int = 10,
    preferences: Optional[PreferenceModel] = None,
    curation_profile: Optional[CurationProfile] = None,
    interest: Optional[InterestMatcher] = None,
) -> List[RankedPaper]:
    keyword_list = [keyword.lower().strip() for keyword in keywords if keyword.strip()]
    terms = FieldTerms.of(interest.profile if interest else None, keyword_list)
    ranked: List[RankedPaper] = []
    for paper in papers:
        text = f"{paper.title} {paper.abstract}".lower()
        matched = [keyword for keyword in keyword_list if keyword in text]
        score = _score(paper, matched, keyword_list, curation_profile, terms)
        if interest:
            score += interest.bonus(paper)
        if preferences:
            liked, disliked = preferences.strengths(paper)
            score += LIKE_WEIGHT_KEYWORD * liked - DISLIKE_WEIGHT_KEYWORD * disliked
        ranked.append(RankedPaper(paper=paper, score=score, matched_keywords=matched))
    ranked.sort(key=lambda item: (item.score, item.paper.published_at), reverse=True)
    return ranked[:top_n]


def relevance_scores(
    papers: Sequence[Paper],
    keywords: Iterable[str],
    preferences: Optional[PreferenceModel] = None,
    interest: Optional[InterestMatcher] = None,
) -> List[float]:
    """How well each paper matches your interests - keywords, the profile's
    researchers/journals/key papers, your ratings - leaving out what only
    matters when picking from a fresh batch (how new it is, how long its
    abstract is). The reading list's "relevance" order. A paper known only
    by its title isn't marked down as off-topic: a title is too short to
    show the field's terms that penalty looks for."""
    keyword_list = [keyword.lower().strip() for keyword in keywords if keyword.strip()]
    terms = FieldTerms.of(interest.profile if interest else None, keyword_list)
    scores = []
    for paper in papers:
        text = f"{paper.title} {paper.abstract}".lower()
        matched = [keyword for keyword in keyword_list if keyword in text]
        score = _topic_score(paper, text, matched, keyword_list, terms, penalize=bool(paper.abstract))
        if interest:
            score += interest.bonus(paper)
        if preferences:
            liked, disliked = preferences.strengths(paper)
            score += LIKE_WEIGHT_KEYWORD * liked - DISLIKE_WEIGHT_KEYWORD * disliked
        scores.append(score)
    return scores


def _score(
    paper: Paper,
    matched_keywords: List[str],
    all_keywords: List[str],
    curation_profile: Optional[CurationProfile] = None,
    terms: Optional["FieldTerms"] = None,
) -> float:
    text = f"{paper.title} {paper.abstract}".lower()
    recency_bonus = _recency_bonus(paper.published_at)
    abstract_length_bonus = min(len(paper.abstract.split()) / 250.0, 1.0)
    source_bonus = 0.5 if paper.source == "PubMed" else 0.3
    curation_bonus = _curation_bonus(paper, text, curation_profile)
    topic = _topic_score(paper, text, matched_keywords, all_keywords, terms or FieldTerms.of(None, all_keywords))
    return topic + recency_bonus + abstract_length_bonus + source_bonus + curation_bonus


def _topic_score(
    paper: Paper, text: str, matched_keywords: List[str], all_keywords: List[str], terms: "FieldTerms", penalize: bool = True
) -> float:
    keyword_bonus = len(matched_keywords) * 1.5
    title_bonus = sum(1.0 for keyword in matched_keywords if keyword in paper.title.lower())
    coverage_bonus = len(set(matched_keywords)) / max(len(set(all_keywords)), 1)
    domain_bonus = _domain_bonus(text, terms)
    domain_penalty = _domain_penalty(text, matched_keywords, terms) if penalize else 0.0
    return keyword_bonus + title_bonus + coverage_bonus + domain_bonus - domain_penalty


class FieldTerms:
    """The profile's field word lists, ready for matching. Your keywords
    count as core terms too, except those you've listed as broader field
    words (deliberately weak, generic ones)."""

    def __init__(self, core: List[str], broad: List[str], off_topic: List[str], caution: List[str]):
        self.core, self.broad, self.off_topic, self.caution = core, broad, off_topic, caution

    @classmethod
    def of(cls, profile: Optional[InterestProfile], keywords: List[str]) -> "FieldTerms":
        profile = profile or InterestProfile()
        broad = clean_keywords(profile.broad_terms)
        core = clean_keywords(profile.core_terms)
        core += [k for k in clean_keywords(keywords) if k not in core and k not in broad]
        return cls(core, broad, clean_keywords(profile.off_topic_terms), clean_keywords(profile.caution_terms))


def _recency_bonus(published_at: datetime) -> float:
    """Day > week > month priority as a soft nudge, not a hard cutoff: a
    same-day paper gets a real edge, that edge tapers off across the first
    week, and fades to nothing by a month out - but a clearly more relevant
    older paper can still out-score a mediocre new one, since domain/keyword
    bonuses (up to ~5-8 points) dwarf this (max 3.0). Papers older than a
    month get no recency credit at all, though they're still eligible if
    they were fetched and are genuinely relevant."""
    days = max((datetime.now(timezone.utc) - published_at).total_seconds() / 86400.0, 0.0)
    if days <= 1.0:
        return 3.0
    if days <= 7.0:
        return 3.0 - 2.0 * (days - 1.0) / 6.0  # 3.0 -> 1.0 over day 1 to day 7
    if days <= 30.0:
        return 1.0 - 1.0 * (days - 7.0) / 23.0  # 1.0 -> 0.0 over day 7 to day 30
    return 0.0


def _domain_bonus(text: str, terms: FieldTerms) -> float:
    core_hits = sum(1 for term in terms.core if term in text)
    broad_hits = sum(1 for term in terms.broad if term in text)
    if core_hits == 0:
        # The field's general words alone are a weak signal at best - capped
        # low so they can't carry a paper to the top of the list on their own.
        return min(broad_hits * 0.2, 1.0)
    return min(core_hits * 1.6 + broad_hits * 0.4, 5.0)


def _domain_penalty(text: str, matched_keywords: List[str], terms: FieldTerms) -> float:
    off_topic_hits = sum(1 for term in terms.off_topic if term in text)
    caution_hits = sum(1 for term in terms.caution if term in text)
    core_hits = sum(1 for term in terms.core if term in text)
    penalty = off_topic_hits * 2.2
    if caution_hits and core_hits == 0 and not matched_keywords:
        penalty += caution_hits * 0.8
    elif caution_hits and core_hits == 0:
        penalty += caution_hits * 0.5
    if terms.core and core_hits == 0:
        # Nothing specific to your research at all - the field in general,
        # not your area. Knocked down hard rather than relying on an
        # ever-growing list of off-topic words.
        penalty += 3.0
    return penalty


def _curation_bonus(paper: Paper, text: str, curation_profile: Optional[CurationProfile]) -> float:
    if not curation_profile:
        return 0.0
    exact_candidates = [paper.identifier, paper.doi, paper.url, paper.title]
    if any(candidate and candidate.lower().strip() in curation_profile.exact_keys for candidate in exact_candidates):
        return 4.0
    bonus = 0.0
    for term, weight in curation_profile.term_weights.items():
        if term in text:
            bonus += 0.35 * weight
    return min(bonus, 3.0)


def llm_filter_and_rank(
    candidates: List[RankedPaper],
    config: AppConfig,
    top_n: int,
    preferences: Optional[PreferenceModel] = None,
    interest: Optional[InterestMatcher] = None,
) -> Optional[List[RankedPaper]]:
    """Re-rank a keyword-prefiltered candidate pool using an LLM judgment call.

    Keyword substring matching can't tell "neural decoding" from "speculative
    decoding" or "brain connectivity" from "fluid connectivity in porous media" -
    it just sees the same word. This asks the LLM to actually judge topical
    relevance, using the keyword pass only as a cheap first-stage candidate filter.
    Returns None (caller should fall back to the keyword ranking) if no API key
    is configured or the call/parse fails for any reason.
    """
    api_key = config.openai_api_key or os.getenv("OPENAI_API_KEY")
    if not api_key:
        print("[neuronews] No OPENAI_API_KEY configured; falling back to keyword-only ranking.", file=sys.stderr)
        return None
    if not candidates:
        return None

    base_url = (config.openai_base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    model = config.summary_model or os.getenv("OPENAI_MODEL", "gpt-4o-mini")

    interest = interest or InterestMatcher(InterestProfile(keywords=list(config.keywords)))
    listing = "\n\n".join(
        f"[{index}] Title: {item.paper.title}\nAbstract: {_shorten(item.paper.abstract, 500)}" + _found_because(interest, item.paper)
        for index, item in enumerate(candidates, start=1)
    )
    prompt = f"""You are screening papers for a researcher. {_profile_prompt(interest.profile)}
Score each paper below 0-10 for how relevant it genuinely is to THAT specific research -
not just whether it shares a keyword. Papers matched into this list by simple keyword search
often share a word with the researcher's interests without being remotely related - a word used
in another sense, or in another field. Score these LOW (0-2) even though they matched a keyword.
{_screening_notes(interest.profile)}
Score HIGH (7-10) papers that are genuinely about the research described above. A paper by a
researcher they follow, or building on one of their key papers, deserves at least 7 unless it's
clearly about something else entirely.

{_ratings_prompt(preferences, interest.profile)}Return ONLY a JSON object: {{"scores": [{{"index": 1, "score": 0}}, ...]}} with exactly one
entry per paper listed below, in order.

PAPERS:
{listing}
"""
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a precise, skeptical research relevance screener. You always return valid JSON when asked to."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.0,
        # One small {"index", "score"} entry per candidate, ~10 tokens each -
        # the pool can reach a few hundred with the reading list's general
        # items competing, so a fixed 3000 could truncate the JSON.
        "max_tokens": max(3000, 16 * len(candidates)),
    }
    content = call_chat_completion(base_url, api_key, payload, log_label="Relevance-filter")
    if content is None:
        return None
    parsed = parse_json_object(content, log_label="Relevance-filter")
    if parsed is None:
        return None

    try:
        raw_scores = {int(entry["index"]): float(entry["score"]) for entry in parsed["scores"]}
    except (KeyError, TypeError, ValueError) as exc:
        print(f"[neuronews] Relevance-filter LLM response didn't match the expected shape ({exc!r}); falling back to keyword-only ranking. Parsed keys: {list(parsed.keys()) if isinstance(parsed, dict) else type(parsed)}", file=sys.stderr)
        return None

    scored = []
    for index, item in enumerate(candidates, start=1):
        score = raw_scores.get(index, 0.0)
        if preferences:
            liked, disliked = preferences.strengths(item.paper)
            score += LIKE_WEIGHT_LLM * liked - DISLIKE_WEIGHT_LLM * disliked
        scored.append((score, item))
    if preferences:
        _log_rating_effect(preferences, candidates, raw_scores, scored)
    scored.sort(key=lambda pair: pair[0], reverse=True)
    relevant = [(score, item) for score, item in scored if score >= 6.0]
    # A strict relevance bar is the whole point (better to skip junk than pad
    # with it), but on a genuinely slow day for this narrow a research niche it
    # can leave just one paper meeting the bar. Top up the in-depth tier with
    # the next-best candidates - but only plausibly related ones: topping up
    # with anything put a UAV-swarm networking paper (scored 0) in an episode
    # once papers without full text were excluded (Oct 2026).
    min_papers = min(config.max_detailed_papers, len(scored))
    if len(relevant) >= min_papers:
        chosen = relevant
    else:
        chosen = [(score, item) for score, item in scored[:min_papers] if score >= TOP_UP_MIN_SCORE]
    return [
        RankedPaper(paper=item.paper, score=score, matched_keywords=item.matched_keywords)
        for score, item in chosen[:top_n]
    ]


# Preprint servers' DOIs: arXiv, bioRxiv/medRxiv (old and 2026 prefix),
# OSF (PsyArXiv...), Research Square, Preprints.org, Authorea/TechRxiv,
# EcoEvoRxiv, ChemRxiv, SSRN. bioRxiv shares 10.1101 with Cold Spring Harbor
# journals ("10.1101/gr.123"), whose DOIs aren't all digits.
_PREPRINT_DOI_RE = re.compile(
    r"^10\.(48550|64898|31234|31219|31235|31222|21203|20944|22541|36227|32942|26434|2139/ssrn|1101/(\d{4}\.\d{2}\.\d{2}\.)?\d{6,})",
    re.IGNORECASE,
)
_PREPRINT_URL_RE = re.compile(
    r"arxiv\.org/|biorxiv\.org/|medrxiv\.org/|psyarxiv|researchsquare\.com/|osf\.io/preprints|preprints\.org/|ssrn\.com/|europepmc\.org/article/PPR/",
    re.IGNORECASE,
)
# How much higher (on the screener's 0-10 scale) a preprint must score than
# the best published paper left to take a slot beyond the preprint share.
PREPRINT_OVERRIDE_MARGIN = 2.0


def is_preprint(paper: Paper) -> bool:
    """Not (yet) peer-reviewed: from a preprint server, whichever source
    found it - PubMed indexes some bioRxiv preprints too."""
    if _PREPRINT_DOI_RE.match((paper.doi or "").strip()) or _PREPRINT_URL_RE.search(paper.url or ""):
        return True
    return paper.source in ("arXiv", "Preprint")


def balanced_pool(ranked: List[RankedPaper], size: int, max_preprint_share: float) -> List[RankedPaper]:
    """The best `size` candidates, with room kept for published papers: at
    least (1 - max_preprint_share) of the pool - and never less than half -
    goes to published ones when there are that many. Best first."""
    if max_preprint_share >= 1.0:
        return ranked[:size]
    published = [item for item in ranked if not is_preprint(item.paper)]
    preprints = [item for item in ranked if is_preprint(item.paper)]
    n_published = min(len(published), max(size - round(size * max_preprint_share), size // 2))
    pool = published[:n_published] + preprints[: size - n_published]
    pool += published[n_published : n_published + size - len(pool)]
    return sorted(pool, key=lambda item: item.score, reverse=True)


def balance_preprints(
    ranked: List[RankedPaper], slots: int, max_preprint_share: float, margin: float = PREPRINT_OVERRIDE_MARGIN
) -> List[RankedPaper]:
    """ranked (best first) reordered so that about max_preprint_share of the
    first `slots` are preprints. A soft limit: beyond it a preprint still
    goes first if it scores at least `margin` above the best published paper
    left, and preprints fill any slots published papers can't. The rest
    follow as spares, in the same spirit."""
    if max_preprint_share >= 1.0:
        return list(ranked)
    cap = round(slots * max_preprint_share)
    published = [item for item in ranked if not is_preprint(item.paper)]
    preprints = [item for item in ranked if is_preprint(item.paper)]
    ordered: List[RankedPaper] = []
    taken_preprints = 0
    while published or preprints:
        if preprints and (
            not published
            or (preprints[0].score > published[0].score and (taken_preprints < cap or preprints[0].score >= published[0].score + margin))
        ):
            ordered.append(preprints.pop(0))
            taken_preprints += 1
        else:
            ordered.append(published.pop(0))
    return ordered


def _profile_prompt(profile: InterestProfile) -> str:
    """The researcher as their interest profile describes them."""
    lines = [f"In their own words, their research is about: {profile.description.strip()}"] if profile.description.strip() else []
    if profile.field_name:
        lines.append(f"Their field: {profile.field_name}.")
    if profile.keywords:
        lines.append(f"Their keywords: {', '.join(profile.keywords)}.")
    if profile.researchers:
        people = ", ".join(f"{r.name} ({r.affiliation})" if r.affiliation else r.name for r in profile.researchers)
        lines.append(f"Researchers whose work they follow closely: {people}.")
    if profile.journals:
        lines.append(f"Journals they follow: {', '.join(j.title for j in profile.journals)}.")
    if profile.papers:
        lines.append("Key papers that define their interests:")
        lines += [f"- {p.title}" + (f" ({p.authors}, {p.year})" if p.authors and p.year else "") for p in profile.papers]
    return "\n".join(lines) + "\n"


def _found_because(interest: InterestMatcher, paper: Paper) -> str:
    reasons = interest.reasons(paper)
    return f"\nFound because it's {'; '.join(reasons)}." if reasons else ""


def _screening_notes(profile: InterestProfile) -> str:
    notes = profile.screening_notes.strip()
    return f"The researcher's own notes on what to score LOW:\n{notes}\n" if notes else ""


def _ratings_prompt(preferences: Optional[PreferenceModel], profile: Optional[InterestProfile] = None) -> str:
    if not preferences:
        return ""
    liked, disliked = preferences.liked_and_disliked_titles()
    lines = ["The researcher has rated papers from earlier episodes - treat these as strong evidence."]
    if disliked:
        lines.append(
            "Rated NOT relevant (1-2 out of 5). Score papers on the same specific topic, intervention or "
            "application LOW (0-3), even if they otherwise fit the areas above. Judge by topic, not by shared "
            f"methods: {_shared_methods(profile)} alone does not make a paper similar to these."
        )
        lines += [f"- {title}" for title in disliked]
    if liked:
        lines.append("Rated highly relevant (4-5 out of 5). Papers on the same topic deserve a HIGH score:")
        lines += [f"- {title}" for title in liked]
    return "\n".join(lines) + "\n\n"


def _shared_methods(profile: Optional[InterestProfile]) -> str:
    core = (profile.core_terms if profile else [])[:3]
    return f"using {', '.join(core)} or another of their core methods" if core else "using one of their core methods"


def _log_rating_effect(preferences: PreferenceModel, candidates: List[RankedPaper], raw_scores: Dict[int, float], scored) -> None:
    """Shows in the preview run's log how your ratings changed the pick."""
    kept_out = [
        item for index, (score, item) in enumerate(scored, start=1)
        if raw_scores.get(index, 0.0) >= 6.0 > score
    ]
    let_in = [
        item for index, (score, item) in enumerate(scored, start=1)
        if score >= 6.0 > raw_scores.get(index, 0.0)
    ]
    message = f"[neuronews] Ratings ({len(preferences.rated)} rated papers): kept out {len(kept_out)} candidate(s) resembling papers you rated down"
    if kept_out:
        example = kept_out[0].paper
        resembles = preferences.closest_disliked(example)
        message += f", e.g. '{_shorten(example.title, 70)}'" + (f" (like '{_shorten(resembles.title, 60)}')" if resembles else "")
    message += f"; let in {len(let_in)} resembling papers you rated up."
    print(message, file=sys.stderr)


def _shorten(text: str, limit: int) -> str:
    cleaned = " ".join(text.split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1].rstrip() + "…"
