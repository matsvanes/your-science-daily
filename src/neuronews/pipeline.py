from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Tuple

from .archive import already_aired_keys, ranked_paper_from_json
from .audio import generate_tts_audio
from .curation import (
    CurationItem,
    add_paper_to_curation,
    build_curation_profile,
    curation_item_to_paper,
    find_existing_item,
    load_curation,
    paper_dedupe_key,
    paper_identifying_values,
    save_curation,
    update_curation_item,
)
from .config import AppConfig
from .fulltext import FullTextFinder
from .holiday import is_holiday_mode
from .interest_profile import InterestMatcher, load_interest_profile, protected_terms
from .models import Digest, Paper, RankedPaper
from .preferences import PreferenceModel, collect_rated_papers
from .relevance import balance_preprints, balanced_pool, llm_filter_and_rank, rank_papers
from .rss import EpisodeFeedEntry, build_rss_feed
from .sources import fetch_profile_papers, fetch_recent_papers
from .summarize import (
    attach_chapter_paper_info,
    build_chapters,
    build_episode_script,
    build_shownotes_html,
    build_summary_markdown,
    maybe_generate_llm_summary,
)


def run_pipeline(config: AppConfig) -> Dict[str, Path]:
    if is_holiday_mode(config.data_dir):
        # Deliberately returns an empty result rather than raising - this is
        # an expected, intentional no-op (toggled from the dashboard), not a
        # failure, and daily.yml's later steps (commit, publish-site) need to
        # keep working normally on a day nothing was generated.
        print("[neuronews] Holiday mode is on - skipping today's run.")
        return {}
    config.output_dir.mkdir(parents=True, exist_ok=True)
    run_dir = config.output_dir / datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if (run_dir / "digest.json").exists():
        # Re-running `neuronews run` on a day that already has an episode would
        # silently re-fetch and consume today's "tomorrow"-tagged curation
        # items into a from-scratch redo of that day, discarding the original
        # selection - happened once from manually re-triggering daily.yml to
        # recover from an unrelated push failure. Rebuilding an existing day on
        # purpose should go through `regenerate --date`, which reuses the
        # already-selected papers instead of re-fetching/re-consuming.
        # A quiet no-op rather than an error: GitHub starts the 04:00
        # schedule hours late, so a day's episode is sometimes made by hand
        # first and the scheduled run then finds it - that's not a failure.
        print(
            f"[neuronews] Today's episode already exists ({run_dir / 'digest.json'}) - nothing to do. "
            f"To rebuild it from its existing papers: neuronews regenerate --date {run_dir.name}"
        )
        return {}

    # No fresh fetch here by design: every paper that airs must have gone
    # through the previous afternoon's `generate_tomorrow_preview` staging
    # (or been added manually before then), so there's always a full overnight
    # window in the dashboard to review, re-tag, remove, or attach full text
    # before it's ever narrated. This run only ever consumes the "tomorrow"
    # pool as it stands - if that pool is thin (e.g. the preview run failed),
    # the episode is just shorter that day rather than silently backfilling
    # with same-morning, unreviewed content.
    curation_items = load_curation(config.data_dir)
    # Papers tagged 'tomorrow' after the preview ran get their full text now,
    # if it's openly available.
    curation_items = _fetch_missing_full_text(config.data_dir, curation_items, FullTextFinder())
    ranked, consumed_ids = _trusted_papers_from_curation(curation_items, config)
    if not ranked:
        raise SystemExit(
            "No paper tagged 'tomorrow' has full text, so there's nothing to narrate today. "
            "Papers without full text are never narrated - capture it with the Firefox extension, or tag other papers."
        )
    run_dir.mkdir(parents=True, exist_ok=True)

    if consumed_ids:
        remaining_items = [item for item in curation_items if item.id not in consumed_ids]
        save_curation(config.data_dir, remaining_items)

    return _build_and_write_episode(ranked, config, run_dir)


