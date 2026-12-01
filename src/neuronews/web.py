from __future__ import annotations

import base64
import gzip
import hmac
import html
import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse

from .archive import chapter_from_json, chapter_to_json, ranked_paper_from_json
from .config import AppConfig
from .curation import (
    add_curation_item,
    add_paper_to_curation,
    attach_full_text,
    build_curation_profile,
    curation_item_to_paper,
    enrich_curation_item,
    find_item_by_url,
    load_curation,
    match_items_for_full_text,
    recommend_items,
    remove_curation_item,
    update_curation_item,
    URGENCY_ORDER,
)
from .episode_settings import (
    LIMITS,
    NARRATOR_ROLES,
    VOICES,
    EpisodeSettings,
    load_episode_settings,
    load_narrators,
    narrators_from_form,
    save_episode_settings,
    settings_from_form,
)
from .feedback import load_feedback, save_feedback, update_feedback_from_ratings
from .fulltext import (
    MAX_STORED_CHARS,
    MIN_FULL_TEXT_CHARS,
    FullTextFinder,
    clean_captured_text,
    doi_in_text,
    excerpt,
    full_text_for_storage,
    paper_refs,
    text_from_pdf,
)
from .gitsync import BackgroundSync, pull_latest, sync_files
from .holiday import is_holiday_mode, set_holiday_mode
from .interest_profile import InterestMatcher, load_interest_profile, protected_terms, save_interest_profile
from .preferences import PreferenceModel, collect_rated_papers
from .keys_web import keys_json, keys_redirect, render_keys_page, save_keys
from .profile_web import apply_change, find_json, profile_json, profile_redirect, render_profile_page
from .relevance import relevance_scores
from .schedule import EVERY_DAYS_LIMITS, load_schedule, next_episode_day, schedule_from_form
from .site import list_dated_archives, load_feed_entry
from .summarize import LEAD_IN_WORDS, segment_word_budgets
from .titlefetch import enrich_paper_metadata, fetch_page_title

DATA_FILE_NAMES = ["reading_list.json", "feedback.json", "holiday_mode.json", "episode_settings.json", "interest_profile.json"]


