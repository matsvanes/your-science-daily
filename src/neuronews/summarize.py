from __future__ import annotations

import html
import json
import os
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import AppConfig
from .curation import _title_without_site
from .fulltext import MAX_STORED_CHARS, excerpt
from .llm_client import call_chat_completion, parse_json_object
from .models import EpisodeChapter, RankedPaper

SILENCE_GAP_SECONDS = 0.9


@dataclass(frozen=True)
class VoiceSegment:
    role: str  # "host" | "voice_a" | "voice_b"
    kind: str  # "intro" | "detailed" | "brief" | "outro"
    text: str
    paper_index: Optional[int] = None


@dataclass(frozen=True)
class EpisodeScript:
    segments: List[VoiceSegment]
    transcript_text: str


def build_summary_markdown(ranked_papers: List[RankedPaper], keywords: List[str]) -> str:
    if not ranked_papers:
        return "# Daily digest\n\nNo papers matched the current query set."

    lines = ["# Daily digest", "", f"Keywords: {', '.join(keywords)}", ""]
    for index, item in enumerate(ranked_papers, start=1):
        paper = item.paper
        authors = _author_line(paper.authors)
        methods = _summarize_methods(paper.abstract)
        findings = _summarize_findings(paper.abstract)
        relevance = _summarize_relevance(paper.abstract, keywords)
        convincing = _assess_convincingness(paper.abstract)
        lines.extend([
            f"## {index}. {paper_title(paper)}",
            f"- {authors}",
            f"- Venue/source: {paper_venue(paper) or paper.source}",
            f"- Published: {paper.published_at.date().isoformat()}",
            f"- Link: {paper.url}",
            "",
            f"### What they did\n{methods}",
            "",
            f"### What they found\n{findings}",
            "",
            f"### Why it matters\n{relevance}",
            "",
            f"### How convincing is it?\n{convincing}",
            "",
        ])
    return "\n".join(lines).strip() + "\n"


def build_shownotes_html(ranked_papers: List[RankedPaper], keywords: List[str]) -> str:
    if not ranked_papers:
        return "<p>No papers matched the current query set.</p>"

    items = []
    for index, item in enumerate(ranked_papers, start=1):
        paper = item.paper
        authors = html.escape(_author_line(paper.authors))
        title = html.escape(paper_title(paper))
        venue = html.escape(paper_venue(paper) or "")
        published = html.escape(paper.published_at.date().isoformat())
        url = html.escape(paper.url, quote=True)
        relevance = html.escape(_summarize_relevance(paper.abstract, keywords))
        items.append(
            "<li>"
            f"<strong>{index}. <a href=\"{url}\">{title}</a></strong>"
            f" <span>({authors}; {venue}; {published})</span>"
            f"<br><span>{relevance}</span>"
            "</li>"
        )
    return "<ol>" + "".join(items) + "</ol>"


# ---------------------------------------------------------------------------
# Episode script (transcript) generation
# ---------------------------------------------------------------------------

def build_episode_script(
    ranked_papers: List[RankedPaper],
    config: AppConfig,
    generated_at: Optional[datetime] = None,
) -> EpisodeScript:
    generated_at = generated_at or datetime.now(timezone.utc)
    detailed = ranked_papers[: config.max_detailed_papers]
    brief = ranked_papers[config.max_detailed_papers : config.max_papers_total]
    if not (detailed or brief):
        raise SystemExit("No papers to narrate.")
    # The last line of defence for "no abstract-only narration": whichever
    # path got here (daily run, regenerate), a paper without full text is
    # never narrated. pipeline.py keeps such papers out before this point.
    missing = [item.paper.title for item in detailed + brief if not (item.paper.full_text or "").strip()]
    if missing:
        raise SystemExit(
            "Not narrating papers without full text: " + "; ".join(f"'{title}'" for title in missing)
            + ". Capture their full text with the Firefox extension, or leave them out."
        )
    # Budgets come from the configured format, not today's paper count: on
    # a thin day each paper keeps its depth and the episode is just shorter.
    budgets = segment_word_budgets(
        config.target_episode_minutes,
        config.speaking_wpm,
        config.max_detailed_papers,
        config.max_papers_total - config.max_detailed_papers,
    )

    script = _generate_script_via_llm(detailed, brief, config, generated_at, budgets)
    if script is None:
        # Deliberately not falling back to the mechanically-templated script
        # here - it produces an episode nobody wants to listen to, and
        # letting the pipeline "succeed" anyway just means a bad episode
        # gets committed and published silently. Raising instead fails the
        # whole run loudly (the GH Actions job goes red, no out/<date> dir
        # gets written, so publish_site's own fallback keeps serving the
        # last good episode rather than a broken/degraded one) - see
        # call_chat_completion's own logging for the specific underlying
        # HTTP/JSON reason this failed.
        raise SystemExit("Script-writing LLM call failed - see the [neuronews] log above for why. Not falling back to the template script.")
    return script