def regenerate_episode(config: AppConfig, date: str) -> Dict[str, Path]:
    """Rebuild the script/audio/chapters/feed for an existing dated archive
    from its already-selected papers, without refetching or re-ranking - e.g.
    to redo a day that ran without a working LLM key, or to pick up the
    current word-budget/prompt tuning. Overwrites that date's files in place;
    doesn't touch the reading-list pool or today's run at all.

    Every dated archive with a digest.json gets its own permanent feed entry
    (see site.py / publish_site), so regenerating an old date just updates
    that date's own item in place - no separate "archival slot" bookkeeping
    needed."""
    run_dir = config.output_dir / date
    digest_path = run_dir / "digest.json"
    if not digest_path.exists():
        available = sorted(p.name for p in config.output_dir.glob("*") if (p / "digest.json").exists())
        hint = f" Dates with an archive: {', '.join(available)}." if available else " No dated archives exist yet at all."
        raise SystemExit(f"No archive found for {date} (looked in {digest_path}).{hint}")
    digest_data = json.loads(digest_path.read_text(encoding="utf-8"))
    ranked = [ranked_paper_from_json(item) for item in digest_data["ranked_papers"]]
    # Episodes from before full text was fetched automatically were narrated
    # from abstracts - fetch whatever is openly available now. If a paper
    # still has none, build_episode_script refuses to narrate it.
    ranked = _with_full_text(ranked[: config.max_papers_total], FullTextFinder()) + ranked[config.max_papers_total :]
    return _build_and_write_episode(ranked, config, run_dir)


def _build_and_write_episode(ranked: List[RankedPaper], config: AppConfig, run_dir: Path) -> Dict[str, Path]:
    ranked = _with_people(ranked, config.max_papers_total)
    summary_markdown = build_summary_markdown(ranked, config.keywords)
    shownotes_html = build_shownotes_html(ranked, config.keywords)
    generated_at = datetime.now(timezone.utc)
    script = build_episode_script(ranked, config, generated_at=generated_at)
    transcript = script.transcript_text
    summary_markdown = maybe_generate_llm_summary(summary_markdown, transcript)

    digest_md = run_dir / "digest.md"
    shownotes_path = run_dir / "shownotes.html"
    digest_json = run_dir / "digest.json"
    transcript_path = run_dir / "transcript.txt"
    audio_path = run_dir / "podcast.mp3"
    feed_path = run_dir / "feed.xml"

    # Synthesize audio into a temp path *before* touching any of this run
    # dir's existing files - this is a `regenerate --date X` on an
    # already-aired episode, an all-providers TTS failure must not leave
    # this date worse off than before the attempt. Writing new text files
    # against old audio (or deleting old-but-good audio because a re-synth
    # attempt failed) would both leave a broken/mismatched episode behind,
    # which is worse than just failing loudly and leaving the previous good
    # episode completely untouched.
    tmp_audio_path = run_dir / ".podcast.mp3.tmp"
    segment_starts = generate_tts_audio(script.segments, config, tmp_audio_path)
    if segment_starts is None:
        if tmp_audio_path.exists():
            tmp_audio_path.unlink()
        raise SystemExit(
            f"TTS synthesis failed for every configured provider - leaving {run_dir} untouched rather than "
            "publishing a script with no (or stale, mismatched) audio."
        )
    # Chapters from where each paper actually starts in the audio.
    chapters = attach_chapter_paper_info(build_chapters(script, wpm=config.speaking_wpm, segment_starts=segment_starts), ranked)

    digest = Digest(
        generated_at=generated_at,
        keywords=config.keywords,
        ranked_papers=ranked,
        chapters=chapters,
        summary_markdown=summary_markdown,
        transcript=transcript,
    )

    digest_md.write_text(summary_markdown, encoding="utf-8")
    shownotes_path.write_text(shownotes_html, encoding="utf-8")
    transcript_path.write_text(transcript, encoding="utf-8")
    digest_json.write_text(_digest_to_json(digest), encoding="utf-8")
    chapters_path = run_dir / "chapters.json"
    chapters_path.write_text(_chapters_to_json(chapters), encoding="utf-8")
    tmp_audio_path.replace(audio_path)

    # This is just a local, single-item snapshot for this one directory - handy
    # for direct inspection, but not the authoritative published feed (that's
    # site.py's publish_site, which combines today's + any archival entry).
    build_rss_feed(
        entries=[
            EpisodeFeedEntry(
                title=f"{config.podcast_title} - {run_dir.name}",
                description_html=shownotes_html,
                audio_file=audio_path,
                episode_date=run_dir.name,
                guid=f"neuronews-{generated_at.strftime('%Y-%m-%dT%H%M%SZ')}",
                pub_date=generated_at,
                chapters=chapters,
            )
        ],
        title=config.podcast_title,
        author=config.podcast_author,
        description=config.podcast_description,
        output_path=feed_path,
        base_public_url=config.podcast_public_url or "",
        podcast_email=config.podcast_email or "",
        podcast_cover_art_url=config.podcast_cover_art_url or "",
    )

    return {
        "run_dir": run_dir,
        "digest_md": digest_md,
        "shownotes": shownotes_path,
        "digest_json": digest_json,
        "chapters": chapters_path,
        "transcript": transcript_path,
        "audio": audio_path,
        "feed": feed_path,
    }


