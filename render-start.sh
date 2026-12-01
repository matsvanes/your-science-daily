#!/usr/bin/env bash
# Render's blueprint deploy does NOT check this out as a normal git clone -
# there's no "origin" remote to patch credentials into (confirmed: `git
# remote set-url origin` fails with "No such remote 'origin'"). So instead of
# relying on whatever Render's build gave us, do our own real git clone into
# a scratch directory with the token baked into the URL, and run the
# dashboard against THAT - giving it a fully normal repo with a working
# origin remote and branch tracking, independent of Render's own checkout.
#
# Render only waits so long for the port to open, so the clone must fail
# fast and say why - never wait for a password prompt that can't come (a
# GITHUB_TOKEN that GitHub no longer accepts) or a GitHub that doesn't answer.
set -euo pipefail
export GIT_TERMINAL_PROMPT=0

REPO_DIR="/tmp/neuronews-repo"

fail() {
  echo "render-start: $1" >&2
  echo "render-start: check GITHUB_TOKEN and GITHUB_REPO under Environment on Render. A token regenerated on GitHub gets a new value - paste that in. See SETUP.md, step 4." >&2
  exit 1
}

if [ -n "${GITHUB_TOKEN:-}" ] && [ -n "${GITHUB_REPO:-}" ]; then
  REMOTE_URL="https://${GITHUB_TOKEN}@github.com/${GITHUB_REPO}.git"
  if [ ! -d "$REPO_DIR/.git" ]; then
    echo "render-start: cloning ${GITHUB_REPO}"
    # --filter=blob:none: every commit, but only the files of the latest one
    # (older versions come on demand) - the full history of data/ and out/
    # is tens of MB and slow to clone, and Render stops waiting for the port.
    timeout 120 git clone --quiet --single-branch --filter=blob:none "$REMOTE_URL" "$REPO_DIR" || fail "couldn't clone ${GITHUB_REPO} (git exit $?)."
  else
    # Re-used across a restart within the same instance (unusual on the free
    # tier, but harmless either way) - refresh the token and snap to
    # origin/main rather than trusting whatever local state is still there,
    # since every real change is already pushed immediately by sync_files.
    git -C "$REPO_DIR" remote set-url origin "$REMOTE_URL"
    timeout 120 git -C "$REPO_DIR" fetch --quiet origin || fail "couldn't fetch ${GITHUB_REPO} (git exit $?)."
    git -C "$REPO_DIR" reset --hard origin/main
  fi
  echo "render-start: cloned in ${SECONDS}s; starting the dashboard"
  cd "$REPO_DIR"
else
  echo "render-start: GITHUB_TOKEN or GITHUB_REPO isn't set - the dashboard can't save anything." >&2
fi

exec neuronews serve --host 0.0.0.0 --port "${PORT:-8765}"