# Spoken before each paper's own text, added in code (title, venue,
# authors) - not written by the LLM, but part of the episode's length.
LEAD_IN_WORDS = 25
# The intro is a lineup of today's papers: a little for the opener, a
# clause per in-depth paper, one more for the quick mentions together.
INTRO_BASE_WORDS = 10
INTRO_WORDS_PER_PAPER = 14
OUTRO_WORDS = 25
BRIEF_WORDS = 70
MIN_DETAILED_WORDS = 220


def segment_word_budgets(target_minutes: int, wpm: int, n_detailed: int, n_brief: int) -> Dict[str, object]:
    """Word targets for an episode of target_minutes with n_detailed
    in-depth papers and n_brief quick mentions. Lead-ins and the pauses
    between segments come off the top; the rest goes to the in-depth
    papers, the top-ranked one getting the most room (tapering to 70% for
    the last)."""
    wpm = max(wpm, 60)
    target_total = max(target_minutes, 1) * wpm
    brief_each = BRIEF_WORDS if n_brief else 0
    segment_count = n_detailed + n_brief + 2
    pause_words = int(segment_count * SILENCE_GAP_SECONDS * wpm / 60)
    intro_words = INTRO_BASE_WORDS + INTRO_WORDS_PER_PAPER * (n_detailed + (1 if n_brief else 0))
    fixed = intro_words + OUTRO_WORDS + LEAD_IN_WORDS * (n_detailed + n_brief) + brief_each * n_brief + pause_words
    remaining = max(target_total - fixed, n_detailed * MIN_DETAILED_WORDS)

    weights = [1.0 - 0.3 * index / max(n_detailed - 1, 1) for index in range(n_detailed)]
    weight_sum = sum(weights) or 1.0
    detailed_budgets = [max(int(remaining * (weight / weight_sum)), MIN_DETAILED_WORDS) for weight in weights]

    return {
        "intro": intro_words,
        "outro": OUTRO_WORDS,
        "brief_each": brief_each,
        "detailed": detailed_budgets,
        "target_total": target_total,
        # Above target_total only when the papers asked for don't fit in it
        # (each in-depth paper gets at least MIN_DETAILED_WORDS).
        "planned_total": fixed + sum(detailed_budgets),
    }


