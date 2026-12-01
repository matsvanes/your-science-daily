"""Keys and model choices for the GitHub Actions runs, set from the dashboard
or the app instead of GitHub's settings pages.

The episode is made by GitHub Actions (daily.yml, preview.yml), which read
API keys from the repository's Actions secrets and model choices from its
Actions variables. The dashboard writes both through GitHub's REST API with
its own GITHUB_TOKEN (the one it already pushes the reading list with).
Secrets are encrypted for the repository before they leave the dashboard
(as GitHub requires) and can't be read back - not by the dashboard either -
so all it ever shows is whether one is set, and since when.

The token needs, besides "Contents: read and write", the repository
permissions "Secrets: read and write" and "Variables: read and write"
(fine-grained token) - or the "repo" scope (classic token). Without them
the page says so.

Only the names in SETTINGS can be written.
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Tuple

API = "https://api.github.com"
_TIMEOUT = 20


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    base_url: str
    # What to start with; "" where the provider renames its models too often.
    default_model: str
    key_url: str
    models_url: str
    note: str


# OpenAI-compatible chat APIs that write the script and screen papers.
PROVIDERS: List[Provider] = [
    Provider(
        "openrouter", "OpenRouter (free models)", "https://openrouter.ai/api/v1", "nvidia/nemotron-3.5-super-vl:free",
        "https://openrouter.ai/settings/keys", "https://openrouter.ai/models?max_price=0",
        "Free models end in ':free'. Free use is rate-limited, which a daily episode stays well within.",
    ),
    Provider(
        "groq", "Groq (free tier)", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile",
        "https://console.groq.com/keys", "https://console.groq.com/docs/models",
        "Fast, with a free tier; its per-minute token limits can make long episodes wait.",
    ),
    Provider(
        "gemini", "Google Gemini (free tier)", "https://generativelanguage.googleapis.com/v1beta/openai", "",
        "https://aistudio.google.com/apikey", "https://ai.google.dev/gemini-api/docs/models",
        "Has a free tier; Google renames its models every few months - pick a current 'flash' model.",
    ),
    Provider(
        "openai", "OpenAI (paid)", "https://api.openai.com/v1", "",
        "https://platform.openai.com/api-keys", "https://platform.openai.com/docs/models",
        "Paid per use.",
    ),
]
CUSTOM_PROVIDER = "custom"


@dataclass(frozen=True)
class Setting:
    name: str
    label: str
    secret: bool
    group: str
    help: str


GROUPS: Dict[str, str] = {
    "llm": "Script writer and paper screener (LLM)",
    "openalex": "OpenAlex (optional)",
    "voice": "Backup voices (optional)",
    "podcast": "Podcast feed",
}
SETTINGS: List[Setting] = [
    Setting("OPENAI_API_KEY", "API key", True, "llm", "From your LLM provider (link above). Required: without it no episode is made."),
    Setting("OPENAI_BASE_URL", "API address", False, "llm", "Filled in by the provider choice."),
    Setting("OPENAI_MODEL", "Model", False, "llm", "The model's id at that provider."),
    Setting("NEURONEWS_FALLBACK_MODELS", "Backup models", False, "llm",
            "Comma-separated, tried in order when the model fails. Empty on OpenRouter means two free defaults."),
    Setting("OPENALEX_API_KEY", "OpenAlex API key", True, "openalex",
            "Free from https://openalex.org/settings/api. Adds same-day preprints with full text, and researchers and citations through OpenAlex."),
    Setting("NEURONEWS_TTS_API_KEY", "Voice API key", True, "voice",
            "Episodes are read by Kokoro, a free voice model that runs in the GitHub Actions job - no key needed. A key here (OpenAI-compatible text-to-speech) is only used if Kokoro fails; without one, Microsoft Edge's free voices step in."),
    Setting("NEURONEWS_TTS_BASE_URL", "Voice API address", False, "voice", "Empty means OpenAI (https://api.openai.com/v1)."),
    Setting("OPENAI_TTS_MODEL", "Voice model", False, "voice", "Empty means gpt-4o-mini-tts."),
    Setting("NEURONEWS_PODCAST_TITLE", "Podcast title", False, "podcast",
            "Your podcast's name - the narrator says it at the start of every episode. Empty means \"Your Science Daily\"."),
    Setting("NEURONEWS_PODCAST_EMAIL", "Contact email", False, "podcast", "Shown in the podcast feed; Spotify asks for one."),
]
_BY_NAME = {setting.name: setting for setting in SETTINGS}


class SettingsError(Exception):
    """Something the person can act on - said in plain words."""


def repo() -> str:
    return os.getenv("GITHUB_REPO", "").strip()


def problem(password_set: bool) -> str:
    """Why keys can't be set from here, or ""."""
    if not password_set:
        return "Set a dashboard password (NEURONEWS_DASHBOARD_PASSWORD on Render) first - keys can only be changed on a protected dashboard."
    if not os.getenv("GITHUB_TOKEN") or not repo():
        return "This dashboard has no GITHUB_TOKEN / GITHUB_REPO, so it can't reach the repository's settings. Set them on Render (see SETUP.md)."
    return ""