# Extra LLM picks beyond the open slots, in case a paper's full text turns
# out not to be retrievable after all (an arXiv paper submitted as PDF only).
FULL_TEXT_SPARES = 5


def generate_tomorrow_preview(config: AppConfig) -> int:
    """Fetch, rank, and LLM-filter fresh candidates - plus give any eligible
    'this_week'/'general' pool items a fair shot at a slot too - and stage the
    winners as 'tomorrow' curation items. This is now the SOLE selection step
    for the next day's episode: the morning run (run_pipeline) no longer does
    its own fetch, so whatever is tagged 'tomorrow' by the time this returns
    is exactly what will air, giving you a full overnight window to review,
    re-tag or remove it via the dashboard/app before then.

    Only papers whose full text can be retrieved are candidates (arXiv,
    open-access PubMed Central, or already captured with the extension), and
    each one is staged with its full text. Tops up to max_papers_total
    counting only the 'tomorrow' items that have full text; never touches an
    item that's already 'tomorrow'. Returns how many items were newly staged
    or promoted to 'tomorrow'."""
    if is_holiday_mode(config.data_dir):
        print("[neuronews] Holiday mode is on - skipping tomorrow's preview staging.")
        return 0
    finder = FullTextFinder()
    # Your own 'tomorrow' picks first: fetch their full text if it's openly
    # available. Ones that still have none can't air, so they don't take up
    # a slot.
    existing_items = _fetch_missing_full_text(config.data_dir, load_curation(config.data_dir), finder)
    already_tomorrow = sum(1 for item in existing_items if item.urgency == "tomorrow" and item.full_text)
    remaining_slots = max(config.max_papers_total - already_tomorrow, 0)
    if remaining_slots == 0:
        return 0

    profile = load_interest_profile(config.data_dir, list(config.keywords))
    curation_profile = build_curation_profile(existing_items, generic_terms=profile.broad_terms + [profile.field_name])
    # This is now the one fetch of the day, so it can afford to look much
    # further back than "most recent 20" - a narrow research niche can go
    # several days between good matches, and a too-small fetch never even
    # gives papers from last week or last month a chance to be seen, let
    # alone chosen. rank_papers' recency bonus already tapers off over a
    # day/week/month, so a bigger net doesn't mean old papers crowd out new
    # ones - it just means a genuinely good week-old paper isn't invisible
    # on a slow news day. 300: about two weeks of open-access journal papers
    # matching the (broad) keywords, most of which the ranking drops.
    fetch_limit = max(config.max_results_per_source, 300)
    papers = fetch_recent_papers(
        config.keywords, max_results_per_source=fetch_limit, field_name=profile.field_name, openalex_fields=profile.openalex_fields
    )
    # Plus what your interest profile points at: new papers by researchers
    # you follow, in journals you follow, or citing your key papers.
    found_because: Dict[str, List[str]] = {}
    for paper, reason in fetch_profile_papers(profile, config.keywords):
        if paper.url not in found_because:
            found_because[paper.url] = []
            if all(existing.url != paper.url for existing in papers):
                papers.append(paper)
        if reason not in found_because[paper.url]:
            found_because[paper.url].append(reason)
    papers = _merge_duplicates(papers, found_because)
    if found_because:
        print(f"[neuronews] Interest profile: {len(found_because)} candidate(s) by researchers, in journals or citing papers you follow.", file=sys.stderr)
    interest = InterestMatcher(profile, found_because)

    # Never re-select something that's already actually aired - without this
    # the automatic fetch has no memory and can (and did) pick the same
    # paper again on a later day with nothing to stop it. Only applies here,
    # to the automatic path - manually adding a paper (extension, dashboard
    # quick-add) is always honored even if it aired before.
    aired_keys = already_aired_keys(config.output_dir)
    papers = [paper for paper in papers if not paper_identifying_values(paper) & aired_keys]

    # Your star ratings (aired papers + reading-list items) push candidates on
    # similar topics down or up - at the keyword stage and again on the LLM's
    # scores. Your core interests are left out of "similar", so rating down a
    # tDCS study that used connectivity doesn't penalize connectivity papers.
    preferences = PreferenceModel(
        collect_rated_papers(config.data_dir, config.output_dir, existing_items),
        corpus=[f"{paper.title} {paper.abstract}" for paper in papers],
        protected_terms=protected_terms(profile, list(config.keywords)),
    )

    candidate_pool_size = max(remaining_slots * 8, 80)
    candidates = rank_papers(
        papers, config.keywords, top_n=len(papers), preferences=preferences, curation_profile=curation_profile, interest=interest
    )
    # Preprints outnumber open-access published papers in a day's fetch, so
    # published ones get their share of the pool the screener sees.
    candidates = balanced_pool(candidates, candidate_pool_size, config.max_preprint_share)

    # "this_week"/"general" items previously only nudged ranking via
    # build_curation_profile's soft term-matching - they were never actually
    # eligible to be picked themselves, so they'd sit in the pool forever
    # until manually promoted. Let them compete for today's remaining slots
    # on equal footing with freshly fetched candidates (only ones with a
    # captured abstract - can't meaningfully judge a URL-only save).
    already_tomorrow_ids = {item.id for item in existing_items if item.urgency == "tomorrow"}
    pool_candidates, pool_item_ids = _pool_papers_from_curation(existing_items, exclude_ids=already_tomorrow_ids)
    pool_candidates = [item for item in pool_candidates if not paper_identifying_values(item.paper) & aired_keys]
    candidate_keys = {paper_dedupe_key(item.paper) for item in candidates}
    pool_candidates = [item for item in pool_candidates if paper_dedupe_key(item.paper) not in candidate_keys]

    finder.prefetch([item.paper for item in candidates + pool_candidates])
    before = len(candidates) + len(pool_candidates)
    candidates = [item for item in candidates if finder.available(item.paper)]
    pool_candidates = [item for item in pool_candidates if finder.available(item.paper)]
    print(f"[neuronews] {len(candidates) + len(pool_candidates)} of {before} candidates have retrievable full text.", file=sys.stderr)
    candidates = candidates + pool_candidates
    candidates.sort(key=lambda item: item.score, reverse=True)

    # With a preprint share, the screener's longer list leaves published
    # papers to fill the slots preprints may not.
    wanted = remaining_slots + FULL_TEXT_SPARES if config.max_preprint_share >= 1.0 else 3 * remaining_slots + FULL_TEXT_SPARES
    filtered = llm_filter_and_rank(candidates, config, top_n=wanted, preferences=preferences, interest=interest)
    chosen = filtered if filtered is not None else candidates[:wanted]
    chosen = balance_preprints(chosen, remaining_slots, config.max_preprint_share)

    added = 0
    unretrievable = []
    for ranked_item in chosen:
        if added >= remaining_slots:
            break
        paper = ranked_item.paper
        existing = find_existing_item(existing_items, paper)
        if existing is not None and existing.urgency == "tomorrow":
            continue
        full_text = (existing.full_text if existing is not None else "") or finder.fetch(paper)
        if not full_text:
            unretrievable.append(paper.title)
            continue
        if existing is not None:
            # A this_week/general pool item won a slot - promote it in place
            # rather than adding a second entry for the same paper.
            update_curation_item(config.data_dir, existing.id, urgency="tomorrow", full_text=full_text)
            added += 1
            continue
        # Shown on the reading list, so you can see why it was picked.
        reasons = interest.reasons(paper)
        note = f"Picked because it's {'; '.join(reasons)}." if reasons else ""
        new_item = add_paper_to_curation(
            config.data_dir, replace(paper, full_text=full_text), urgency="tomorrow", note=note, source="auto-preview"
        )
        existing_items.append(new_item)
        added += 1
    if unretrievable:
        print(
            f"[neuronews] Passed over {len(unretrievable)} pick(s) whose full text couldn't be retrieved: "
            + "; ".join(f"'{title[:70]}'" for title in unretrievable),
            file=sys.stderr,
        )
    if added < remaining_slots:
        print(f"[neuronews] Staged {added} of {remaining_slots} open slot(s) - not enough relevant papers with full text today.", file=sys.stderr)
    return added