def serve_dashboard(config: AppConfig, repo_root: Path, host: str = "127.0.0.1", port: int = 8765) -> None:
    handler = _make_handler(config, repo_root, background_sync=True)
    server = ThreadingHTTPServer((host, port), handler)
    print(f"Your Science Daily dashboard listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _make_handler(config: AppConfig, repo_root: Path, background_sync: bool = False):
    output_dir = config.output_dir
    data_dir = config.data_dir
    # Read once at server start, not at request time - this matches how
    # everything else here is configured via env vars at startup. Unset
    # (the local `neuronews serve` default) means no auth at all, same as
    # before this existed - it only matters once the dashboard is reachable
    # from somewhere other than your own machine (e.g. hosted on Render),
    # where it also guards the git-push credentials configured there.
    dashboard_password = os.getenv("NEURONEWS_DASHBOARD_PASSWORD")
    dashboard_username = os.getenv("NEURONEWS_DASHBOARD_USERNAME", "neuronews")

    # The mobile app typically fires /api/reading-list and /api/episodes
    # back to back on open - one `git pull` covers both, rather than paying
    # for two (each takes seconds on Render).
    pull_lock = threading.Lock()
    last_pull = [0.0]

    def pull_if_stale(max_age_seconds: float = 30.0) -> None:
        # Not while a change is waiting to be pushed: the push pulls anyway,
        # and the page after a click should come back at once.
        if syncer is not None and syncer.status()["pending"]:
            return
        with pull_lock:
            if time.monotonic() - last_pull[0] < max_age_seconds:
                return
            pull_latest(repo_root)
            last_pull[0] = time.monotonic()

    # The server commits and pushes after replying (gitsync.BackgroundSync),
    # so a click doesn't wait seconds for GitHub; tests sync before replying.
    syncer = BackgroundSync(lambda message: _sync_data(repo_root, data_dir, message), pull_lock) if background_sync else None

    def sync_data(message: str):
        return syncer.request(message) if syncer is not None else _sync_data(repo_root, data_dir, message)

    def sync_problem() -> str:
        """Why the latest changes aren't on GitHub, or ""."""
        if syncer is None:
            return ""
        status = syncer.status()
        return "" if status["ok"] or status["pending"] else str(status["detail"])

    class DashboardHandler(BaseHTTPRequestHandler):
        def _authorized(self) -> bool:
            if not dashboard_password:
                return True
            # A `?auth=` query param is accepted alongside Basic Auth
            # specifically for the mobile bookmarklet: adding a custom
            # Authorization header to a cross-origin fetch() from a page's
            # own JS forces a CORS preflight (an extra OPTIONS round trip)
            # that a plain form-urlencoded POST with no custom headers
            # doesn't - worth avoiding on a mobile connection for something
            # this low-stakes (this only ever guards your own reading list,
            # not anything more sensitive).
            query_auth = parse_qs(urlparse(self.path).query).get("auth", [None])[0]
            if query_auth is not None:
                return hmac.compare_digest(query_auth, dashboard_password)
            header = self.headers.get("Authorization", "")
            if not header.startswith("Basic "):
                return False
            try:
                decoded = base64.b64decode(header[len("Basic ") :]).decode("utf-8")
                username, _, password = decoded.partition(":")
            except (ValueError, UnicodeDecodeError):
                return False
            return hmac.compare_digest(username, dashboard_username) and hmac.compare_digest(password, dashboard_password)

        def _require_auth(self) -> bool:
            if self._authorized():
                return True
            body = b"Authentication required."
            self.send_response(HTTPStatus.UNAUTHORIZED)
            self.send_header("WWW-Authenticate", 'Basic realm="Your Science Daily dashboard"')
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            # Without this, a cross-origin caller (the mobile bookmarklets,
            # the extension) that hits this path - e.g. a stale/wrong
            # password - can't even read that it got a 401; the browser
            # reports a generic CORS/network failure instead of an
            # inspectable 401 response, hiding the actual reason.
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)
            return False

        def do_GET(self) -> None:
            if urlparse(self.path).path == "/healthz":
                # No login: says the dashboard is up and which commit it runs
                # (Render sets RENDER_GIT_COMMIT) - nothing else.
                self._send_json({"ok": True, "commit": os.getenv("RENDER_GIT_COMMIT", "")[:12]})
                return
            if not self._require_auth():
                return
            parsed = urlparse(self.path)
            if parsed.path == "/api/sync":
                # Whether the last changes have reached GitHub yet - the
                # dashboard asks after a click, until they have (or failed).
                self._send_json(syncer.status() if syncer is not None else {"pending": False, "ok": True, "detail": ""})
                return
            if parsed.path == "/api/state":
                pull_if_stale()
                self._send_json(_state_to_json(_build_state(output_dir, data_dir)))
                return
            if parsed.path == "/api/pending-lookup":
                # Used by the extension popup: before showing a "capture full
                # text" button, check whether the tab it's looking at matches
                # something already staged in the reading list, and whether
                # it still needs full text - never guesses, never stages
                # anything itself. Deliberately skips pull_latest() (unlike
                # "/" and "/api/state") - that does a real git fetch and can
                # take several seconds, long enough that a Firefox popup can
                # lose focus and get torn down mid-request, silently killing
                # the check. This only needs to be fast, not perfectly fresh -
                # the main dashboard page still pulls on every load.
                query = parse_qs(parsed.query)
                url = (query.get("url") or [""])[0]
                item = find_item_by_url(data_dir, url) if url else None
                if item is None:
                    self._send_json({"match": False})
                else:
                    self._send_json({
                        "match": True,
                        "item_id": item.id,
                        "title": item.title,
                        "urgency": item.urgency,
                        "has_full_text": bool(item.full_text),
                    })
                return
            if parsed.path == "/api/episodes":
                # Every dated out/<date>/ archive, newest first - the read
                # model for the mobile app's episode list. Deliberately no
                # audio URL: the repo is private, so any URL handed back
                # would 404 for an unauthenticated fetch anyway - the app
                # resolves and streams audio directly from GitHub's Releases
                # API with its own token instead of proxying multi-MB audio
                # through this process. Needs a pull: new archives arrive via
                # the daily GitHub Actions run, and on Render nothing else
                # updates this process's clone of the repo.
                pull_if_stale()
                limit = _optional_int((parse_qs(parsed.query).get("limit") or [None])[0])
                self._send_json({"episodes": _build_episode_list(config, output_dir, data_dir, limit)})
                return
            if parsed.path == "/api/reading-list":
                # The mobile app's read model: every item (not capped at 200
                # like /api/state's, which mirrors the web page), without the
                # scraped full text - often half the payload, and never shown
                # on a phone; has_full_text says whether it exists.
                pull_if_stale()
                items = load_curation(data_dir)
                # relevance: as the dashboard sorts by it (the app sorts itself).
                relevance = _reading_list_relevance(items, config, data_dir, output_dir) if items else {}
                self._send_json({
                    "items": [
                        {**_compact_curation_item(item), "relevance": round(relevance.get(item.id, 0.0), 3)}
                        for item in recommend_items(items, limit=len(items))
                    ],
                    "holiday_mode": is_holiday_mode(data_dir),
                })
                return
            if parsed.path == "/api/episode-settings":
                pull_if_stale()
                self._send_json({
                    **_episode_settings_json(_current_episode_settings(config, data_dir), config.speaking_wpm),
                    **_narrators_json(data_dir),
                    **_schedule_json(config, data_dir),
                })
                return
            if parsed.path.startswith("/voice-samples/"):
                voice = parsed.path.rsplit("/", 1)[-1].removesuffix(".mp3")
                sample = VOICE_SAMPLES_DIR / f"{voice}.mp3"
                if voice not in VOICES or not sample.exists():
                    self._send_not_found()
                    return
                body = sample.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "private, max-age=86400")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/profile":
                pull_if_stale()
                self._send_json(profile_json(load_interest_profile(data_dir, list(config.keywords))))
                return
            if parsed.path == "/api/profile/find":
                # Lookups only (ORCID, Europe PMC, Crossref) - nothing is saved.
                query = parse_qs(parsed.query)
                first = lambda name: (query.get(name) or [""])[0]
                self._send_json(find_json(first("kind"), first("q"), first("affiliation")))
                return
            if parsed.path == "/profile":
                query = parse_qs(parsed.query)
                first = lambda name: (query.get(name) or [""])[0]
                pull_if_stale()
                search = (first("find"), first("q"), first("affiliation")) if first("find") else None
                self._send_html(render_profile_page(
                    load_interest_profile(data_dir, list(config.keywords)),
                    _dashboard_styles(),
                    _render_sync_banner(*_sync_banner_args(first("sync"), first("msg"), sync_problem()), home="/profile"),
                    search,
                    _dashboard_state_script(),
                ))
                return
            if parsed.path == "/api/keys":
                self._send_json(keys_json(bool(dashboard_password)))
                return
            if parsed.path == "/keys":
                query = parse_qs(parsed.query)
                first = lambda name: (query.get(name) or [""])[0]
                self._send_html(render_keys_page(
                    keys_json(bool(dashboard_password)),
                    _dashboard_styles(),
                    _render_sync_banner(first("sync") or None, first("msg") or None, home="/keys"),
                ))
                return
            if parsed.path == "/bookmarklets":
                scheme = self.headers.get("X-Forwarded-Proto", "http").split(",")[0].strip()
                base_url = f"{scheme}://{self.headers.get('Host', 'localhost')}"
                self._send_html(_render_bookmarklets_page(base_url, dashboard_password or ""))
                return
            if parsed.path in {"/", "/index.html"}:
                query = parse_qs(parsed.query)
                sync_status = (query.get("sync") or [None])[0]
                sync_message = (query.get("msg") or [None])[0]
                sync_status, sync_message = _sync_banner_args(sync_status, sync_message, sync_problem())
                # Best-effort: pick up whatever the cloud workflows (tomorrow's
                # preview, consumed curation items, ratings) have committed since
                # you last looked, without needing to `git pull` yourself. Silent
                # on failure - the page just renders whatever local state exists.
                pull_if_stale()
                # Every item (the API's 200 cap hid the newest ones), most relevant first.
                state = _build_state(output_dir, data_dir, item_limit=None)
                state["relevance"] = _reading_list_relevance(state["curation_items"], config, data_dir, output_dir)
                state["curation_items"] = sorted(state["curation_items"], key=lambda item: -state["relevance"][item.id])
                state["episode_settings"] = {
                    **_episode_settings_json(_current_episode_settings(config, data_dir), config.speaking_wpm),
                    **_narrators_json(data_dir),
                    **_schedule_json(config, data_dir),
                }
                self._send_html(_render_dashboard(state, sync_status, sync_message))
                return
            self._send_not_found()

        def do_POST(self) -> None:
            if not self._require_auth():
                return
            parsed = urlparse(self.path)
            if parsed.path == "/api/full-text/preview":
                # Before _read_form: the body may be a whole PDF.
                pull_if_stale()
                self._send_json(_full_text_preview(self, data_dir))
                return
            form = _read_form(self)
            if parsed.path == "/rate":
                recorded = _handle_rate(data_dir, form)
                sync_result = sync_data("NeuroNews: record rating")
                if _wants_json(parsed.query):
                    payload = {"ok": recorded is not None, "synced": sync_result.ok, "sync_detail": sync_result.detail}
                    if recorded is not None:
                        payload["paper_key"], payload["rating"] = recorded
                    else:
                        payload["error"] = "Missing paper_key or rating."
                    self._send_json(payload)
                else:
                    self._redirect_after_sync(sync_result)
                return
            if parsed.path == "/holiday-mode/toggle":
                enabled = form.get("enabled", "").strip().lower() == "true"
                set_holiday_mode(data_dir, enabled)
                message = "NeuroNews: enable holiday mode" if enabled else "NeuroNews: disable holiday mode"
                sync_result = sync_data(message)
                if _wants_json(parsed.query):
                    self._send_json({"ok": True, "holiday_mode": enabled, "synced": sync_result.ok, "sync_detail": sync_result.detail})
                else:
                    self._redirect_after_sync(sync_result)
                return
            if parsed.path == "/curation/add":
                title = form.get("title", "").strip()
                url = form.get("url", "").strip()
                # The Firefox extension (and this dashboard's own quick-add)
                # only ever sends title+URL, no abstract - without one, an
                # item can never compete for an episode slot at all
                # ("this_week"/"general" require an abstract to be eligible)
                # or gets relegated to a thin one-line brief mention
                # ("tomorrow", sorted behind anything that does have one).
                # Best-effort recover one server-side at save time instead.
                metadata = enrich_paper_metadata(url) if url else None
                if not title:
                    # title_hint (sent by the Android share sheet: the page
                    # title the browser shared alongside the link) ranks
                    # below the scraped paper metadata - browser titles
                    # carry suffixes like " - PubMed" - but beats falling
                    # back to the bare URL for non-paper pages.
                    title = (metadata.title if metadata else None) or form.get("title_hint", "").strip() or url
                added_item = add_curation_item(
                    data_dir=data_dir,
                    title=title,
                    url=url,
                    urgency=form.get("urgency", "general"),
                    note=form.get("note", ""),
                    source=form.get("source", "manual"),
                    paper_identifier=form.get("paper_identifier") or None,
                    paper_title=form.get("paper_title") or None,
                    abstract=(metadata.abstract if metadata else "") or "",
                    authors=(metadata.authors if metadata else None) or None,
                    venue=(metadata.venue if metadata else None),
                    published_at=(metadata.published_at if metadata else None),
                    doi=(metadata.doi if metadata else None),
                    # Only ever sent by the mobile "add + capture" bookmarklet
                    # (the desktop extension's plain Save button never sends
                    # this) - lets a genuinely new paper get its full text in
                    # the same tap it's added, instead of needing a second
                    # capture pass on a page it can no longer reach.
                    full_text=form.get("full_text", "").strip(),
                )
                sync_result = sync_data("NeuroNews: add reading-list item")
                # Bookmarklets (identified by the `?auth=` query param - the
                # dashboard's own HTML form and the extension's Authorization
                # header never use it) get a plain JSON response instead of
                # the redirect the HTML form needs. The redirect relies on
                # the browser treating it as an opaque "manual" redirect
                # without following it - a subtler cross-origin behavior than
                # a plain CORS'd JSON response, and harder to verify outside
                # a real browser (curl/urllib don't enforce CORS at all, so
                # they can't actually confirm this path works from a page's
                # own script the way a JSON response can be tested directly).
                if _wants_json(parsed.query):
                    self._send_json({
                        "ok": True,
                        "synced": sync_result.ok,
                        "sync_detail": sync_result.detail,
                        "item": _compact_curation_item(added_item),
                    })
                else:
                    self._redirect_after_sync(sync_result)
                return
            if parsed.path == "/curation/update":
                updated_item = update_curation_item(
                    data_dir=data_dir,
                    item_id=form.get("item_id", ""),
                    urgency=form.get("urgency") or None,
                    note=form.get("note") if "note" in form else None,
                    rating=_optional_float(form.get("rating")),
                )
                sync_result = sync_data("NeuroNews: update reading-list item")
                if _wants_json(parsed.query):
                    payload = {"ok": updated_item is not None, "synced": sync_result.ok, "sync_detail": sync_result.detail}
                    if updated_item is not None:
                        payload["item"] = _compact_curation_item(updated_item)
                    self._send_json(payload)
                else:
                    self._redirect_after_sync(sync_result)
                return
            if parsed.path == "/curation/remove":
                remove_curation_item(data_dir, form.get("item_id", ""))
                sync_result = sync_data("NeuroNews: remove reading-list item")
                if _wants_json(parsed.query):
                    self._send_json({"ok": True, "synced": sync_result.ok, "sync_detail": sync_result.detail})
                else:
                    self._redirect_after_sync(sync_result)
                return
            if parsed.path == "/curation/fetch-abstract":
                # Backfill abstract/authors/venue/doi for an item that
                # predates automatic enrichment (added before it existed, or
                # where the scrape came up empty at the time) - without an
                # abstract it can never be judged/narrated, and this_week/
                # general items specifically can never even compete for a
                # slot (see _pool_papers_from_curation).
                item_id = form.get("item_id", "")
                item = next((entry for entry in load_curation(data_dir) if entry.id == item_id), None)
                if item is not None:
                    metadata = enrich_paper_metadata(item.url)
                    enrich_curation_item(
                        data_dir=data_dir,
                        item_id=item_id,
                        abstract=metadata.abstract,
                        authors=metadata.authors,
                        venue=metadata.venue,
                        published_at=metadata.published_at,
                        doi=metadata.doi,
                    )
                self._redirect_after_sync(sync_data("NeuroNews: fetch abstract for reading-list item"))
                return
            if parsed.path == "/curation/fetch-full-text":
                # The automatic route (arXiv, open-access PubMed Central) for
                # one item right now, instead of when it's next staged - so
                # you can tell whether it can air without the extension.
                item_id = form.get("item_id", "")
                item = next((entry for entry in load_curation(data_dir) if entry.id == item_id), None)
                found = bool(item is not None and item.full_text)
                if item is not None and not item.full_text:
                    full_text = FullTextFinder().fetch(curation_item_to_paper(item, require_content=False))
                    if full_text:
                        item = update_curation_item(data_dir, item_id, full_text=full_text)
                        found = True
                if item is None:
                    message = "That item is no longer in the reading list."
                elif found:
                    message = "Full text found and saved."
                else:
                    message = "No openly available full text found - if you have access, capture it with the Firefox extension."
                sync_result = sync_data("NeuroNews: fetch full text for reading-list item") if found else None
                if _wants_json(parsed.query):
                    payload = {"ok": item is not None, "found": found, "message": message}
                    if item is None:
                        payload["error"] = message
                    else:
                        payload["item"] = _compact_curation_item(item)
                    if sync_result is not None:
                        payload.update(synced=sync_result.ok, sync_detail=sync_result.detail)
                    self._send_json(payload)
                elif sync_result is not None and not sync_result.ok:
                    self._redirect_after_sync(sync_result)
                else:
                    self._redirect_with_message("ok" if found else "note", message)
                return
            if parsed.path == "/curation/attach-full-text":
                # Full text captured on the phone (a shared PDF or page
                # selection, via /api/full-text/preview), attached to the
                # paper you confirmed - by id, never guessed here.
                full_text = form.get("full_text", "").strip()
                item_id = form.get("item_id", "")
                updated = None
                if len(full_text) >= MIN_FULL_TEXT_CHARS:
                    updated = update_curation_item(data_dir, item_id, full_text=excerpt(full_text, MAX_STORED_CHARS))
                if updated is None:
                    error = "That paper is no longer in the reading list." if full_text else "No full text was sent."
                    self._send_json({"ok": False, "error": error})
                    return
                sync_result = sync_data("NeuroNews: attach full text to reading-list item")
                self._send_json({
                    "ok": True,
                    "synced": sync_result.ok,
                    "sync_detail": sync_result.detail,
                    "item": _compact_curation_item(updated),
                })
                return
            if parsed.path == "/keys":
                # API keys go to GitHub (github_settings.py), never to data/.
                ok, message = save_keys(form, bool(dashboard_password))
                if _wants_json(parsed.query):
                    self._send_json({"ok": ok, "message" if ok else "error": message, "keys": keys_json(bool(dashboard_password))})
                else:
                    self._redirect_to(keys_redirect(ok, message))
                return
            if parsed.path.startswith("/profile/"):
                current = load_interest_profile(data_dir, list(config.keywords))
                changed, message = apply_change(current, parsed.path, form)
                wants_json = _wants_json(parsed.query)
                if changed is None:
                    if wants_json:
                        self._send_json({"ok": False, "error": message})
                    else:
                        self._redirect_to(profile_redirect("note", message))
                    return
                saved = save_interest_profile(data_dir, changed)
                sync_result = sync_data("NeuroNews: update interest profile")
                if wants_json:
                    self._send_json({
                        "ok": True,
                        "message": message,
                        "synced": sync_result.ok,
                        "sync_detail": sync_result.detail,
                        "profile": profile_json(saved),
                    })
                else:
                    self._redirect_to(profile_redirect("ok" if sync_result.ok else "err", message if sync_result.ok else sync_result.detail))
                return
            if parsed.path == "/episode-settings":
                current = _current_episode_settings(config, data_dir)
                settings = settings_from_form(form, current)
                narrators = narrators_from_form(form, load_narrators(data_dir))
                schedule = schedule_from_form(form, load_schedule(data_dir))
                wants_json = _wants_json(parsed.query)
                if settings is None or narrators is None or schedule is None:
                    message = (
                        "Episode format not saved - the values must be whole numbers." if settings is None
                        else "Episode format not saved - unknown voice." if narrators is None
                        else "Episode format not saved - unclear schedule."
                    )
                    if wants_json:
                        self._send_json({"ok": False, "error": message})
                    else:
                        self._redirect_with_message("note", message)
                    return
                settings = save_episode_settings(data_dir, settings, narrators, schedule)
                sync_result = sync_data("NeuroNews: change episode format")
                if wants_json:
                    self._send_json({
                        "ok": True,
                        "synced": sync_result.ok,
                        "sync_detail": sync_result.detail,
                        "settings": {**_episode_settings_json(settings, config.speaking_wpm), **_narrators_json(data_dir), **_schedule_json(config, data_dir)},
                    })
                else:
                    self._redirect_after_sync(sync_result)
                return
            if parsed.path == "/curation/add-paper":
                _handle_add_paper(data_dir, form)
                self._redirect_after_sync(sync_data("NeuroNews: add reading-list item"))
                return
            if parsed.path == "/curation/capture-full-text":
                # Enrich an existing pending item, never stage a new one - see
                # attach_full_text()'s docstring. If the URL doesn't match
                # anything already in the reading list, this is a no-op
                # (report it plainly rather than silently dropping the text
                # or creating a surprise duplicate entry).
                url = form.get("url", "").strip()
                full_text = form.get("full_text", "").strip()
                updated = attach_full_text(data_dir, url, full_text) if url and full_text else None
                if updated is None and len(full_text) >= MIN_FULL_TEXT_CHARS:
                    # Saved under another address (a paper staged from PubMed,
                    # captured on the publisher's page): the same DOI, or the
                    # only reading-list title found near the start of the text.
                    text = clean_captured_text(full_text)
                    matches = match_items_for_full_text(load_curation(data_dir), text, doi_in_text(text))
                    if matches and (matches[0][1] == "doi" or len(matches) == 1):
                        updated = update_curation_item(data_dir, matches[0][0].id, full_text=full_text_for_storage(text))
                if updated is None:
                    self._send_json({"ok": False, "error": "No matching reading-list item found for that page - save it first."})
                    return
                sync_result = sync_data("NeuroNews: capture full text for reading-list item")
                self._send_json({"ok": True, "title": updated.title, "synced": sync_result.ok, "sync_detail": sync_result.detail})
                return
            self._send_not_found()

        def do_OPTIONS(self) -> None:
            # A CORS preflight request, sent by the browser without
            # credentials by design - never gated behind _require_auth(),
            # since the whole point is answering "are you even allowed to
            # try this cross-origin request" before the real one is sent.
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _send_html(self, content: str) -> None:
            encoded = content.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _send_json(self, payload: Dict[str, object]) -> None:
            encoded = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
            # Only for clients that ask (the Android app's HTTP client always
            # does, transparently) - reading list + episodes JSON shrinks
            # ~5-10x, which matters on mobile data.
            gzipped = "gzip" in self.headers.get("Accept-Encoding", "") and len(encoded) > 1024
            if gzipped:
                encoded = gzip.compress(encoded)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            if gzipped:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(encoded)))
            # The Firefox extension's background script reads these responses
            # cross-origin (moz-extension://... -> http://127.0.0.1:8765) -
            # having host permission to *make* the request doesn't grant
            # permission to *read* the response body without this; without
            # it, fetch() throws "Cross-Origin Request Blocked" even though
            # the request itself visibly succeeds (status 200) server-side.
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(encoded)

        def _send_not_found(self) -> None:
            body = b"Not found"
            self.send_response(HTTPStatus.NOT_FOUND)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def _redirect_after_sync(self, sync_result) -> None:
            self._redirect_with_message("ok" if sync_result.ok else "err", sync_result.detail)

        def _redirect_with_message(self, status: str, message: str) -> None:
            # status: "ok" / "err" for a git sync, "note" for anything else.
            self._redirect_to(f"/?sync={status}&msg={quote(message)}")

        def _redirect_to(self, location: str) -> None:
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", location)
            self.end_headers()

        def log_message(self, format: str, *args) -> None:  # noqa: A003
            return

    return DashboardHandler