def _generate_script_via_llm(
    detailed: List[RankedPaper],
    brief: List[RankedPaper],
    config: AppConfig,
    generated_at: datetime,
    budgets: Dict[str, object],
) -> Optional[EpisodeScript]:
    api_key = config.openai_api_key or os.getenv("OPENAI_API_KEY")
    if not api_key:
        print("[neuronews] No OPENAI_API_KEY configured, so no script can be written.", file=sys.stderr)
        return None
    if not (detailed or brief):
        return None
    llm = _ScriptWriter(
        base_url=(config.openai_base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/"),
        api_key=api_key,
        model=config.summary_model or os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
    )

    # One call per in-depth paper. Asked for the whole episode as one JSON
    # response, the free models wrote under half the target length, each
    # part a single run-on sentence (Oct 2026); one paper at a time, as
    # plain prose, they write for the ear.
    avoid = _avoid_rule(recent_sentence_openings(Path(config.output_dir), before=generated_at.astimezone(timezone.utc).date().isoformat()))
    detailed_texts = []
    for index, item in enumerate(detailed, start=1):
        text = _write_detailed_segment(llm, item, budgets["detailed"][index - 1], config, avoid)
        if text is None:
            return None
        detailed_texts.append(text)
    frame = _write_frame(llm, detailed, brief, budgets, config, generated_at.astimezone(timezone.utc).date().isoformat(), avoid)
    if frame is None:
        return None
    intro_text, brief_texts, outro_text = frame

    segments: List[VoiceSegment] = [VoiceSegment(role="host", kind="intro", text=intro_text)]
    voice_cycle = ["voice_a", "voice_b"]
    for position, (item, text) in enumerate(zip(detailed, detailed_texts), start=1):
        segments.append(VoiceSegment(
            role=voice_cycle[(position - 1) % 2], kind="detailed", text=f"{_paper_lead_in(item.paper)} {text}", paper_index=position,
        ))
    for position, item in enumerate(brief, start=len(detailed) + 1):
        segments.append(VoiceSegment(role="host", kind="brief", text=f"{_paper_lead_in(item.paper)} {brief_texts[position]}", paper_index=position))
    segments.append(VoiceSegment(role="host", kind="outro", text=outro_text))
    return EpisodeScript(segments=segments, transcript_text=_render_transcript_text(segments))


@dataclass(frozen=True)
class _ScriptWriter:
    base_url: str
    api_key: str
    model: str
    def complete(self, prompt: str, max_tokens: int, expect_json: bool) -> Optional[str]:
        system = "You write accurate, naturalistic spoken science-journalism scripts. " + (
            "Return valid JSON exactly as asked." if expect_json else "Reply with the narration only, as plain text - no JSON, no labels."
        )
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "temperature": 0.45,
            "max_tokens": max_tokens,
        }
        # Generous: a long segment from a full-text prompt takes the free
        # models a few minutes.
        return call_chat_completion(
            self.base_url, self.api_key, payload, log_label="Script-writing", expect_json=expect_json, timeout_seconds=600
        )


_SPOKEN_STYLE = """- Write for the ear. Short, complete sentences - mostly 10 to 25 words, one idea each, with real full stops. Never chain clauses together with commas or "and" into one long sentence; start a new sentence instead ("They then...", "Next...", "This meant that...").
- Statistics in words, not numbers: never read out p-values, test statistics, degrees of freedom or confidence intervals. Say whether an effect was statistically significant - "highly significant", "significant", "a trend", or "not significant" - and give its size in plain terms ("about twice as large", "a correlation of around 0.4"). Round other numbers sensibly.
- Write units and symbols the way they are spoken: "50 milliseconds", "250 hertz", "about 5 percent", "less than" - never "ms", "Hz", "%", "~" or "<". Say terms in full rather than as abbreviations in brackets ("the area under the curve", not "AUC"), unless the abbreviation is what researchers say out loud (EEG, MEG, fMRI).
- Don't mention how the paper reached the reading list, or any website or page it came from - only the science.
- No stock phrases or set-piece sentences ("The open question is", "The gap is clear", "Confidence should be tempered", "It remains to be seen"): say the specific thing directly, in words that fit this paper.
- Plain text only: no markdown, headings, labels or bullet points."""


