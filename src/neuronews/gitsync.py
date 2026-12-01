from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

TIMEOUT_SECONDS = 20


@dataclass(frozen=True)
class SyncResult:
    ok: bool
    detail: str


def sync_files(repo_root: Path, files: List[Path], message: str) -> SyncResult:
    if not (repo_root / ".git").exists():
        return SyncResult(ok=False, detail="Not a git repository; changes saved locally only.")

    existing = [str(path) for path in files if path.exists()]
    if not existing:
        return SyncResult(ok=False, detail="No data files to sync.")

    remote = _run(repo_root, ["remote", "get-url", "origin"])
    if not remote.ok:
        return SyncResult(ok=False, detail="No 'origin' git remote configured; changes saved locally only.")

    add_result = _run(repo_root, ["add", *existing])
    if not add_result.ok:
        return SyncResult(ok=False, detail=f"git add failed: {add_result.detail}")

    diff_result = _run(repo_root, ["diff", "--cached", "--quiet"])
    if diff_result.ok:
        # Nothing new - but an earlier commit whose push failed is still
        # waiting here; push it now rather than report "nothing to sync".
        ahead = _run(repo_root, ["rev-list", "--count", "@{u}..HEAD"])
        if not ahead.ok or ahead.detail in ("", "0"):
            return SyncResult(ok=True, detail="Nothing to sync (no changes).")
    else:
        commit_result = _run(repo_root, [*_identity_args(), "commit", "-m", message])
        if not commit_result.ok:
            return SyncResult(ok=False, detail=f"git commit failed: {commit_result.detail}")

    push_result = _run(repo_root, ["push"])
    if push_result.ok:
        return SyncResult(ok=True, detail="Synced to GitHub.")

    pull_result = _run(repo_root, ["pull", "--rebase"])
    if not pull_result.ok:
        return SyncResult(ok=False, detail=f"Committed locally, but push was rejected and rebase failed: {pull_result.detail}")

    retry_result = _run(repo_root, ["push"])
    if retry_result.ok:
        return SyncResult(ok=True, detail="Synced to GitHub (after rebase).")
    return SyncResult(ok=False, detail=f"Committed locally, but push still failed: {retry_result.detail}")


class BackgroundSync:
    """Commits and pushes after the reply instead of before it.

    A push takes seconds on Render; a dashboard click or an app tap
    shouldn't wait for it. request() returns at once, and a worker thread
    syncs a moment later, so several quick changes become one commit.
    Nothing is hidden: if a sync fails, the next request() - and status(),
    which the dashboard shows - says so, and the next change tries again
    (an unpushed commit is pushed then too). `lock` is the one the dashboard
    pulls under, so a pull never runs halfway through a commit."""

    def __init__(self, sync: Callable[[str], SyncResult], lock: threading.Lock, delay_seconds: float = 1.0):
        self._sync = sync
        self._lock = lock
        self._delay = delay_seconds
        self._messages: List[str] = []
        self._busy = False
        self._last: Optional[SyncResult] = None
        self._changed = threading.Condition()
        self._thread: Optional[threading.Thread] = None

    def request(self, message: str) -> SyncResult:
        with self._changed:
            self._messages.append(message)
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="neuronews-sync", daemon=True)
                self._thread.start()
            self._changed.notify_all()
            last = self._last
        if last is not None and not last.ok:
            return SyncResult(ok=False, detail=f"Saved on the dashboard, but the last sync to GitHub failed - trying again now. ({last.detail})")
        return SyncResult(ok=True, detail="Syncing to GitHub in the background.")

    def status(self) -> Dict[str, object]:
        with self._changed:
            last = self._last
            return {
                "pending": bool(self._messages) or self._busy,
                "ok": last.ok if last else True,
                "detail": last.detail if last else "",
            }

    def wait(self, timeout_seconds: float = 30.0) -> bool:
        """Until nothing is waiting to sync (tests; a clean shutdown)."""
        deadline = time.monotonic() + timeout_seconds
        with self._changed:
            while self._messages or self._busy:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._changed.wait(left)
        return True

    def _work(self) -> None:
        while True:
            with self._changed:
                while not self._messages:
                    self._changed.wait()
                self._busy = True
            time.sleep(self._delay)  # Let a burst of clicks become one commit.
            with self._changed:
                messages, self._messages = self._messages, []
            unique = list(dict.fromkeys(messages))
            message = unique[0] if len(unique) == 1 else "NeuroNews: dashboard changes\n\n" + "\n".join(f"- {m}" for m in unique)
            try:
                with self._lock:
                    result = self._sync(message)
            except Exception as exc:  # A bug here mustn't kill the worker silently.
                result = SyncResult(ok=False, detail=f"{exc.__class__.__name__}: {exc}")
            if not result.ok:
                print(f"NeuroNews: sync to GitHub failed: {result.detail}", file=sys.stderr, flush=True)
            with self._changed:
                self._last = result
                self._busy = bool(self._messages)
                self._changed.notify_all()


def pull_latest(repo_root: Path) -> SyncResult:
    """Best-effort fetch+fast-forward so the dashboard reflects whatever the
    cloud workflows have committed (tomorrow's preview, consumed curation items,
    ratings, etc.) without you having to remember to `git pull` yourself. Uses
    --ff-only deliberately: this runs silently on every page load with nobody
    watching, so it must never attempt a merge/rebase that could produce a
    conflict - if it can't cleanly fast-forward, it just leaves the working
    tree untouched and the caller renders whatever local state already exists."""
    if not (repo_root / ".git").exists():
        return SyncResult(ok=False, detail="Not a git repository.")
    remote = _run(repo_root, ["remote", "get-url", "origin"])
    if not remote.ok:
        return SyncResult(ok=False, detail="No 'origin' git remote configured.")
    pull_result = _run(repo_root, ["pull", "--ff-only"])
    if pull_result.ok:
        return SyncResult(ok=True, detail=pull_result.detail or "Already up to date.")
    return SyncResult(ok=False, detail=f"Could not fast-forward: {pull_result.detail}")


def _identity_args() -> List[str]:
    # Passed as per-invocation `-c` overrides (not written to any config
    # file) so a commit works even with no git identity configured at all -
    # true on a fresh container (e.g. this dashboard hosted on Render),
    # unlike a personal machine that already has ~/.gitconfig set up.
    # Override via env vars if you'd rather commits be attributed to you.
    name = os.getenv("NEURONEWS_GIT_USER_NAME", "Your Science Daily dashboard")
    email = os.getenv("NEURONEWS_GIT_USER_EMAIL", "neuronews-dashboard@users.noreply.github.com")
    return ["-c", f"user.name={name}", "-c", f"user.email={email}"]


def _run(repo_root: Path, args: List[str]) -> SyncResult:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        return SyncResult(ok=False, detail=str(exc))
    if completed.returncode != 0:
        return SyncResult(ok=False, detail=(completed.stderr or completed.stdout or "unknown error").strip()[:300])
    return SyncResult(ok=True, detail=completed.stdout.strip())