def _sync_data(repo_root: Path, data_dir: Path, message: str):
    files = [data_dir / name for name in DATA_FILE_NAMES]
    return sync_files(repo_root, files, message)


def _state_to_json(state: Dict[str, object]) -> Dict[str, object]:
    # _build_state()'s return value holds live dataclass instances (Path,
    # CurationItem, RankedPaper, EpisodeChapter, ...) - fine for
    # _render_dashboard's attribute access, but json.dumps can't serialize
    # any of them directly (confirmed the hard way: this crashed with
    # "Object of type PosixPath is not JSON serializable" the first time
    # /api/state was ever actually exercised over HTTP - nothing had called
    # it before). Keep _build_state's shape untouched for the HTML path and
    # convert only here, for the JSON path.
    latest = state.get("latest")
    latest_json = None
    if latest:
        digest = latest["digest"]  # already a plain dict, loaded straight from digest.json
        latest_json = {
            "date": latest["date"],
            "digest": digest,
            "ranked_papers": digest.get("ranked_papers", []),
            "chapters": [chapter_to_json(chapter) for chapter in latest["chapters"]],
        }
    return {
        "latest": latest_json,
        "curation_items": [_curation_item_to_json(item) for item in state.get("curation_items", [])],
        "top_terms": state.get("top_terms", []),
        "holiday_mode": state.get("holiday_mode", False),
    }


def _curation_item_to_json(item: object) -> Dict[str, object]:
    return asdict(item)


def _compact_curation_item(item: object) -> Dict[str, object]:
    payload = asdict(item)
    payload["has_full_text"] = bool(payload.pop("full_text", ""))
    return payload


MAX_PDF_BYTES = 40_000_000
MAX_TEXT_BYTES = 4_000_000