def _write_detailed_segment(
    llm: _ScriptWriter, item: RankedPaper, word_budget: int, config: AppConfig, avoid: str = ""
) -> Optional[str]:
    paper = item.paper
    split = _split_detailed_budget(word_budget)
    source_chars = min(max(word_budget * 30, MIN_DETAILED_SOURCE_CHARS), MAX_STORED_CHARS)
    prompt = f"""You are writing one segment of "{config.podcast_title}", a daily science podcast delivered by a science journalist. The listener is a researcher in the field: they want the substance - what exactly was done and found, and how far to trust it - not a press-release summary. This segment covers one paper in depth, in about {word_budget} words of spoken narration.

The paper's title, venue and authors are read out just before your text - don't repeat them. Start straight in on the substance.

Cover, in this order, as one continuous piece of narration:
1. The problem that motivates the work: what wasn't known, and why it matters - specific to this paper. (about {split['question']} words)
2. What the authors actually did, step by step: the participants or data, how they were recorded or acquired, the analysis approach, and how they validated or compared it. Concrete details, not "they used a method". (about {split['methods']} words)
3. What they found, step by step: the specific outcomes, comparisons and effect sizes the paper reports. (about {split['results']} words)
4. A critical read: what would make you more or less confident in the claim - sample size, controls, confounds, how the analysis could mislead - the authors' own stated limitations, and what is still unresolved. (about {split['discussion']} words)

Rules:
- Base every claim strictly on the paper's text below. Never state a number, statistic or claim it doesn't contain. The full text is condensed ("[…]" marks left-out passages) and its tables weren't included, so a number that only appears in a table isn't available - don't guess it.
- About {word_budget} words is the target. With the full paper in front of you there is normally plenty to say: get there by going deeper into the paper's actual content, never by padding - no restating, no generic sentences like "this has important implications" or "further research is needed". If the paper genuinely can't support the target, write less.
{_SPOKEN_STYLE}{avoid}

PAPER
Title: {paper_title(paper)}
Authors: {_author_line(paper.authors)}
Venue: {paper_venue(paper) or "unknown"}
{_source_text_for_prompt(paper, source_chars)}
"""
    # ~1.4 tokens a word; the rest is headroom so a long answer isn't cut off.
    max_tokens = min(max(2048, word_budget * 3), 16384)
    best = ""
    for attempt in (1, 2):
        content = llm.complete(prompt, max_tokens, expect_json=False)
        if content is None:
            # call_chat_completion already logged the HTTP/network reason.
            return None
        text = _clean_narration(_unwrap_json_reply(content))
        if len(text.split()) > len(best.split()):
            best = text
        # Far too short means a bad sample (it happens), not a thin paper.
        if len(best.split()) >= 0.4 * word_budget:
            break
        print(f"[neuronews] Script-writing: the segment for '{paper.title[:60]}' came back at {len(text.split())} of ~{word_budget} words; retrying once.", file=sys.stderr)
    if not best:
        print(f"[neuronews] Script-writing: no usable text for '{paper.title[:60]}'.", file=sys.stderr)
        return None
    return _truncate_to_words(best, word_budget)