def _merge_duplicates(papers: List[Paper], found_because: Dict[str, List[str]]) -> List[Paper]:
    """One copy of each paper where sources overlap (Europe PMC and OpenAlex
    both list a bioRxiv preprint; arXiv and Europe PMC an arXiv one), matched
    by DOI or title. The first copy stays - the keyword sources come first,
    and Europe PMC before OpenAlex, whose text is a rougher PDF parse - and
    takes over every reason the others were found for."""
    kept: List[Paper] = []
    first: Dict[str, Paper] = {}
    for paper in papers:
        values = {value for value in (_squashed_title(paper.title), (paper.doi or "").lower()) if value}
        original = next((first[value] for value in values if value in first), None)
        if original is None:
            kept.append(paper)
            first.update({value: paper for value in values})
            continue
        if original.url == paper.url:
            continue
        for reason in found_because.pop(paper.url, []):
            reasons = found_because.setdefault(original.url, [])
            if reason not in reasons:
                reasons.append(reason)
    return kept


def _squashed_title(title: str) -> str:
    squashed = re.sub(r"[^a-z0-9]", "", (title or "").lower())
    return squashed if len(squashed) >= 20 else ""


def _fetch_missing_full_text(data_dir: Path, items: List[CurationItem], finder: FullTextFinder) -> List[CurationItem]:
    """Fetch and save full text for 'tomorrow' items that don't have it yet
    (openly available ones - arXiv, PubMed Central open access). Returns the
    reading list as it now stands."""
    pending = [item for item in items if item.urgency == "tomorrow" and not item.full_text]
    if not pending:
        return items
    papers = {item.id: curation_item_to_paper(item, require_content=False) for item in pending}
    finder.prefetch(papers.values())
    fetched = 0
    for item in pending:
        full_text = finder.fetch(papers[item.id])
        if full_text:
            update_curation_item(data_dir, item.id, full_text=full_text)
            fetched += 1
    return load_curation(data_dir) if fetched else items