def _full_text_preview(handler: BaseHTTPRequestHandler, data_dir: Path) -> Dict[str, object]:
    """Reads a shared PDF (raw application/pdf body) or page text (form field
    `text`), and says which reading-list papers it belongs to. Changes
    nothing - the app attaches it once you've confirmed the paper."""
    content_type = handler.headers.get("Content-Type", "")
    is_pdf = content_type.startswith("application/pdf")
    length = int(handler.headers.get("Content-Length", "0") or 0)
    if length > (MAX_PDF_BYTES if is_pdf else MAX_TEXT_BYTES):
        return {"ok": False, "error": "That's too large to read - is it really one paper?"}
    body = handler.rfile.read(length) if length else b""
    pages = None
    pdf_title = None
    if is_pdf:
        try:
            pdf = text_from_pdf(body)
        except ValueError:
            return {"ok": False, "error": "Couldn't read that PDF."}
        raw_text, pages, pdf_title = pdf.text, pdf.pages, pdf.title
    else:
        raw_text = (parse_qs(body.decode("utf-8", errors="replace")).get("text") or [""])[-1]
    text = clean_captured_text(raw_text)
    if len(text) < MIN_FULL_TEXT_CHARS:
        reason = "a scanned PDF has no text to read" if is_pdf else "select the whole article (Select all) before sharing"
        return {"ok": False, "error": f"That's too little text for a full paper - {reason}."}
    doi = doi_in_text(text)
    matches = match_items_for_full_text(load_curation(data_dir), text, doi)
    return {
        "ok": True,
        "kind": "pdf" if is_pdf else "text",
        "pages": pages,
        "chars": len(text),
        "doi": doi,
        "title": pdf_title or (matches[0][0].paper_title or matches[0][0].title if matches else None),
        "matches": [{"item": _compact_curation_item(item), "how": how} for item, how in matches],
        "full_text": full_text_for_storage(text),
    }


def _wants_json(query: str) -> bool:
    """Scripts (the app, the extension) send ?auth= on writes and get JSON
    back; a browser form gets a redirect. Blank counts: a dashboard without
    a password still gets "auth=" from the app."""
    return "auth" in parse_qs(query, keep_blank_values=True)


def _current_episode_settings(config: AppConfig, data_dir: Path) -> EpisodeSettings:
    # Read per request: config was loaded at server start, the file changes.
    return load_episode_settings(data_dir) or EpisodeSettings(
        detailed_papers=config.max_detailed_papers,
        brief_papers=config.max_papers_total - config.max_detailed_papers,
        target_minutes=config.target_episode_minutes,
        preprint_percent=round(config.max_preprint_share * 100),
    )


VOICE_SAMPLES_DIR = Path(__file__).resolve().parents[2] / "voice-samples"


def _narrators_json(data_dir: Path) -> Dict[str, object]:
    return {
        "narrators": load_narrators(data_dir),
        "narrator_roles": [{"id": role, "label": label} for role, label in NARRATOR_ROLES.items()],
        "voices": [
            {"id": voice, "label": label, "sample": (VOICE_SAMPLES_DIR / f"{voice}.mp3").exists()}
            for voice, label in VOICES.items()
        ],
    }


def _schedule_json(config: AppConfig, data_dir: Path) -> Dict[str, object]:
    schedule = load_schedule(data_dir)
    low, high = EVERY_DAYS_LIMITS
    return {
        "schedule": {**asdict(schedule), "limits": {"min": low, "max": high}},
        "schedule_description": schedule.describe(),
        # Episodes are dated in UTC, like the GitHub Actions runs.
        "next_episode_date": next_episode_day(schedule, datetime.now(timezone.utc).date(), config.output_dir).isoformat(),
    }


def _episode_settings_json(settings: EpisodeSettings, wpm: int) -> Dict[str, object]:
    """The format plus what it works out to, from the same word budgets the
    script writer gets."""
    budgets = segment_word_budgets(settings.target_minutes, wpm, settings.detailed_papers, settings.brief_papers)
    detailed = budgets["detailed"]
    return {
        **asdict(settings),
        "limits": {key: {"min": low, "max": high} for key, (low, high) in LIMITS.items()},
        # The app re-estimates as you adjust (EpisodeEstimate.kt mirrors
        # segment_word_budgets) - with the same speaking rate.
        "speaking_wpm": wpm,
        "minutes_per_detailed_paper": round((sum(detailed) / len(detailed) + LEAD_IN_WORDS) / wpm, 1),
        # Longer than the target when the papers asked for don't fit in it.
        "estimated_minutes": round(budgets["planned_total"] / wpm),
    }


def _build_episode_list(config: AppConfig, output_dir: Path, data_dir: Path, limit: Optional[int] = None) -> List[Dict[str, object]]:
    feedback = load_feedback(data_dir)
    archives = list_dated_archives(output_dir)
    if limit is not None and limit > 0:
        archives = archives[:limit]
    entries = []
    for episode_date, run_dir in archives:
        entry = load_feed_entry(run_dir, episode_date, config)
        digest = json.loads((run_dir / "digest.json").read_text(encoding="utf-8"))
        papers = []
        for ranked in digest.get("ranked_papers", []):
            paper = ranked.get("paper", {})
            # Computed here rather than by the app so a rating sent back via
            # /rate is stored under a key preferences.py can resolve back to
            # this paper's text.
            paper_key = _paper_key_from_dict(paper)
            papers.append({
                "paper_key": paper_key,
                "title": paper.get("title", ""),
                "url": paper.get("url", ""),
                "authors": paper.get("authors", []),
                "venue": paper.get("venue"),
                "published_at": paper.get("published_at"),
                "rating": feedback.get(paper_key),
            })
        entries.append({
            "date": episode_date,
            "title": entry.title,
            "pub_date": entry.pub_date.isoformat(),
            "guid": entry.guid,
            "shownotes_html": entry.description_html,
            "chapters": [chapter_to_json(chapter) for chapter in (entry.chapters or [])],
            "papers": papers,
        })
    return entries


def _build_state(output_dir: Path, data_dir: Path, item_limit: Optional[int] = 200) -> Dict[str, object]:
    latest = _load_latest_archive(output_dir)
    curation_items = load_curation(data_dir)
    interest_profile = load_interest_profile(data_dir)
    profile = build_curation_profile(curation_items, generic_terms=interest_profile.broad_terms + [interest_profile.field_name])
    return {
        "latest": latest,
        "curation_items": recommend_items(curation_items, limit=item_limit or len(curation_items)),
        "top_terms": sorted(profile.term_weights.items(), key=lambda item: (-item[1], item[0]))[:20],
        "holiday_mode": is_holiday_mode(data_dir),
    }


def _reading_list_relevance(items: List[object], config: AppConfig, data_dir: Path, output_dir: Path) -> Dict[str, float]:
    """Item id -> how well it matches your interests (relevance_scores):
    keywords, your research profile, your ratings - as paper selection
    judges them, minus the bonus for being new. Items with full text but no
    abstract are judged by the text's opening."""
    papers = []
    for item in items:
        paper = curation_item_to_paper(item, require_content=False)
        papers.append(paper if paper.abstract else replace(paper, abstract=(item.full_text or "")[:2000]))
    profile = load_interest_profile(data_dir, list(config.keywords))
    # As generate_tomorrow_preview builds it.
    preferences = PreferenceModel(
        collect_rated_papers(data_dir, output_dir, items),
        corpus=[f"{paper.title} {paper.abstract}" for paper in papers],
        protected_terms=protected_terms(profile, list(config.keywords)),
    )
    interest = InterestMatcher(profile)
    scores = relevance_scores(papers, config.keywords, preferences=preferences, interest=interest)
    return {item.id: score for item, score in zip(items, scores)}


def _load_latest_archive(output_dir: Path) -> Optional[Dict[str, object]]:
    candidates = [path for path in output_dir.iterdir() if path.is_dir() and _looks_like_date(path.name)] if output_dir.exists() else []
    if not candidates:
        return None
    latest_dir = max(candidates, key=lambda path: path.name)
    digest_path = latest_dir / "digest.json"
    chapters_path = latest_dir / "chapters.json"
    if not digest_path.exists() or not chapters_path.exists():
        return None
    digest_data = json.loads(digest_path.read_text(encoding="utf-8"))
    chapters_data = json.loads(chapters_path.read_text(encoding="utf-8"))
    ranked_papers = [ranked_paper_from_json(item) for item in digest_data.get("ranked_papers", [])]
    chapters = [chapter_from_json(chapter) for chapter in chapters_data]
    return {
        "date": latest_dir.name,
        "run_dir": latest_dir,
        "digest": digest_data,
        "ranked_papers": ranked_papers,
        "chapters": chapters,
    }


def _render_dashboard(state: Dict[str, object], sync_status: Optional[str], sync_message: Optional[str]) -> str:
    latest = state.get("latest")
    curation_items = state.get("curation_items", [])
    holiday_mode = bool(state.get("holiday_mode"))
    html_parts = [
        "<!doctype html>",
        "<html lang='en'>",
        "<head>",
        "<meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        "<title>Your Science Daily dashboard</title>",
        _dashboard_styles(),
        "</head>",
        "<body>",
        "<div class='page'>",
        "<header class='hero'>",
        "<div>",
        "<p class='eyebrow'>Your Science Daily dashboard</p>",
        "<h1>Add a paper, curate the queue.</h1>",
        "<p class='hint'><a href='/profile'>Your research profile</a> - keywords, researchers, journals and key papers you follow"
        " · <a href='/keys'>Keys and models</a> - the LLM, OpenAlex and voice keys the daily runs use"
        " · <a href='/bookmarklets'>Phone bookmarklets</a> - capture full text in Firefox on your phone</p>",
        "</div>",
        _render_holiday_toggle(holiday_mode),
        "</header>",
        _render_sync_banner(sync_status, sync_message),
        "<main class='grid'>",
        _render_add_manual_panel(),
        _render_pool_panel(curation_items, state.get("relevance") or {}),
        _render_latest_panel(latest),
        _render_episode_settings_panel(state.get("episode_settings")),
        "</main>",
        "</div>",
        _dashboard_state_script(),
        "</body>",
        "</html>",
    ]
    return "\n".join(part for part in html_parts if part)