def _write_frame(
    llm: _ScriptWriter,
    detailed: List[RankedPaper],
    brief: List[RankedPaper],
    budgets: Dict[str, object],
    config: AppConfig,
    episode_date: str,
    avoid: str = "",
) -> Optional[Tuple[str, Dict[int, str], str]]:
    """Intro, the quick mentions, and the sign-off, in one small JSON call."""
    brief_briefing = "\n\n".join(
        _paper_briefing(index, item, budgets["brief_each"]) for index, item in enumerate(brief, start=len(detailed) + 1)
    )
    lineup = "\n".join(
        f"[{index}] {paper_title(item.paper)} - {_one_line(item.paper.abstract or item.paper.full_text)}" for index, item in enumerate(detailed, start=1)
    )
    # Without quick mentions the prompt doesn't mention them at all: told
    # about them, the model announced "a few quick mentions" that never came.
    if brief:
        what = "a short intro, quick mentions of a few papers, and a sign-off"
        brief_shape = f'\n  "brief": [{{"index": {len(detailed) + 1}, "text": "string, about {budgets["brief_each"]} words"}}, ...],'
        brief_lineup = f", then that {len(brief)} quick mentions follow"
        brief_rule = (
            '- "brief" has one entry per quick-mention paper below, by its index: a short, punchy signpost - what they did, the main finding, '
            "and why it's worth a look - no blow-by-blow of methods or results. Its title, venue and authors are read out just before your text, "
            "so don't repeat them. Base it strictly on the paper's text; never state a number it doesn't contain.\n"
        )
        brief_section = f"\n\nQUICK-MENTION PAPERS:\n{brief_briefing}"
    else:
        what = "a short intro and a sign-off"
        brief_shape = brief_section = ""
        brief_lineup = ". These are the only papers today - say nothing about any other papers or mentions"
        brief_rule = ""
    prompt = f"""You are writing the frame of "{config.podcast_title}", a daily science podcast for {episode_date}, delivered by a science journalist: {what}. The in-depth segments in between are written separately.

Return ONLY a single JSON object with this exact shape:
{{
  "intro": "string, about {budgets['intro']} words",{brief_shape}
  "outro": "string, about {budgets['outro']} words"
}}

- "intro" tells the listener what's in today's episode, in the order they'll hear it: how many papers there are in depth, then one short sentence per in-depth paper saying in plain words what it asks or finds (not its title){brief_lineup}. Shaped like "Four papers in depth today. First, whether slow fMRI fluctuations track intracranial EEG. Then, how ...". No greeting, no "welcome", no "here's what's new", no hype.
- "outro" is one short, plain sign-off sentence, not a thematic wrap-up.
{brief_rule}{_SPOKEN_STYLE}{avoid}

IN-DEPTH PAPERS (for the intro):
{lineup}{brief_section}
"""
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        content = llm.complete(prompt, max_tokens=4096, expect_json=True)
        if content is None:
            return None
        parsed = parse_json_object(content, log_label="Script-writing")
        if parsed is None:
            continue
        try:
            intro = _truncate_to_words(_clean_narration(str(parsed["intro"])), budgets["intro"])
            outro = _truncate_to_words(_clean_narration(str(parsed["outro"])), budgets["outro"])
            texts = {int(entry["index"]): _clean_narration(str(entry["text"])) for entry in parsed.get("brief", [])}
            brief_texts = {}
            for position in range(len(detailed) + 1, len(detailed) + len(brief) + 1):
                if not texts.get(position):
                    raise KeyError(f"missing brief text for paper {position}")
                brief_texts[position] = _truncate_to_words(texts[position], budgets["brief_each"])
            if not intro or not outro:
                raise ValueError("empty intro or outro")
            return intro, brief_texts, outro
        except (KeyError, TypeError, ValueError) as exc:
            # A malformed sample, not a problem with the prompt - the same
            # request regularly succeeds on a fresh completion.
            keys = list(parsed.keys()) if isinstance(parsed, dict) else type(parsed)
            print(f"[neuronews] Script-writing frame didn't match the expected shape ({exc!r}), attempt {attempt}/{max_attempts}. Parsed keys: {keys}", file=sys.stderr)
    return None


def _one_line(text: str, limit: int = 300) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def _unwrap_json_reply(text: str) -> str:
    """The narration from a reply that came back as JSON anyway - some
    models wrap plain-prose answers in {"script": "..."} (seen Oct 2026)."""
    stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    if not stripped.startswith("{"):
        return text
    try:
        parsed = json.loads(stripped)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        strings = [value for value in parsed.values() if isinstance(value, str)]
        return max(strings, key=len) if strings else text
    # Cut off or otherwise invalid: take the first string value's contents.
    match = re.match(r'\{\s*"[^"]*"\s*:\s*"(.*)', stripped, flags=re.DOTALL)
    if not match:
        return text
    body = re.sub(r'"\s*}?\s*$', "", match.group(1))
    return body.replace("\\n", "\n").replace('\\"', '"')