def _with_people(ranked: List[RankedPaper], narrated: int) -> List[RankedPaper]:
    """Authors and corresponding authors for the papers about to be read out
    - papers saved from the browser often have no author list at all."""
    finder = FullTextFinder()
    updated = []
    for position, item in enumerate(ranked):
        if position < narrated:
            try:
                people = finder.people(item.paper)
            except Exception as exc:  # a lead-in without names beats no episode
                print(f"[neuronews] Couldn't look up the authors of '{item.paper.title[:60]}': {exc!r}", file=sys.stderr)
            else:
                paper = replace(item.paper, authors=people.authors or item.paper.authors, corresponding_authors=people.corresponding)
                item = RankedPaper(paper=paper, score=item.score, matched_keywords=item.matched_keywords)
        updated.append(item)
    return updated


def _with_full_text(ranked: List[RankedPaper], finder: FullTextFinder) -> List[RankedPaper]:
    finder.prefetch([item.paper for item in ranked])
    updated = []
    for item in ranked:
        if not item.paper.full_text:
            full_text = finder.fetch(item.paper)
            if full_text:
                item = RankedPaper(paper=replace(item.paper, full_text=full_text), score=item.score, matched_keywords=item.matched_keywords)
        updated.append(item)
    return updated


def _trusted_papers_from_curation(curation_items: List[CurationItem], config: AppConfig) -> Tuple[List[RankedPaper], List[str]]:
    """Turn curated 'tomorrow' items into a trusted, human-approved basis for
    today's episode - only those with full text: a paper is never narrated
    from its abstract alone. Ones without stay in the reading list, still
    tagged 'tomorrow', until their full text is captured or they're
    re-tagged. In the order they were added - your own picks, then the
    preview's in its ranking order - so the first max_detailed_papers get
    the in-depth slots. Only returns up to max_papers_total; any excess
    'tomorrow' items are left in the pool for the next run. Returns the
    ranked papers plus the ids of the items actually used (for the caller
    to consume)."""
    tomorrow_items = [item for item in curation_items if item.urgency == "tomorrow"]
    for item in tomorrow_items:
        if not item.full_text:
            print(f"[neuronews] Not airing '{item.title[:80]}': no full text. Capture it with the Firefox extension to include it.", file=sys.stderr)
    trusted_items = sorted((item for item in tomorrow_items if item.full_text), key=lambda item: item.added_at or "")
    trusted_items = trusted_items[: config.max_papers_total]

    ranked: List[RankedPaper] = []
    consumed_ids: List[str] = []
    base_score = 100.0
    for index, item in enumerate(trusted_items):
        paper = curation_item_to_paper(item, require_content=False)
        ranked.append(RankedPaper(paper=paper, score=base_score - index, matched_keywords=["curated: tomorrow"]))
        consumed_ids.append(item.id)
    return ranked, consumed_ids