def _dashboard_state_script() -> str:
    # Saving without reloading the page. A POST form (rate, urgency,
    # remove, profile chips, episode format...) is sent with fetch(); the
    # page the server redirects to comes back as the answer and replaces
    # this one's body in place - keeping the scroll position, the rows
    # you had open and the reading-list order. What the save did shows in a
    # small notice at the bottom, which then follows the background sync to
    # GitHub (/api/sync) until it's done or has failed. Without fetch (or
    # if the answer isn't a page) the form is simply submitted as before,
    # with the scroll position and open rows restored after the reload.
    return """
    <style>
      #nn-toast { position: fixed; left: 50%; bottom: 16px; transform: translateX(-50%); z-index: 50; font-family: "Avenir Next", "Segoe UI", "Trebuchet MS", sans-serif;
        max-width: min(640px, calc(100vw - 32px)); box-shadow: 0 6px 24px rgba(0, 0, 0, 0.18); margin: 0; }
      #nn-toast[hidden] { display: none; }
      #nn-toast .dismiss { margin-left: 12px; cursor: pointer; }
      #nn-toast.banner-ok { background: #d9efec; }
      #nn-toast.banner-err { background: #f6e0cc; }
      form.nn-saving { opacity: 0.6; cursor: progress; }
    </style>
    <script>
      (function () {
        var SCROLL_KEY = 'neuronews-scroll';
        var OPEN_ROWS_KEY = 'neuronews-open-rows';
        var SORT_KEY = 'neuronews-reading-sort';

        function openIds() {
          return Array.prototype.slice.call(document.querySelectorAll('details[id][open]'))
            .map(function (el) { return el.id; });
        }
        function reopen(ids) {
          ids.forEach(function (id) { var el = document.getElementById(id); if (el) { el.open = true; } });
        }

        // The reading list's order: relevance (as the server sent it) unless
        // another was picked - remembered in this browser.
        var num = function (el, key) { return parseFloat(el.dataset[key]); };
        var text = function (el, key) { return el.dataset[key] || ''; };
        var newestAdded = function (a, b) { return text(b, 'added').localeCompare(text(a, 'added')); };
        var mostRelevant = function (a, b) { return num(b, 'relevance') - num(a, 'relevance') || newestAdded(a, b); };
        var ORDERS = {
          relevance: mostRelevant,
          added: function (a, b) { return newestAdded(a, b) || mostRelevant(a, b); },
          // Unknown dates last.
          published: function (a, b) { return text(b, 'published').localeCompare(text(a, 'published')) || mostRelevant(a, b); },
          // Unrated last.
          rating: function (a, b) { return (num(b, 'rating') || 0) - (num(a, 'rating') || 0) || mostRelevant(a, b); },
          urgency: function (a, b) { return num(a, 'urgency') - num(b, 'urgency') || mostRelevant(a, b); }
        };
        function sortReadingList(key) {
          var list = document.getElementById('reading-list');
          if (!list || !ORDERS[key]) { return; }
          Array.prototype.slice.call(list.querySelectorAll(':scope > details.row'))
            .sort(ORDERS[key])
            .forEach(function (row) { list.appendChild(row); });
          document.querySelectorAll('.sort-bar [data-sort]').forEach(function (button) {
            button.setAttribute('aria-pressed', String(button.dataset.sort === key));
          });
        }
        function applySavedSort() {
          try {
            var saved = localStorage.getItem(SORT_KEY);
            if (saved && saved !== 'relevance') { sortReadingList(saved); }
          } catch (e) {}
        }
        document.addEventListener('click', function (event) {
          var button = event.target.closest && event.target.closest('.sort-bar [data-sort]');
          if (!button) { return; }
          sortReadingList(button.dataset.sort);
          try { localStorage.setItem(SORT_KEY, button.dataset.sort); } catch (e) {}
        });

        // The notice at the bottom.
        var hideTimer = null;
        function toast(message, isError, persist) {
          var box = document.getElementById('nn-toast');
          if (!box) {
            box = document.createElement('div');
            box.id = 'nn-toast';
            box.setAttribute('role', 'status');
            document.documentElement.appendChild(box);  // Outside <body>: survives the swap.
          }
          box.className = 'banner ' + (isError ? 'banner-err' : 'banner-ok');
          box.textContent = message;
          var close = document.createElement('a');
          close.className = 'dismiss';
          close.textContent = 'dismiss';
          close.addEventListener('click', function () { box.hidden = true; });
          box.appendChild(close);
          box.hidden = false;
          clearTimeout(hideTimer);
          if (!isError && !persist) { hideTimer = setTimeout(function () { box.hidden = true; }, 5000); }
        }
        // After a save: until the change is on GitHub, or the sync failed.
        var following = 0;
        function followSync(saved) {
          var run = ++following, started = Date.now();
          (function poll() {
            if (run !== following) { return; }
            fetch('/api/sync', { credentials: 'same-origin' })
              .then(function (r) { return r.json(); })
              .then(function (s) {
                if (run !== following) { return; }
                if (s.pending && Date.now() - started < 90000) {
                  toast(saved + ' Syncing to GitHub...', false, true);
                  setTimeout(poll, 1500);
                } else if (s.pending) {
                  toast(saved + ' Still syncing to GitHub - reload in a minute to check.', true);
                } else if (s.ok) {
                  toast(saved + ' On GitHub.', false);
                } else {
                  toast('Saved on the dashboard, but not on GitHub: ' + s.detail + ' It\\'s tried again with your next change.', true);
                }
              })
              .catch(function () { if (run === following) { toast(saved, false); } });
          })();
        }

        function swap(page, url) {
          var doc = new DOMParser().parseFromString(page, 'text/html');
          var ids = openIds(), y = window.scrollY;
          doc.querySelectorAll('script').forEach(function (el) { el.remove(); });
          var banner = doc.querySelector('.banner');
          var bannerText = '', bannerError = false;
          if (banner) {
            var dismiss = banner.querySelector('.dismiss');
            if (dismiss) { dismiss.remove(); }
            bannerText = banner.textContent.replace(/\\s+/g, ' ').trim();
            bannerError = banner.classList.contains('banner-err');
            banner.remove();
          }
          document.title = doc.title;
          document.body.innerHTML = doc.body.innerHTML;
          reopen(ids);
          applySavedSort();
          window.scrollTo(0, y);
          history.replaceState(null, '', new URL(url).pathname + location.hash);
          return { text: bannerText, error: bannerError };
        }

        document.addEventListener('submit', function (event) {
          var form = event.target;
          var post = (form.getAttribute('method') || '').toLowerCase() === 'post';
          if (event.defaultPrevented || !post || !window.fetch || !window.DOMParser || !window.URLSearchParams) {
            try {
              sessionStorage.setItem(SCROLL_KEY, String(window.scrollY));
              sessionStorage.setItem(OPEN_ROWS_KEY, JSON.stringify(openIds()));
            } catch (e) {}
            return;
          }
          event.preventDefault();
          if (form.classList.contains('nn-saving')) { return; }
          var data;
          try { data = new FormData(form, event.submitter || undefined); }
          catch (e) {
            data = new FormData(form);
            if (event.submitter && event.submitter.name) { data.append(event.submitter.name, event.submitter.value); }
          }
          var action = form.getAttribute('action');
          var typed = form.querySelector('input[type=text], input:not([type]), textarea');
          var refocus = typed && document.activeElement && form.contains(document.activeElement);
          form.classList.add('nn-saving');
          toast('Saving...', false, true);
          fetch(form.action, { method: 'POST', body: new URLSearchParams(data), credentials: 'same-origin' })
            .then(function (response) {
              var html = (response.headers.get('Content-Type') || '').indexOf('text/html') === 0;
              if (!response.ok || !html || new URL(response.url).pathname !== location.pathname) {
                // Somewhere else, or not a page: let the browser handle it.
                form.classList.remove('nn-saving');
                if (response.ok && html) { location.href = response.url; return; }
                throw new Error('HTTP ' + response.status);
              }
              return response.text().then(function (page) {
                var result = swap(page, response.url);
                if (refocus) {
                  var again = document.querySelector('form[action="' + action + '"] input[type=text], form[action="' + action + '"] input:not([type]), form[action="' + action + '"] textarea');
                  if (again) { again.focus(); }
                }
                // An earlier sync that failed is retried with this one: follow that too.
                if (/trying again now/i.test(result.text)) { followSync('Saved.'); return; }
                if (result.error) { toast(result.text, true); return; }
                var saved = result.text.replace(/syncing to github in the background\\.?/i, '').trim().replace(/:$/, '.');
                followSync(saved || 'Saved.');
              });
            })
            .catch(function (error) {
              form.classList.remove('nn-saving');
              toast('Not saved (' + error.message + ') - reload the page and try again.', true);
            });
        });

        // A full page load (the first one, or after a normal submit).
        applySavedSort();
        try {
          reopen(JSON.parse(sessionStorage.getItem(OPEN_ROWS_KEY) || '[]'));
          var scrollY = sessionStorage.getItem(SCROLL_KEY);
          if (scrollY !== null) { window.scrollTo(0, parseInt(scrollY, 10) || 0); }
          sessionStorage.removeItem(SCROLL_KEY);
          sessionStorage.removeItem(OPEN_ROWS_KEY);
        } catch (e) {}
      })();
    </script>
    """