def recent_sentence_openings(output_dir: Path, before: str, episodes: int = 7, min_episodes: int = 3) -> List[str]:
    """Sentence openings (three or four words) that turned up in at least
    min_episodes of the last few episodes' transcripts - the stock phrases
    the script writer keeps falling back on."""
    transcripts = sorted(
        (path for path in output_dir.glob("*/transcript.txt") if path.parent.name < before),
        key=lambda path: path.parent.name,
    )[-episodes:]
    seen = defaultdict(set)
    for path in transcripts:
        for sentence in re.split(r"(?<=[.!?])\s+", path.read_text(encoding="utf-8")):
            words = re.findall(r"[A-Za-z][A-Za-z'-]*", sentence)
            for size in (3, 4):
                if len(words) > size:
                    seen[" ".join(words[:size]).lower()].add(path.parent.name)
    frequent = [phrase for phrase, days in seen.items() if len(days) >= min_episodes]
    # "the open question is" makes "the open question" redundant.
    return sorted(phrase for phrase in frequent if not any(other != phrase and other.startswith(phrase + " ") for other in frequent))


def _avoid_rule(openings: List[str]) -> str:
    if not openings:
        return ""
    quoted = ", ".join(f'"{phrase[0].upper() + phrase[1:]}"' for phrase in openings)
    return f"\n- Recent episodes kept starting sentences the same way. Don't start any sentence with: {quoted}."


def _clean_narration(text: str) -> str:
    """Spoken text from a model's reply: no reasoning block, markdown or
    list markers, paragraphs joined into one segment."""
    text = re.sub(r"<think>.*?</think>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:#+\s*|[-*•]\s+|\d+[.)]\s+)", "", line)
        lines.append(line.replace("**", "").replace("__", ""))
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


# Characters of full text per in-depth paper: about 30 source characters
# (~5 words) per word of narration, within bounds.
MIN_DETAILED_SOURCE_CHARS = 12_000
BRIEF_SOURCE_CHARS = 2_500


def _source_text_for_prompt(paper, max_chars: int) -> str:
    """The abstract, then the full text condensed to max_chars (see
    fulltext.excerpt - it keeps a share of every section, results most)."""
    parts = []
    if (paper.abstract or "").strip():
        parts.append(f"ABSTRACT: {paper.abstract.strip()}")
    parts.append(f"FULL TEXT:\n{excerpt(paper.full_text, max_chars)}")
    return "\n".join(parts)


def _paper_briefing(index: int, item: RankedPaper, word_budget: int) -> str:
    paper = item.paper
    authors = _author_line(paper.authors)
    venue = paper_venue(paper) or "unknown"
    return (
        f"[{index}] target ~{word_budget} words\n"
        f"Title: {paper_title(paper)}\n"
        f"Authors: {authors}\n"
        f"Venue: {venue}\n"
        f"{_source_text_for_prompt(paper, BRIEF_SOURCE_CHARS)}"
    )


def _split_detailed_budget(total: int) -> Dict[str, int]:
    return {
        "question": max(int(total * 0.10), 30),
        "methods": max(int(total * 0.38), 90),
        "results": max(int(total * 0.36), 90),
        "discussion": max(int(total * 0.16), 30),
    }


def _render_transcript_text(segments: List[VoiceSegment]) -> str:
    return ("\n\n".join(segment.text for segment in segments)).strip() + "\n"


def build_chapters(script: EpisodeScript, wpm: int = 130, segment_starts: Optional[List[float]] = None) -> List[EpisodeChapter]:
    """Chapter marks at each paper. segment_starts are the measured starts of
    each segment in the audio (audio.py); without them they're estimated from
    word counts, which drifted ~20 s by the second paper."""
    chapters = [EpisodeChapter(chapter_id="intro", index=0, title="Intro", start_offset_seconds=0, paper_identifier=None, paper_title="Intro", paper_url="")]
    cumulative_seconds = 0.0
    for position, segment in enumerate(script.segments):
        segment_seconds = (len(segment.text.split()) / max(wpm, 1)) * 60.0 + SILENCE_GAP_SECONDS
        cumulative_seconds += segment_seconds
        if segment.kind not in ("detailed", "brief") or segment.paper_index is None:
            continue
        if segment_starts is not None and position < len(segment_starts):
            start = segment_starts[position]
        else:
            start = cumulative_seconds - segment_seconds
        chapters.append(
            EpisodeChapter(
                chapter_id=f"paper-{segment.paper_index}",
                index=segment.paper_index,
                title=f"Paper {segment.paper_index}",
                # Rounded down: landing a moment early beats clipping the title.
                start_offset_seconds=int(start),
                paper_identifier=None,
                paper_title="",
                paper_url="",
            )
        )
    return chapters