def status() -> Dict[str, object]:
    """{"secrets": {name: updated_at}, "variables": {name: value}} for the
    names in SETTINGS."""
    secrets = _get_all("actions/secrets", "secrets")
    variables = _get_all("actions/variables", "variables")
    return {
        "secrets": {s["name"]: s.get("updated_at", "") for s in secrets if s.get("name") in _BY_NAME},
        "variables": {v["name"]: v.get("value", "") for v in variables if v.get("name") in _BY_NAME},
    }


def save(values: Mapping[str, str], current_variables: Mapping[str, str]) -> List[str]:
    """Writes the non-empty secrets and every variable that changed (an
    empty variable is removed). Returns the labels of what changed."""
    changed = []
    for name, value in values.items():
        setting = _BY_NAME.get(name)
        if setting is None:
            raise SettingsError(f"{name} isn't something that can be set here.")
        value = value.strip()
        if setting.secret:
            if value:
                set_secret(name, value)
                changed.append(setting.label)
        elif value != current_variables.get(name, ""):
            if value:
                _set_variable(name, value, exists=name in current_variables)
            elif name in current_variables:
                _request("DELETE", f"actions/variables/{name}")
            changed.append(setting.label)
    return changed


def set_secret(name: str, value: str) -> None:
    from nacl import encoding, public

    key = _request("GET", "actions/secrets/public-key")
    sealed = public.SealedBox(public.PublicKey(key["key"].encode(), encoding.Base64Encoder())).encrypt(value.encode())
    _request("PUT", f"actions/secrets/{name}", {"encrypted_value": base64.b64encode(sealed).decode(), "key_id": key["key_id"]})


def provider_for(base_url: str) -> str:
    base_url = (base_url or "").rstrip("/")
    return next((p.id for p in PROVIDERS if p.base_url == base_url), CUSTOM_PROVIDER if base_url else PROVIDERS[0].id)


def test_llm(base_url: str, api_key: str, model: str) -> Optional[str]:
    """None if the model answers a one-word request with this key; else
    what went wrong."""
    from .llm_client import _CallFailed, RateLimited, _post_once

    body = {"model": model, "messages": [{"role": "user", "content": "Reply with the single word: ready"}], "max_tokens": 20}
    if "openrouter.ai" in base_url:
        body["reasoning"] = {"enabled": False}
    try:
        _post_once(base_url.rstrip("/"), api_key, body, timeout_seconds=60)
    except RateLimited:
        return None  # The key and model work; the provider is just busy.
    except _CallFailed as exc:
        return str(exc)[:300]
    return None


def _set_variable(name: str, value: str, exists: bool) -> None:
    if exists:
        _request("PATCH", f"actions/variables/{name}", {"name": name, "value": value})
    else:
        _request("POST", "actions/variables", {"name": name, "value": value})