def _render_holiday_toggle(holiday_mode: bool) -> str:
    if holiday_mode:
        return """
        <form method='post' action='/holiday-mode/toggle' class='holiday-toggle holiday-on'>
          <input type='hidden' name='enabled' value='false'>
          <span>Holiday mode is <strong>ON</strong> - no new episodes are being generated.</span>
          <button type='submit'>Resume normal generation</button>
        </form>
        """
    return """
    <form method='post' action='/holiday-mode/toggle' class='holiday-toggle'>
      <input type='hidden' name='enabled' value='true'>
      <span>Going away for a while?</span>
      <button class='ghost' type='submit'>Enable holiday mode</button>
    </form>
    """


def _sync_banner_args(status: Optional[str], message: Optional[str], problem: str) -> Tuple[Optional[str], Optional[str]]:
    """The banner to show: what the last click did, or - with nothing to
    report - a sync to GitHub that failed and hasn't been retried yet."""
    if status or not problem:
        return status or None, message or None
    return "err", f"Your latest changes are saved on the dashboard but aren't on GitHub yet: {problem}"


def _render_sync_banner(sync_status: Optional[str], sync_message: Optional[str], home: str = "/") -> str:
    if not sync_status:
        return ""
    css_class = "banner-ok" if sync_status == "ok" else "banner-err"
    label = {"ok": "Saved", "note": "Note"}.get(sync_status, "Sync issue")
    message = html.escape(sync_message or "")
    return f"<div class='banner {css_class}'><strong>{label}:</strong> {message} <a class='dismiss' href='{home}'>dismiss</a></div>"


READING_LIST_SORTS = [("relevance", "Relevance"), ("added", "Date added"), ("published", "Date published"), ("rating", "Your rating"), ("urgency", "Urgency")]


def _render_pool_panel(curation_items: List[object], relevance: Dict[str, float]) -> str:
    rows = "".join(_render_compact_item(item, relevance.get(item.id, 0.0)) for item in curation_items) or "<p class='empty'>No reading-list items yet. Add one above, or use the Firefox capture add-on.</p>"
    sort_buttons = "".join(
        f"<button type='button' class='ghost' data-sort='{key}' aria-pressed='{'true' if key == 'relevance' else 'false'}'>{label}</button>"
        for key, label in READING_LIST_SORTS
    )
    tomorrow = [item for item in curation_items if item.urgency == "tomorrow"]
    stuck = sum(1 for item in tomorrow if not item.full_text)
    tomorrow_note = f" {len(tomorrow)} tagged for tomorrow" + (f", {stuck} without full text (won't air)." if stuck else ".") if tomorrow else ""
    return f"""
    <section class='panel wide'>
      <div class='panel-head'>
        <h2>Reading list</h2>
        <p>{len(curation_items)} item(s).{tomorrow_note} Click a row for notes, rating, or to remove it.</p>
      </div>
      <div class='sort-bar' role='group' aria-label='Sort the reading list'><span class='subtle'>Sort by</span>{sort_buttons}</div>
      <div class='rows' id='reading-list'>{rows}</div>
    </section>
    """


def _render_add_manual_panel() -> str:
    return """
    <section class='panel wide add-panel'>
      <form class='quick-add' method='post' action='/curation/add'>
        <input name='url' type='url' placeholder='Paste a paper URL...' required>
        <select name='urgency'>
          <option value='tomorrow'>Tomorrow</option>
          <option value='this_week' selected>This week</option>
          <option value='general'>General pool</option>
        </select>
        <button type='submit'>Add</button>
      </form>
      <p class='hint'>Title is fetched automatically from the page.</p>
    </section>
    """


def _render_latest_panel(latest: Optional[Dict[str, object]]) -> str:
    if not latest:
        return """
        <section class='panel wide'>
          <div class='panel-head'>
            <h2>Latest digest</h2>
            <p>No archive found yet.</p>
          </div>
        </section>
        """
    ranked_papers = latest["ranked_papers"]
    papers_html = "".join(_render_latest_paper(latest["date"], paper) for paper in ranked_papers)
    return f"""
    <section class='panel wide'>
      <div class='panel-head'>
        <h2>Latest digest</h2>
        <p>{html.escape(str(latest['date']))} &middot; top papers from the most recent run</p>
      </div>
      <div class='stack'>{papers_html}</div>
    </section>
    """


def _render_latest_paper(date: str, paper: object) -> str:
    paper_dict = paper.paper
    title = html.escape(paper_dict.title)
    authors = html.escape(_author_line(paper_dict.authors))
    venue = html.escape(paper_dict.venue or paper_dict.source)
    url = html.escape(paper_dict.url, quote=True)
    abstract = html.escape(_shorten(paper_dict.abstract, 220))
    full_abstract = html.escape(paper_dict.abstract, quote=True)
    authors_csv = html.escape(",".join(paper_dict.authors), quote=True)
    published_at = html.escape(paper_dict.published_at.isoformat(), quote=True)
    doi = html.escape(paper_dict.doi or "", quote=True)
    paper_key = _paper_key(paper_dict)
    keywords = ", ".join(html.escape(keyword) for keyword in paper.matched_keywords) or "none"
    return f"""
    <article class='card'>
      <div class='card-main'>
        <p class='meta'>Score {paper.score:.2f} &middot; matched: {keywords}</p>
        <h3><a href='{url}' target='_blank' rel='noreferrer'>{title}</a></h3>
        <p class='subtle'>{authors} &middot; {venue}</p>
        <p>{abstract}</p>
      </div>
      <div class='card-actions'>
        <form method='post' action='/rate'>
          <input type='hidden' name='date' value='{html.escape(date)}'>
          <input type='hidden' name='paper_key' value='{html.escape(paper_key, quote=True)}'>
          <label>Rate<select name='rating'>{_rating_options()}</select></label>
          <label>Note<input name='note' type='text' placeholder='Short note'></label>
          <button type='submit'>Save rating</button>
        </form>
        <form method='post' action='/curation/add-paper'>
          <input type='hidden' name='title' value='{title}'>
          <input type='hidden' name='url' value='{url}'>
          <input type='hidden' name='paper_identifier' value='{html.escape(paper_dict.identifier or "", quote=True)}'>
          <input type='hidden' name='paper_title' value='{title}'>
          <input type='hidden' name='abstract' value='{full_abstract}'>
          <input type='hidden' name='authors' value='{authors_csv}'>
          <input type='hidden' name='venue' value='{html.escape(paper_dict.venue or paper_dict.source, quote=True)}'>
          <input type='hidden' name='published_at' value='{published_at}'>
          <input type='hidden' name='doi' value='{doi}'>
          <label>Queue<select name='urgency'><option value='tomorrow'>Tomorrow</option><option value='this_week' selected>This week</option><option value='general'>General pool</option></select></label>
          <button type='submit'>Add to reading list</button>
        </form>
      </div>
    </article>
    """


def _render_compact_item(item: object, relevance: float = 0.0) -> str:
    title = html.escape(item.title)
    url = html.escape(item.url, quote=True)
    urgency_label = html.escape(item.urgency.replace("_", " "))
    note = html.escape(item.note or "")
    rating = f"{item.rating:.1f}" if item.rating is not None else ""
    full_text_badge = _full_text_badge(item)
    return f"""
    <details class='row' id='row-{html.escape(item.id, quote=True)}' data-relevance='{relevance:.3f}'
      data-added='{html.escape(item.added_at or "", quote=True)}' data-published='{html.escape(item.published_at or "", quote=True)}'
      data-rating='{rating}' data-urgency='{URGENCY_ORDER.get(item.urgency, len(URGENCY_ORDER))}'>
      <summary>
        <span class='badge badge-{item.urgency}'>{urgency_label}</span>
        {full_text_badge}
        <span class='row-title'>{title}</span>
        <span class='row-dates'>{_row_dates(item)}</span>
      </summary>
      <div class='row-body'>
        <p class='subtle'><a href='{url}' target='_blank' rel='noreferrer'>{url}</a> &middot; {html.escape(item.source)}</p>
        {_full_text_hint(item)}
        <form method='post' action='/curation/update'>
          <input type='hidden' name='item_id' value='{html.escape(item.id, quote=True)}'>
          <label>Urgency<select name='urgency'>
            <option value='tomorrow' {'selected' if item.urgency == 'tomorrow' else ''}>Tomorrow</option>
            <option value='this_week' {'selected' if item.urgency == 'this_week' else ''}>This week</option>
            <option value='general' {'selected' if item.urgency == 'general' else ''}>General pool</option>
          </select></label>
          <label>Note<input name='note' type='text' value='{html.escape(item.note or "", quote=True)}'></label>
          <label>Rating<input name='rating' type='number' min='1' max='5' step='0.5' value='{rating}' placeholder='Optional'></label>
          <button type='submit'>Update</button>
        </form>
        <form method='post' action='/curation/remove'>
          <input type='hidden' name='item_id' value='{html.escape(item.id, quote=True)}'>
          <button class='ghost' type='submit'>Remove</button>
        </form>
        {_fetch_abstract_form(item)}
        {_fetch_full_text_form(item)}
        {f"<p class='note-preview'>{note}</p>" if note else ""}
      </div>
    </details>
    """


def _row_dates(item: object) -> str:
    published = _short_date(item.published_at)
    added = _short_date(item.added_at)
    return " · ".join(part for part in (f"published {published}" if published else "", f"added {added}" if added else "") if part)


def _short_date(value: Optional[str]) -> str:
    try:
        return datetime.fromisoformat((value or "").replace("Z", "+00:00")).strftime("%-d %b %Y")
    except ValueError:
        return ""