def attach_chapter_paper_info(chapters: List[EpisodeChapter], ranked_papers: List[RankedPaper]) -> List[EpisodeChapter]:
    by_index = {index: item for index, item in enumerate(ranked_papers, start=1)}
    updated: List[EpisodeChapter] = []
    for chapter in chapters:
        if chapter.chapter_id == "intro" or not chapter.chapter_id.startswith("paper-"):
            updated.append(chapter)
            continue
        paper_index = int(chapter.chapter_id.split("-")[1])
        item = by_index.get(paper_index)
        if item is None:
            updated.append(chapter)
            continue
        updated.append(
            EpisodeChapter(
                chapter_id=chapter.chapter_id,
                index=chapter.index,
                title=f"Paper {paper_index}: {item.paper.title[:80]}",
                start_offset_seconds=chapter.start_offset_seconds,
                paper_identifier=item.paper.identifier or item.paper.doi or item.paper.url,
                paper_title=item.paper.title,
                paper_url=item.paper.url,
            )
        )
    return updated


# ---------------------------------------------------------------------------
# Shared text helpers
# ---------------------------------------------------------------------------

def _author_line(authors: List[str]) -> str:
    if not authors:
        return "Unknown authors"
    first_author = authors[0]
    return f"{first_author} et al." if len(authors) > 1 else first_author


# Where a paper came from that is also a fair "published in": the sources
# papers are fetched from. Reading-list papers carry how they were saved
# instead ("mobile-bookmarklet", "firefox-extension") - never a venue.
_NAMED_SOURCES = {"arXiv", "PubMed", "PubMed Central", "bioRxiv", "medRxiv"}


def paper_title(paper) -> str:
    """The title without a browser page's site suffix ("... | Nature
    Neuroscience", "... - ScienceDirect") or PubMed's final full stop."""
    return _title_without_site(paper.title).rstrip(" .")


def paper_venue(paper) -> Optional[str]:
    if paper.venue:
        # "Neurotherapeutics : the journal of the American Society for ..." -> "Neurotherapeutics"
        return re.split(r"\s*:\s+", paper.venue, maxsplit=1)[0].strip() or paper.venue
    # A page title saved from the browser often names the journal.
    _, separator, site = paper.title.rpartition(" | ")
    if separator and 1 <= len(site.split()) <= 6:
        return site.strip()
    return paper.source if paper.source in _NAMED_SOURCES else None


def _paper_lead_in(paper) -> str:
    """Deterministic, always-consistent opening line for every paper segment:
    title, venue, then first and corresponding author(s) - or, where nobody
    is marked corresponding, the last (senior) author. Built in code rather
    than left to the LLM so it's identical in form every time."""
    venue = paper_venue(paper)
    venue_clause = f", published in {venue}" if venue else ""
    people = _people_sentence(list(paper.authors), list(getattr(paper, "corresponding_authors", []) or []))
    return f"{paper_title(paper)}{venue_clause}." + (f" {people}" if people else "")


def _people_sentence(authors: List[str], corresponding: List[str]) -> str:
    if not authors:
        return ""
    first = authors[0]
    if len(authors) == 1:
        return f"By {first}."
    same = lambda a, b: a.split()[-1].lower() == b.split()[-1].lower()
    if corresponding:
        named = corresponding[:3]
        if len(named) == 1 and same(named[0], first):
            return f"First and corresponding author: {first}."
        label = "corresponding author" if len(named) == 1 else "corresponding authors"
        names = named[0] if len(named) == 1 else ", ".join(named[:-1]) + " and " + named[-1]
        return f"First author: {first}; {label}: {names}."
    return f"First author: {first}; senior author: {authors[-1]}."


