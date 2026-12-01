from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from xml.etree import ElementTree as ET

from .models import EpisodeChapter


@dataclass(frozen=True)
class EpisodeFeedEntry:
    """One <item> in the published feed. `episode_date` is only used to build
    the archive/<date>/<filename> enclosure path when audio_url isn't set -
    it does not have to be "today"."""
    title: str
    description_html: str
    audio_file: Optional[Path]
    episode_date: str
    guid: str
    pub_date: datetime
    chapters: Optional[List[EpisodeChapter]] = None
    # When set, used directly as the enclosure URL - e.g. a GitHub Release
    # asset, which is permanent and survives every GitHub Pages redeploy,
    # unlike audio_file's own archive/<date>/... path which only exists in
    # whichever deploy is currently live. audio_file (if it also exists
    # locally) is still used for the enclosure's byte-length either way.
    audio_url: Optional[str] = None


def build_rss_feed(
    entries: List[EpisodeFeedEntry],
    title: str,
    author: str,
    description: str,
    output_path: Path,
    base_public_url: str = "",
    podcast_email: str = "",
    podcast_cover_art_url: str = "",
) -> None:
    rss = ET.Element("rss", version="2.0", attrib={"xmlns:itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = title
    ET.SubElement(channel, "link").text = base_public_url or "https://example.com/neuronews"
    ET.SubElement(channel, "description").text = description
    ET.SubElement(channel, "language").text = "en"
    ET.SubElement(channel, "itunes:author").text = author
    if podcast_email:
        ET.SubElement(channel, "managingEditor").text = podcast_email
        ET.SubElement(channel, "webMaster").text = podcast_email
        owner = ET.SubElement(channel, "itunes:owner")
        ET.SubElement(owner, "itunes:name").text = author
        ET.SubElement(owner, "itunes:email").text = podcast_email
    if podcast_cover_art_url:
        image = ET.SubElement(channel, "itunes:image")
        image.set("href", podcast_cover_art_url)

    for entry in entries:
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = entry.title
        ET.SubElement(item, "pubDate").text = entry.pub_date.strftime("%a, %d %b %Y %H:%M:%S GMT")
        ET.SubElement(item, "description").text = entry.description_html or description

        has_local_file = entry.audio_file and entry.audio_file.exists()
        if entry.audio_url or has_local_file:
            enclosure = ET.SubElement(item, "enclosure")
            if entry.audio_url:
                enclosure.set("url", entry.audio_url)
            else:
                # Point at the per-day archive path (which the publish step
                # keeps at archive/<date>/<filename>), not a flat top-level
                # filename - a constant enclosure URL across every episode
                # makes podcast apps that dedupe by audio URL think there's
                # never anything new to download.
                archive_path = f"archive/{entry.episode_date}/{entry.audio_file.name}"
                enclosure.set("url", f"{base_public_url.rstrip('/')}/{archive_path}" if base_public_url else archive_path)
            if has_local_file:
                enclosure.set("length", str(entry.audio_file.stat().st_size))
            enclosure.set("type", "audio/mpeg")

        if entry.chapters:
            chapters_el = ET.SubElement(item, "chapters")
            chapters_el.set("version", "1.2")
            for chapter in entry.chapters:
                chapter_el = ET.SubElement(chapters_el, "chapter")
                chapter_el.set("start", _format_seconds(chapter.start_offset_seconds))
                chapter_el.set("title", chapter.title)
                chapter_el.set("href", chapter.paper_url or "")

        guid_el = ET.SubElement(item, "guid")
        guid_el.text = entry.guid

    output_path.write_text(ET.tostring(rss, encoding="unicode"), encoding="utf-8")


def _format_seconds(total_seconds: int) -> str:
    hours, remainder = divmod(max(total_seconds, 0), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