def _fetch_abstract_form(item: object) -> str:
    # Only relevant for items that predate automatic add-time enrichment (or
    # where it came up empty) - without an abstract, a this_week/general item
    # can never even compete for a slot, and a tomorrow item is stuck as a
    # thin one-line mention. Once there's an abstract, this is redundant.
    if item.abstract:
        return ""
    return f"""
        <form method='post' action='/curation/fetch-abstract'>
          <input type='hidden' name='item_id' value='{html.escape(item.id, quote=True)}'>
          <button class='ghost' type='submit'>Fetch abstract</button>
        </form>
    """


def _fetch_full_text_form(item: object) -> str:
    if item.full_text:
        return ""
    return f"""
        <form method='post' action='/curation/fetch-full-text'>
          <input type='hidden' name='item_id' value='{html.escape(item.id, quote=True)}'>
          <button class='ghost' type='submit'>Find full text</button>
        </form>
    """


def _full_text_badge(item: object) -> str:
    if item.full_text:
        return "<span class='badge badge-fulltext-yes' title='Full text captured'>Full text ✓</span>"
    if _is_arxiv(item):
        return "<span class='badge badge-fulltext-auto' title='Fetched from arXiv when it is staged for an episode'>Full text: auto</span>"
    return "<span class='badge badge-fulltext-no' title='Papers without full text are never narrated'>No full text yet</span>"


def _full_text_hint(item: object) -> str:
    if item.full_text:
        return ""
    if _is_arxiv(item):
        return "<p class='subtle fulltext-hint'>The full text is fetched from arXiv automatically when this is staged for an episode.</p>"
    return (
        "<p class='subtle fulltext-hint'>Papers without full text are never narrated. <strong>Find full text</strong> checks "
        "for an open-access copy (arXiv, PubMed Central) - open-access papers also get it automatically when staged. "
        "For a paywalled paper, open it above, log in via your institution, then click the Your Science Daily extension's "
        "<strong>Capture full text</strong> button while viewing the article.</p>"
    )


def _is_arxiv(item: object) -> bool:
    return bool(paper_refs(curation_item_to_paper(item, require_content=False)).arxiv_id)


BOOKMARKLETS = [
    ("capture-bookmarklet", "NN capture", "Capture full text",
     "On a paper's full-text page (logged in, if it's paywalled): sends the page's text to the reading-list paper it belongs to."),
    ("add-paper-bookmarklet", "NN add", "Add paper",
     "Adds the page you're on to the reading list (General), with its full text if the page shows it."),
]


def _bookmarklet_code(template: str, dashboard_url: str, password: str) -> str:
    """mobile/*.example.js with this dashboard's address and password filled
    in, minified like mobile/build-bookmarklet.js does it."""
    def js_string(value: str) -> str:
        return json.dumps(value)

    source = re.sub(r'var DASHBOARD_URL = ".*?";', lambda _: f"var DASHBOARD_URL = {js_string(dashboard_url)};", template)
    source = re.sub(r'var PASSWORD = ".*?";', lambda _: f"var PASSWORD = {js_string(password)};", source)
    without_comments = "\n".join(line for line in source.splitlines() if not line.strip().startswith("//"))
    minified = re.sub(r"\s+", " ", without_comments).strip()
    # Same characters JavaScript's encodeURIComponent leaves alone.
    return "javascript:" + quote(minified, safe="-_.!~*'()")


def _render_bookmarklets_page(dashboard_url: str, password: str) -> str:
    mobile_dir = Path(__file__).resolve().parents[2] / "mobile"
    cards = []
    for name, short_name, label, purpose in BOOKMARKLETS:
        template_path = mobile_dir / f"{name}.example.js"
        if not template_path.exists():
            continue
        code = _bookmarklet_code(template_path.read_text(encoding="utf-8"), dashboard_url, password)
        cards.append(f"""
        <section class='panel wide'>
          <h2>{html.escape(label)} <span class='subtle'>- name it <strong>{html.escape(short_name)}</strong></span></h2>
          <p>{html.escape(purpose)}</p>
          <textarea readonly rows='4' id='{name}'>{html.escape(code)}</textarea>
          <p><button type='button' onclick="copyCode('{name}', this)">Copy</button></p>
        </section>
        """)
    return "\n".join([
        "<!doctype html>",
        "<html lang='en'>",
        "<head>",
        "<meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        "<title>Your Science Daily bookmarklets</title>",
        _dashboard_styles(),
        "<style> textarea { width: 100%; font: 12px ui-monospace, monospace; } .steps li { margin: 6px 0; } </style>",
        "</head>",
        "<body>",
        "<div class='page'>",
        "<header class='hero'><div><p class='eyebrow'><a href='/'>Your Science Daily dashboard</a></p><h1>Phone bookmarklets</h1></div></header>",
        "<main class='grid'>",
        """
        <section class='panel wide'>
          <h2>Installing in Firefox on Android</h2>
          <ol class='steps'>
            <li>Open this page on your phone, and tap <strong>Copy</strong> under the bookmarklet you want.</li>
            <li>Bookmark any page (menu &#8942; &rarr; the star), then open <strong>Bookmarks</strong>, tap &#8942; next to the new
                bookmark &rarr; <strong>Edit</strong>.</li>
            <li>Name it as shown below, replace its URL with what you copied, and save.</li>
            <li>To use it: on a paper's page, tap the address bar, type the name (e.g. <em>NN</em>), and tap the bookmark in the
                suggestions. A message confirms what happened.</li>
          </ol>
          <p class='subtle'>They carry this dashboard's password, so don't share them. If the password changes, install them
          again from this page. The Your Science Daily app's share sheet does the same: share a paper's PDF, or its text
          (long-press &rarr; Select all &rarr; Share).</p>
        </section>
        """,
        *cards,
        "</main>",
        "</div>",
        """
        <script>
          function copyCode(id, button) {
            var field = document.getElementById(id);
            field.select();
            var done = function () { button.textContent = 'Copied'; };
            if (navigator.clipboard) { navigator.clipboard.writeText(field.value).then(done, function () { document.execCommand('copy'); done(); }); }
            else { document.execCommand('copy'); done(); }
          }
        </script>
        """,
        "</body>",
        "</html>",
    ])


def _render_episode_settings_panel(settings: Optional[Dict[str, object]]) -> str:
    if not settings:
        return ""
    limits = settings["limits"]

    def field(name: str, label: str) -> str:
        return (
            f"<label>{label}<input name='{name}' type='number' required min='{limits[name]['min']}' "
            f"max='{limits[name]['max']}' value='{settings[name]}'></label>"
        )

    def narrator_field(role: Dict[str, str]) -> str:
        chosen = settings["narrators"].get(role["id"], "")
        options = [f"<option value=''{' selected' if not chosen else ''}>Rotate daily</option>"]
        options += [
            f"<option value='{html.escape(voice['id'])}'{' selected' if voice['id'] == chosen else ''}>{html.escape(voice['label'])}</option>"
            for voice in settings["voices"]
        ]
        return f"<label>{html.escape(role['label'])}<select name='narrator_{role['id']}'>{''.join(options)}</select></label>"

    narrator_fields = "".join(narrator_field(role) for role in settings["narrator_roles"])
    schedule = settings["schedule"]
    next_date = date.fromisoformat(settings["next_episode_date"])
    samples = "".join(
        f"<div class='sample'><span>{html.escape(voice['label'])}</span>"
        f"<audio controls preload='none' src='/voice-samples/{html.escape(voice['id'])}.mp3'></audio></div>"
        for voice in settings["voices"] if voice["sample"]
    )
    overrun = ""
    if settings["estimated_minutes"] > settings["target_minutes"]:
        overrun = f" That many papers don't fit in {settings['target_minutes']} minutes - expect about {settings['estimated_minutes']}."
    return f"""
    <section class='panel wide'>
      <div class='panel-head'>
        <h2>Episode format</h2>
        <p>Applies from the next episode.</p>
      </div>
      <form method='post' action='/episode-settings'>
        <div class='settings-form'>
          {field("detailed_papers", "In-depth papers")}
          {field("brief_papers", "Quick mentions")}
          {field("target_minutes", "Target length (minutes)")}
          {field("preprint_percent", "Preprints, at most about (%)")}
        </div>
        <div class='settings-form'>{narrator_fields}</div>
        <div class='settings-form'>
          <label>An episode every ... days<input name='every_days' type='number' required min='{schedule['limits']['min']}' max='{schedule['limits']['max']}' value='{schedule['every_days']}'></label>
          <label>Weekends<select name='weekends'>
            <option value='true'{' selected' if schedule['weekends'] else ''}>Include Saturday and Sunday</option>
            <option value='false'{'' if schedule['weekends'] else ' selected'}>Weekdays only</option>
          </select></label>
        </div>
        <p><button type='submit'>Save</button></p>
      </form>
      <p class='hint'>About {settings['minutes_per_detailed_paper']} minutes per in-depth paper.{overrun}
      Only papers with full text are included, so on a thin day an episode runs shorter.
      The preprint share is a soft limit: a clearly more relevant preprint can still take a published paper's place, and preprints fill in when there aren't enough published papers.
      Episodes come out {html.escape(settings['schedule_description'])}; the next one is due {next_date:%A %d %B}.</p>
      <details class='samples' id='voice-samples'>
        <summary>Listen to the voices</summary>
        {samples}
      </details>
    </section>
    """


def _handle_rate(data_dir: Path, form: Dict[str, str]) -> Optional[tuple]:
    feedback = load_feedback(data_dir)
    paper_key = form.get("paper_key", "").strip()
    rating = _optional_float(form.get("rating"))
    if not paper_key or rating is None:
        return None
    feedback = update_feedback_from_ratings(feedback, {paper_key: rating})
    save_feedback(data_dir, feedback)
    return paper_key, rating