def _pool_papers_from_curation(curation_items: List[CurationItem], exclude_ids: set) -> Tuple[List[RankedPaper], Dict[str, str]]:
    """'this_week'/'general' items with a captured abstract, as extra
    candidates that get the same LLM relevance judgment as freshly fetched
    papers - not a trusted hard-include like 'tomorrow', just a fair shot at
    today's remaining slots. Score is a modest fixed baseline: the LLM path
    ignores it entirely (it re-scores everything itself), it only matters for
    the no-LLM fallback's plain truncation. Returns the candidates plus a
    dedupe-key -> CurationItem.id map so the caller can tell which pool items
    (if any) actually got used, to consume them from the reading list."""
    eligible = [
        item for item in curation_items
        if item.urgency in ("this_week", "general") and item.abstract and item.id not in exclude_ids
    ]
    ranked: List[RankedPaper] = []
    item_ids: Dict[str, str] = {}
    for item in eligible:
        paper = curation_item_to_paper(item)
        if paper is None:
            continue
        ranked.append(RankedPaper(paper=paper, score=4.0, matched_keywords=[f"curated: {item.urgency}"]))
        item_ids[paper_dedupe_key(paper)] = item.id
    return ranked, item_ids


def _digest_to_json(digest: Digest) -> str:
    payload = asdict(digest)
    payload["generated_at"] = digest.generated_at.isoformat()
    payload["ranked_papers"] = [
        {
            "score": item.score,
            "matched_keywords": item.matched_keywords,
            "paper": {
                **asdict(item.paper),
                "published_at": item.paper.published_at.isoformat(),
            },
        }
        for item in digest.ranked_papers
    ]
    payload["chapters"] = [asdict(chapter) for chapter in digest.chapters]
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _chapters_to_json(chapters) -> str:
    return json.dumps([
        {
            "chapter_id": chapter.chapter_id,
            "index": chapter.index,
            "title": chapter.title,
            "start_offset_seconds": chapter.start_offset_seconds,
            "paper_identifier": chapter.paper_identifier,
            "paper_title": chapter.paper_title,
            "paper_url": chapter.paper_url,
        }
        for chapter in chapters
    ], indent=2, ensure_ascii=False)