def _get_all(path: str, key: str) -> List[dict]:
    found, page = [], 1
    while True:
        data = _request("GET", f"{path}?per_page=100&page={page}")
        found += data.get(key) or []
        if len(found) >= data.get("total_count", 0) or not data.get(key):
            return found
        page += 1


def _request(method: str, path: str, body: Optional[dict] = None) -> dict:
    token, name = os.getenv("GITHUB_TOKEN", ""), repo()
    if not token or not name:
        raise SettingsError("This dashboard has no GITHUB_TOKEN / GITHUB_REPO set.")
    request = urllib.request.Request(
        f"{API}/repos/{name}/{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "neuronews-dashboard",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
            text = response.read().decode()
            return json.loads(text) if text.strip() else {}
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 404):
            raise SettingsError(_refusal(exc, method, path, token)) from None
        raise SettingsError(f"GitHub answered HTTP {exc.code} - try again in a moment.") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SettingsError(f"Couldn't reach GitHub ({exc.__class__.__name__}) - try again in a moment.") from None


def _refusal(exc: urllib.error.HTTPError, method: str, path: str, token: str) -> str:
    """Why GitHub said no, as precisely as GitHub's answer allows: which
    request, the permission it wanted (fine-grained tokens get it in a
    header), and which kind of token this is - never the token itself."""
    what = path.split("?")[0]
    if what == "actions/secrets/public-key":
        doing = "reading the key secrets are encrypted with"
    elif what.startswith("actions/secrets"):
        doing = "listing the Actions secrets" if method == "GET" else "saving an Actions secret"
    elif what.startswith("actions/variables"):
        doing = "listing the Actions variables" if method == "GET" else "saving an Actions variable"
    else:
        doing = f"{method} {what}"
    headers = exc.headers or {}
    wanted = (headers.get("X-Accepted-GitHub-Permissions") or "").strip()
    try:
        said = json.loads(exc.read().decode() or "{}").get("message", "")
    except Exception:  # No body, or not JSON: the rest still says enough.
        said = ""
    parts = [f"GitHub refused {doing} (HTTP {exc.code}{': ' + said if said else ''})."]
    if token.startswith("github_pat_"):
        if wanted:
            needed = "; or ".join(
                ", ".join(f"{p.split('=')[0].replace('_', ' ').capitalize()}: {p.split('=')[-1]}" for p in option.split(","))
                for option in wanted.split(";")
            )
            parts.append(f"GitHub says the token needs {needed}.")
        parts.append(
            "The dashboard's GITHUB_TOKEN is a fine-grained token: at github.com/settings/personal-access-tokens, open the token "
            f"that's set on Render, check it can access {repo()} and has the repository permissions 'Secrets' and 'Variables' "
            "set to 'Read and write' (not 'Codespaces secrets', 'Dependabot secrets' or 'Environments'), then Update."
        )
    elif token.startswith("ghp_"):
        scopes = (headers.get("X-OAuth-Scopes") or "").strip()
        parts.append(
            "The dashboard's GITHUB_TOKEN is a classic token" + (f" with the scopes: {scopes}" if scopes else " without scopes")
            + ". It needs the 'repo' scope - or replace it with a fine-grained token (see SETUP.md)."
        )
    else:
        parts.append("It needs the repository permissions 'Secrets' and 'Variables': Read and write. See SETUP.md.")
    return " ".join(parts)


def form_values(form: Mapping[str, str]) -> Tuple[Dict[str, str], str]:
    """The settings a form sends, with the provider choice turned into the
    API address (and a default model when none is typed)."""
    values = {setting.name: str(form[setting.name]) for setting in SETTINGS if setting.name in form}
    provider = next((p for p in PROVIDERS if p.id == form.get("provider")), None)
    if provider is not None:
        values["OPENAI_BASE_URL"] = provider.base_url
        if not values.get("OPENAI_MODEL", "").strip() and provider.default_model:
            values["OPENAI_MODEL"] = provider.default_model
    return values, str(form.get("provider", ""))