def _handle_add_paper(data_dir: Path, form: Dict[str, str]) -> None:
    title = form.get("title", "").strip()
    url = form.get("url", "").strip()
    if not title and url:
        title = fetch_page_title(url) or url
    if not title or not url:
        return
    authors_csv = form.get("authors", "")
    add_paper_to_curation(
        data_dir=data_dir,
        paper=_LightPaper(
            title=title,
            url=url,
            identifier=form.get("paper_identifier") or None,
            abstract=form.get("abstract", ""),
            authors=[name for name in authors_csv.split(",") if name],
            venue=form.get("venue") or None,
            published_at=form.get("published_at") or None,
            doi=form.get("doi") or None,
        ),
        urgency=form.get("urgency", "general"),
        note=form.get("note", ""),
        source=form.get("source", "manual"),
    )


@dataclass
class _LightPaper:
    title: str
    url: str
    identifier: Optional[str] = None
    abstract: str = ""
    authors: Optional[List[str]] = None
    venue: Optional[str] = None
    published_at: Optional[str] = None
    doi: Optional[str] = None


def _read_form(handler: BaseHTTPRequestHandler) -> Dict[str, str]:
    length = int(handler.headers.get("Content-Length", "0") or 0)
    raw = handler.rfile.read(length).decode("utf-8") if length else ""
    parsed = parse_qs(raw, keep_blank_values=True)
    # Checkbox groups send one value per ticked box: kept comma-joined.
    return {key: ",".join(values) if key in _MULTI_VALUE_FIELDS else values[-1] if values else "" for key, values in parsed.items()}


_MULTI_VALUE_FIELDS = {"openalex_field"}


def _paper_key(paper: object) -> str:
    return _first_present(getattr(paper, "identifier", None), getattr(paper, "doi", None), getattr(paper, "url", None), getattr(paper, "title", None))


def _paper_key_from_dict(paper: Dict[str, object]) -> str:
    return _first_present(paper.get("identifier"), paper.get("doi"), paper.get("url"), paper.get("title"))


def _first_present(*values: object) -> str:
    # identifier > doi > url > title - one of the values preferences.py
    # indexes aired papers by, so a rating stored under this key is found.
    for value in values:
        if value:
            return str(value)
    return ""


def _author_line(authors: List[str]) -> str:
    if not authors:
        return "Unknown authors"
    first_author = authors[0]
    return f"{first_author} et al." if len(authors) > 1 else first_author


def _shorten(text: str, limit: int = 200) -> str:
    cleaned = " ".join(text.split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1].rstrip() + "…"


def _rating_options() -> str:
    return "".join(f"<option value='{value}'>{value}</option>" for value in ["", 1, 2, 3, 4, 5])


def _optional_float(value: Optional[str]) -> Optional[float]:
    if value is None or not str(value).strip():
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _optional_int(value: Optional[str]) -> Optional[int]:
    if value is None or not str(value).strip():
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _looks_like_date(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _dashboard_styles() -> str:
    return """
    <style>
      :root {
        color-scheme: light;
        --bg: #f4efe7;
        --panel: #fffaf2;
        --panel-strong: #ffffff;
        --text: #102027;
        --muted: #5d6a72;
        --line: #d9cec0;
        --accent: #0f766e;
        --accent-2: #b45309;
        --shadow: 0 18px 40px rgba(16, 32, 39, 0.08);
      }
      * { box-sizing: border-box; }
      body {
        margin: 0;
        font-family: "Avenir Next", "Segoe UI", "Trebuchet MS", sans-serif;
        color: var(--text);
        background:
          radial-gradient(circle at top left, rgba(15, 118, 110, 0.10), transparent 28%),
          radial-gradient(circle at top right, rgba(180, 83, 9, 0.10), transparent 24%),
          linear-gradient(180deg, #f8f4ec 0%, #efe7d9 100%);
      }
      a { color: var(--accent); text-decoration: none; }
      .page { max-width: 1000px; margin: 0 auto; padding: 32px 20px 60px; }
      .hero { padding: 8px 6px 8px; display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; }
      .holiday-toggle { display: flex; align-items: center; gap: 10px; font-size: 0.85rem; color: var(--muted); }
      .holiday-toggle button { white-space: nowrap; padding: 8px 14px; }
      .holiday-toggle.holiday-on { padding: 8px 14px; border-radius: 12px; background: rgba(180, 83, 9, 0.14); color: #7c3d09; }
      .holiday-toggle.holiday-on span { font-size: 0.88rem; }
      .eyebrow { text-transform: uppercase; letter-spacing: .14em; font-size: 12px; color: var(--accent-2); margin: 0 0 6px; }
      h1, h2, h3 { font-family: "Georgia", "Iowan Old Style", serif; margin: 0; }
      h1 { font-size: clamp(1.6rem, 4vw, 2.4rem); }
      .grid { display: grid; grid-template-columns: repeat(12, minmax(0, 1fr)); gap: 18px; margin-top: 12px; }
      .panel { grid-column: span 12; background: rgba(255,255,255,0.5); border: 1px solid rgba(217, 206, 192, 0.9); border-radius: 20px; padding: 18px 20px; box-shadow: var(--shadow); backdrop-filter: blur(4px); }
      .panel.wide { grid-column: span 12; }
      .add-panel { background: var(--panel-strong); }
      .panel-head { display: flex; justify-content: space-between; gap: 16px; align-items: baseline; margin-bottom: 12px; }
      .panel-head p { margin: 0; color: var(--muted); }
      .stack { display: grid; gap: 14px; }
      .rows { display: grid; gap: 8px; }
      .quick-add { display: flex; gap: 10px; align-items: center; }
      .quick-add input[type=url] { flex: 1; }
      .hint { margin: 8px 0 0; color: var(--muted); font-size: 0.85rem; }
      .banner { grid-column: 1 / -1; padding: 10px 16px; border-radius: 12px; margin-bottom: 6px; font-size: 0.92rem; }
      .banner-ok { background: rgba(15, 118, 110, 0.14); color: #0f4a44; }
      .banner-err { background: rgba(180, 83, 9, 0.16); color: #7c3d09; }
      .banner .dismiss { float: right; text-decoration: underline; }
      .row { background: var(--panel-strong); border: 1px solid var(--line); border-radius: 12px; padding: 4px 14px; }
      .row summary { cursor: pointer; padding: 8px 0; display: flex; gap: 10px; align-items: center; list-style: none; }
      .row summary::-webkit-details-marker { display: none; }
      .row-title { font-size: 1rem; }
      .row-dates { margin-left: auto; flex-shrink: 0; font-size: 0.78rem; color: var(--muted); white-space: nowrap; }
      .sort-bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 10px; }
      .sort-bar .subtle { margin-right: 4px; }
      .sort-bar button { padding: 4px 12px; font-size: 0.85rem; }
      .sort-bar button[aria-pressed='true'] { background: var(--accent, #0f766e); color: #fff; border-color: transparent; }
      @media (max-width: 640px) { .row summary { flex-wrap: wrap; } .row-dates { margin-left: 0; width: 100%; } }
      .badge { font-size: 0.72rem; text-transform: uppercase; letter-spacing: .06em; padding: 3px 9px; border-radius: 999px; background: #efe7da; color: var(--muted); flex-shrink: 0; }
      .badge-tomorrow { background: rgba(180, 83, 9, 0.16); color: #7c3d09; }
      .badge-this_week { background: rgba(15, 118, 110, 0.14); color: #0f4a44; }
      .badge-fulltext-yes { background: rgba(15, 118, 110, 0.14); color: #0f4a44; }
      .badge-fulltext-no { background: rgba(180, 40, 40, 0.14); color: #7c2020; }
      .badge-fulltext-auto { background: rgba(15, 118, 110, 0.08); color: #0f4a44; }
      .settings-form { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; align-items: end; margin-bottom: 12px; }
      .samples summary { cursor: pointer; color: var(--accent); margin-top: 8px; }
      .sample { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 8px 0; flex-wrap: wrap; }
      .sample audio { height: 36px; }
      .row-body { padding: 4px 0 14px; display: grid; gap: 10px; }
      .note-preview { margin: 0; color: var(--muted); }
      .fulltext-hint { font-size: 0.85rem; }
      .card { display: grid; grid-template-columns: 1.6fr 1fr; gap: 18px; padding: 16px; background: var(--panel-strong); border: 1px solid var(--line); border-radius: 18px; }
      .card h3 { font-size: 1.1rem; margin-top: 4px; }
      .meta { font-size: 0.8rem; text-transform: uppercase; letter-spacing: .07em; color: var(--accent-2); margin: 0; }
      .subtle { color: var(--muted); }
      .empty { color: var(--muted); font-style: italic; }
      .card-actions form { display: grid; gap: 8px; margin-bottom: 10px; }
      label { display: grid; gap: 6px; font-size: 0.9rem; color: var(--muted); }
      input, select, textarea, button { font: inherit; }
      input, select, textarea {
        border: 1px solid var(--line);
        border-radius: 10px;
        padding: 9px 11px;
        background: #fff;
        color: var(--text);
      }
      button {
        display: inline-flex;
        justify-content: center;
        align-items: center;
        gap: 8px;
        border: 0;
        border-radius: 999px;
        padding: 10px 16px;
        background: linear-gradient(135deg, var(--accent), #115e59);
        color: white;
        cursor: pointer;
      }
      button.ghost { background: #efe7da; color: var(--text); }
      @media (max-width: 720px) {
        .card { grid-template-columns: 1fr; }
        .quick-add { flex-direction: column; align-items: stretch; }
        .settings-form { grid-template-columns: 1fr; }
      }
    </style>
    """
