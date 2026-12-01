from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import List

from .archive import chapter_from_json, ranked_paper_from_json
from .config import load_config
from .feedback import load_feedback, save_feedback, update_feedback_from_ratings
from .models import Paper, RankedPaper, EpisodeChapter
from .pipeline import generate_tomorrow_preview, regenerate_episode, run_pipeline
from .site import publish_site
from .web import serve_dashboard


def main() -> None:
    parser = argparse.ArgumentParser(prog="neuronews")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run the daily pipeline")
    run_parser.add_argument("--config", type=Path, default=None, help="Optional JSON config file")

    rate_parser = subparsers.add_parser("rate", help="Rate a chapter from a dated archive")
    rate_parser.add_argument("--config", type=Path, default=None, help="Optional JSON config file")
    rate_parser.add_argument("--date", required=True, help="Archive date in YYYY-MM-DD format")
    rate_parser.add_argument("--chapter", required=True, help="Chapter id like paper-1, or a 1-based chapter number")
    rate_parser.add_argument("--rating", required=True, type=float, help="Rating on a 1-5 scale")
    rate_parser.add_argument("--note", default="", help="Optional note")

    subparsers.add_parser("preview", help="Fetch and stage tomorrow's candidate papers into the 'tomorrow' curation pool")

    regenerate_parser = subparsers.add_parser("regenerate", help="Rebuild an existing dated episode's script/audio/feed from its already-selected papers, without refetching")
    regenerate_parser.add_argument("--config", type=Path, default=None, help="Optional JSON config file")
    regenerate_parser.add_argument("--date", required=True, help="Archive date in YYYY-MM-DD format")

    publish_parser = subparsers.add_parser("publish-site", help="Build the publishable site/ (today's episode + any archival revisit) for GitHub Pages")
    publish_parser.add_argument("--config", type=Path, default=None, help="Optional JSON config file")
    publish_parser.add_argument("--output", type=Path, default=Path("site"), help="Directory to write the site into (default: ./site)")

    serve_parser = subparsers.add_parser("serve", help="Run the Your Science Daily dashboard")
    serve_parser.add_argument("--config", type=Path, default=None, help="Optional JSON config file")
    serve_parser.add_argument("--host", default="127.0.0.1", help="Host to bind to")
    serve_parser.add_argument("--port", type=int, default=8765, help="Port to bind to")
    serve_parser.add_argument("--repo-root", type=Path, default=None, help="Git repo root to auto-sync data/ into (defaults to the current directory)")

    args = parser.parse_args()

    config = load_config(getattr(args, "config", None))

    if args.command == "run":
        result = run_pipeline(config)
        if not result:
            # Holiday mode, or today's episode already exists - see above.
            print("No new episode generated.")
            return
        print(f"Run directory: {result['run_dir']}")
        print(f"Digest: {result['digest_md']}")
        print(f"Transcript: {result['transcript']}")
        print(f"Chapters: {result['chapters']}")
        print(f"Feed: {result['feed']}")
        if result["audio"] and result["audio"].exists():
            print(f"Audio: {result['audio']}")
        else:
            print("Audio: not generated; set OPENAI_API_KEY to enable TTS")
        return

    if args.command == "preview":
        added = generate_tomorrow_preview(config)
        print(f"Added {added} new paper(s) to the 'tomorrow' pool")
        return

    if args.command == "regenerate":
        result = regenerate_episode(config, args.date)
        print(f"Regenerated: {result['run_dir']}")
        print(f"Transcript: {result['transcript']}")
        if result["audio"] and result["audio"].exists():
            print(f"Audio: {result['audio']}")
        else:
            print("Audio: not generated")
        return

    if args.command == "publish-site":
        feed_path = publish_site(config, args.output)
        print(f"Published site to: {args.output}")
        print(f"Feed: {feed_path}")
        return

    if args.command == "rate":
        _handle_rate_command(config.output_dir, config.data_dir, args.date, args.chapter, args.rating, args.note)
        print("Rating recorded")
        return

    if args.command == "serve":
        repo_root = args.repo_root or Path.cwd()
        serve_dashboard(config, repo_root, host=args.host, port=args.port)
        return

    raise SystemExit(1)


def _handle_rate_command(output_dir: Path, data_dir: Path, date: str, chapter_ref: str, rating: float, note: str) -> None:
    run_dir = output_dir / date
    digest_path = run_dir / "digest.json"
    chapters_path = run_dir / "chapters.json"
    if not digest_path.exists() or not chapters_path.exists():
        raise SystemExit(f"No archive found for {date}")

    digest_data = json.loads(digest_path.read_text(encoding="utf-8"))
    chapters_data = json.loads(chapters_path.read_text(encoding="utf-8"))
    chapters = [chapter_from_json(chapter) for chapter in chapters_data]
    ranked_papers = [ranked_paper_from_json(item) for item in digest_data["ranked_papers"]]

    chapter = _resolve_chapter(chapters, chapter_ref)
    paper = _resolve_ranked_paper(chapter, ranked_papers)

    feedback = load_feedback(data_dir)
    paper_key = paper.paper.identifier or paper.paper.doi or paper.paper.url or paper.paper.title
    feedback = update_feedback_from_ratings(feedback, {paper_key: rating})
    save_feedback(data_dir, feedback)

    rating_archive = run_dir / "ratings.json"
    rating_archive.write_text(json.dumps({
        "date": date,
        "chapter_id": chapter.chapter_id,
        "paper_key": paper_key,
        "rating": rating,
        "note": note,
    }, indent=2, ensure_ascii=False), encoding="utf-8")


def _resolve_chapter(chapters, chapter_ref: str) -> EpisodeChapter:
    if chapter_ref.isdigit():
        numeric = int(chapter_ref)
        paper_chapters = [chapter for chapter in chapters if chapter.chapter_id.startswith("paper-")]
        if numeric <= 0 or numeric > len(paper_chapters):
            raise SystemExit(f"Invalid chapter number: {chapter_ref}")
        return paper_chapters[numeric - 1]
    for chapter in chapters:
        if chapter.chapter_id == chapter_ref:
            return chapter
    raise SystemExit(f"Unknown chapter: {chapter_ref}")


def _resolve_ranked_paper(chapter: EpisodeChapter, ranked_papers: List[RankedPaper]) -> RankedPaper:
    candidate_keys = {chapter.paper_identifier, chapter.paper_url}
    for candidate in ranked_papers:
        paper_keys = {candidate.paper.identifier, candidate.paper.doi, candidate.paper.url}
        if candidate_keys & paper_keys - {None}:
            return candidate
    if chapter.chapter_id.startswith("paper-"):
        index = int(chapter.chapter_id.split("-")[1])
        if 1 <= index <= len(ranked_papers):
            return ranked_papers[index - 1]
    raise SystemExit(f"Could not resolve paper for chapter: {chapter.chapter_id}")


if __name__ == "__main__":
    main()
