from __future__ import annotations

import html
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .archive import chapter_from_json
from .config import AppConfig
from .rss import EpisodeFeedEntry, build_rss_feed

_COVER_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1400 1400" role="img" aria-labelledby="title desc">
  <title>{title} cover art</title>
  <desc>Abstract cover art for the {title} podcast.</desc>
  <defs>
    <linearGradient id="bg" x1="0" x2="1" y1="0" y2="1">
      <stop offset="0%" stop-color="#101827"/>
      <stop offset="55%" stop-color="#0f766e"/>
      <stop offset="100%" stop-color="#f59e0b"/>
    </linearGradient>
  </defs>
  <rect width="1400" height="1400" fill="url(#bg)"/>
  <circle cx="460" cy="430" r="210" fill="rgba(255,255,255,0.12)"/>
  <circle cx="955" cy="880" r="280" fill="rgba(255,255,255,0.10)"/>
  <text x="100" y="420" font-family="Arial, Helvetica, sans-serif" font-size="150" font-weight="700" fill="#ffffff">{line1}</text>
  <text x="100" y="580" font-family="Arial, Helvetica, sans-serif" font-size="128" font-weight="700" fill="#ffffff">{line2}</text>
  <text x="100" y="760" font-family="Arial, Helvetica, sans-serif" font-size="52" fill="#ffffff">A daily research briefing</text>
</svg>
"""

def cover_svg(title: str) -> str:
    """The stand-in cover when there's no assets/cover.png: the podcast's
    name on a gradient, its last word on a second line."""
    words = title.split() or ["Podcast"]
    line1, line2 = (" ".join(words[:-1]), words[-1]) if len(words) > 1 else (words[0], "")
    escape = lambda text: html.escape(text, quote=True)
    return _COVER_SVG.format(title=escape(title), line1=escape(line1), line2=escape(line2))


# A real cover image at this path (relative to wherever `neuronews publish-site`
# is run from - the repo root, in practice) always wins over the generated
# placeholder SVG. Swap the file to change art; no config/code change needed.
CUSTOM_COVER_ART_PATH = Path("assets/cover.png")


def publish_site(config: AppConfig, site_dir: Path) -> Path:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    dated_dirs = list_dated_archives(config.output_dir)
    if not dated_dirs:
        raise SystemExit(f"No episode archive exists at all in {config.output_dir} - run `neuronews run` first.")

    if dated_dirs[0][0] != today:
        # No new episode today - most likely holiday mode paused generation.
        # The feed still gets published from whatever archives exist;
        # subscribers just see no new item that day rather than the feed
        # going empty/erroring.
        print(f"[neuronews] No episode for today ({today}); publishing the existing archive as-is.", file=sys.stderr)

    entries = [load_feed_entry(run_dir, episode_date, config) for episode_date, run_dir in dated_dirs]
    primary_date, primary_dir = dated_dirs[0]

    if site_dir.exists():
        shutil.rmtree(site_dir)
    archive_dir = site_dir / "archive"
    archive_dir.mkdir(parents=True)
    # Audio itself isn't copied into per-date archive dirs any more - it's
    # served straight from the permanent GitHub Release asset (audio_url on
    # each entry), not from this site tree, which GitHub Pages fully replaces
    # on every deploy. Copying dozens of multi-MB mp3s in here on every
    # publish would just be wasted bandwidth for files nobody would fetch
    # this way.
    for episode_date, run_dir in dated_dirs:
        dest = archive_dir / episode_date
        dest.mkdir(parents=True)
        for filename in ("digest.md", "digest.json", "shownotes.html", "transcript.txt", "chapters.json"):
            src = run_dir / filename
            if src.exists():
                shutil.copy(src, dest / filename)

    for filename in ("podcast.mp3", "digest.md", "shownotes.html", "transcript.txt"):
        src = primary_dir / filename
        if src.exists():
            shutil.copy(src, site_dir / filename)

    feed_path = site_dir / "feed.xml"
    build_rss_feed(
        entries=entries,
        title=config.podcast_title,
        author=config.podcast_author,
        description=config.podcast_description,
        output_path=feed_path,
        base_public_url=config.podcast_public_url or "",
        podcast_email=config.podcast_email or "",
        podcast_cover_art_url=config.podcast_cover_art_url or "",
    )

    if CUSTOM_COVER_ART_PATH.exists():
        shutil.copy(CUSTOM_COVER_ART_PATH, site_dir / CUSTOM_COVER_ART_PATH.name)
    else:
        (site_dir / "cover.svg").write_text(cover_svg(config.podcast_title), encoding="utf-8")
    (site_dir / "index.html").write_text(_build_index_html(config, [d for d, _ in dated_dirs]), encoding="utf-8")
    return feed_path


def list_dated_archives(output_dir: Path):
    """Every dated out/<date>/ directory with a digest.json, newest first -
    each gets its own permanent feed entry (see publish_site)."""
    if not output_dir.exists():
        return []
    candidates = []
    for path in output_dir.iterdir():
        if not path.is_dir() or not (path / "digest.json").exists():
            continue
        try:
            datetime.strptime(path.name, "%Y-%m-%d")
        except ValueError:
            continue
        candidates.append(path)
    candidates.sort(key=lambda p: p.name, reverse=True)
    return [(p.name, p) for p in candidates]


def load_feed_entry(run_dir: Path, episode_date: str, config: AppConfig) -> EpisodeFeedEntry:
    digest_data = json.loads((run_dir / "digest.json").read_text(encoding="utf-8"))
    generated_at = datetime.fromisoformat(digest_data["generated_at"])
    audio_url = None
    if config.github_repo:
        audio_url = f"https://github.com/{config.github_repo}/releases/download/episode-{episode_date}/podcast.mp3"
    return EpisodeFeedEntry(
        title=f"{config.podcast_title} - {episode_date}",
        description_html=_read_if_exists(run_dir / "shownotes.html"),
        audio_file=_existing_or_none(run_dir / "podcast.mp3"),
        episode_date=episode_date,
        guid=f"neuronews-{generated_at.strftime('%Y-%m-%dT%H%M%SZ')}",
        pub_date=generated_at,
        chapters=_load_chapters(run_dir),
        audio_url=audio_url,
    )


def _load_chapters(run_dir: Path):
    chapters_path = run_dir / "chapters.json"
    if not chapters_path.exists():
        return None
    return [chapter_from_json(item) for item in json.loads(chapters_path.read_text(encoding="utf-8"))]


def _read_if_exists(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _existing_or_none(path: Path) -> Optional[Path]:
    return path if path.exists() else None


def _build_index_html(config: AppConfig, episode_dates: list) -> str:
    title = html.escape(config.podcast_title)
    archive_items = "\n".join(
        f"    <li><a href='archive/{html.escape(date)}/shownotes.html'>{html.escape(date)}</a></li>"
        for date in episode_dates
    )
    archive_section = f"<h2>Full archive</h2>\n  <ul>\n{archive_items}\n  </ul>" if archive_items else ""
    return f"""<!doctype html>
<html>
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{title}</title>
  </head>
  <body>
    <h1>{title}</h1>
    <p><a href="feed.xml">Podcast RSS feed</a></p>
    <p><a href="podcast.mp3">Latest episode audio</a></p>
    <p><a href="digest.md">Latest digest</a></p>
    <p><a href="shownotes.html">Latest shownotes</a></p>
    <p><a href="transcript.txt">Latest transcript</a></p>
  {archive_section}
  </body>
</html>
"""