def _summarize_methods(abstract: str) -> str:
    sentences = _split_sentences(abstract)
    for sentence in sentences:
        lowered = sentence.lower()
        if any(keyword in lowered for keyword in ["using", "based on", "dataset", "cohort", "study", "developed", "evaluated", "we analyzed", "we investigated", "we examined"]):
            return sentence.strip()
    return sentences[0].strip() if sentences else abstract[:260].strip()


def _summarize_findings(abstract: str) -> str:
    sentences = _split_sentences(abstract)
    preferred = []
    for sentence in sentences:
        lowered = sentence.lower()
        if any(keyword in lowered for keyword in ["found", "showed", "revealed", "demonstrated", "resulted", "improved", "achieved", "associated", "predicted"]):
            preferred.append(sentence.strip())
    if preferred:
        return " ".join(preferred[:2])
    return sentences[-1].strip() if sentences else abstract[:260].strip()


def _summarize_relevance(abstract: str, keywords: List[str]) -> str:
    """Which of your keywords the paper matched - all a digest built
    without the LLM can honestly say about why it's here."""
    lowered = abstract.lower()
    matched = [keyword for keyword in keywords if keyword.lower() in lowered]
    return f"Matches your keywords: {', '.join(matched)}." if matched else "Picked for your research profile."


def _assess_convincingness(abstract: str) -> str:
    lowered = abstract.lower()
    strong_cues = ["external validation", "multicenter", "leave-one-subject-out", "held-out", "independent validation", "cross-validation", "prospective", "open dataset"]
    weak_cues = ["preliminary", "pilot", "small sample", "exploratory", "single center", "retrospective"]
    strong = sum(1 for cue in strong_cues if cue in lowered)
    weak = sum(1 for cue in weak_cues if cue in lowered)
    if strong > weak:
        return "Fairly convincing on the face of it: the abstract mentions validation and/or held-out testing, but I would still want to check leakage control, sample size, and whether the result generalizes across datasets or participants."
    if weak > strong:
        return "Promising but tentative: the abstract sounds exploratory, so I would treat the conclusion as provisional until I see validation, leakage control, and an independent dataset."
    return "Moderately convincing: the abstract gives enough to suggest a real effect, but I would still look for replication, proper controls, and a clean test set before believing the strongest claims."


def _split_sentences(text: str) -> List[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [part.strip() for part in parts if part.strip()]


def _truncate_to_words(text: str, budget: int, overrun_factor: float = 1.3) -> str:
    words = text.split()
    if len(words) <= budget * overrun_factor:
        return text.strip()
    ceiling = int(budget * overrun_factor)
    sentences = _split_sentences(text)
    kept: List[str] = []
    word_count = 0
    for sentence in sentences:
        sentence_words = len(sentence.split())
        if kept and word_count + sentence_words > ceiling:
            break
        kept.append(sentence)
        word_count += sentence_words
    if not kept:
        return " ".join(words[:ceiling]).strip() + "."
    return " ".join(kept).strip()


def maybe_generate_llm_summary(summary_markdown: str, transcript: str) -> str:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return summary_markdown
    base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    prompt = (
        "You are a careful research editor. Summarize the following papers for a daily half-hour podcast. "
        "Return concise markdown with a short executive summary, 5 to 8 key takeaways, and a brief note on limitations.\n\n"
        f"PAPERS:\n{summary_markdown}\n\nSCRIPT DRAFT:\n{transcript}"
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You write accurate scientific summaries."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.3,
        "max_tokens": 1500,
    }
    # This call always follows right after the (much larger) script-writing
    # call in the same run, sharing whatever per-minute token budget the
    # provider gives - call_chat_completion's retry-on-429 (using the
    # provider's own suggested wait) handles that collision instead of just
    # giving up immediately.
    content = call_chat_completion(base_url, api_key, payload, log_label="Digest-summary", expect_json=False)
    if content is None:
        return summary_markdown
    return content.strip() + "\n"
