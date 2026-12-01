"""The "Keys & models" page (/keys), its JSON (/api/keys) and its save
(POST /keys) - what github_settings.py writes to the repository's Actions
secrets and variables. web.py routes the requests here; the app uses the
same endpoints."""
from __future__ import annotations

import html
from dataclasses import asdict
from typing import Dict, Mapping, Tuple
from urllib.parse import quote

from . import github_settings as gs


def keys_json(password_set: bool) -> Dict[str, object]:
    """Everything the page and the app show: the providers to choose from,
    each setting with whether it's set (secrets) or its value (variables),
    and - when keys can't be set from here - why not."""
    problem = gs.problem(password_set)
    current: Dict[str, Dict[str, str]] = {"secrets": {}, "variables": {}}
    if not problem:
        try:
            current = gs.status()
        except gs.SettingsError as exc:
            problem = str(exc)
    secrets, variables = current["secrets"], current["variables"]
    return {
        "repo": gs.repo(),
        "problem": problem,
        "providers": [asdict(provider) for provider in gs.PROVIDERS],
        "provider": gs.provider_for(variables.get("OPENAI_BASE_URL", "")),
        "groups": [{"id": group, "label": label} for group, label in gs.GROUPS.items()],
        "settings": [
            {
                **asdict(setting),
                "is_set": setting.name in (secrets if setting.secret else variables),
                # Secrets: when last changed; never their value.
                "updated_at": secrets.get(setting.name, "") if setting.secret else "",
                "value": "" if setting.secret else variables.get(setting.name, ""),
            }
            for setting in gs.SETTINGS
        ],
    }


def save_keys(form: Mapping[str, str], password_set: bool) -> Tuple[bool, str]:
    """(ok, what happened). A new LLM key is tried on the chosen model
    first and not saved if it doesn't work."""
    problem = gs.problem(password_set)
    if problem:
        return False, problem
    values, provider = gs.form_values(form)
    try:
        current = gs.status()["variables"]
        base_url = values.get("OPENAI_BASE_URL", current.get("OPENAI_BASE_URL", "")).strip()
        model = values.get("OPENAI_MODEL", current.get("OPENAI_MODEL", "")).strip()
        if provider == gs.CUSTOM_PROVIDER and not base_url:
            return False, "Type the API address of your provider (ending in /v1 or similar)."
        new_key = values.get("OPENAI_API_KEY", "").strip()
        if new_key:
            if not model:
                return False, "Choose a model to go with the key."
            failure = gs.test_llm(base_url, new_key, model)
            if failure:
                return False, f"Not saved: {model} at {base_url} didn't answer with that key - {failure}"
        changed = gs.save(values, current)
    except gs.SettingsError as exc:
        return False, str(exc)
    if not changed:
        return True, "Nothing changed."
    untested = ""
    llm_changed = any(values.get(name, current.get(name, "")).strip() != current.get(name, "") for name in ("OPENAI_BASE_URL", "OPENAI_MODEL"))
    if llm_changed and not new_key:
        untested = " The model wasn't tried out: the key isn't kept here - type it again to test it."
    tested = " The LLM answered with the new key." if new_key else ""
    return True, f"Saved {', '.join(changed)}.{tested}{untested} Used from the next run."


def keys_redirect(ok: bool, message: str) -> str:
    return f"/keys?sync={'ok' if ok else 'err'}&msg={quote(message)}"


def render_keys_page(data: Dict[str, object], styles: str, banner: str) -> str:
    settings = {setting["name"]: setting for setting in data["settings"]}
    providers = data["providers"]
    chosen = data["provider"]
    disabled = " disabled" if data["problem"] else ""

    def field(name: str) -> str:
        setting = settings[name]
        if setting["secret"]:
            state = f"set {setting['updated_at'][:10]}" if setting["is_set"] else "not set"
            control = f"<input name='{name}' type='password' autocomplete='off' placeholder='{'Leave empty to keep the current key' if setting['is_set'] else 'Paste the key'}'{disabled}>"
        else:
            state = "" if setting["is_set"] else "not set"
            control = f"<input name='{name}' value='{html.escape(setting['value'], quote=True)}'{disabled}>"
        badge = f" <span class='badge{' badge-set' if setting['is_set'] else ''}'>{state}</span>" if state else ""
        return f"<label>{html.escape(setting['label'])}{badge}{control}<span class='hint'>{html.escape(setting['help'])}</span></label>"

    options = "".join(
        f"<option value='{p['id']}' data-model='{html.escape(p['default_model'], quote=True)}'{' selected' if p['id'] == chosen else ''}>"
        f"{html.escape(p['label'])}</option>"
        for p in providers
    ) + f"<option value='{gs.CUSTOM_PROVIDER}'{' selected' if chosen == gs.CUSTOM_PROVIDER else ''}>Other (OpenAI-compatible)</option>"
    provider_notes = "".join(
        f"<p class='hint provider-note' data-provider='{p['id']}'{'' if p['id'] == chosen else ' hidden'}>{html.escape(p['note'])} "
        f"<a href='{p['key_url']}' target='_blank' rel='noreferrer'>Get a key</a> · "
        f"<a href='{p['models_url']}' target='_blank' rel='noreferrer'>Models</a>"
        + (f" · suggested: <code>{html.escape(p['default_model'])}</code>" if p["default_model"] else "")
        + "</p>"
        for p in providers
    )
    problem = f"<div class='banner err'><strong>Can't change keys here:</strong> {html.escape(data['problem'])}</div>" if data["problem"] else ""
    sections = [
        _section(gs.GROUPS["llm"], "Writes each episode's script and picks the papers. Any OpenAI-compatible chat API works.",
                 f"<label>Provider<select name='provider' id='provider'{disabled}>{options}</select></label>{provider_notes}"
                 f"<div id='custom-url'{'' if chosen == gs.CUSTOM_PROVIDER else ' hidden'}>{field('OPENAI_BASE_URL')}</div>"
                 + field("OPENAI_MODEL") + field("OPENAI_API_KEY") + field("NEURONEWS_FALLBACK_MODELS")),
        _section(gs.GROUPS["openalex"], "", field("OPENALEX_API_KEY")),
        _section(gs.GROUPS["voice"], "", field("NEURONEWS_TTS_API_KEY") + field("NEURONEWS_TTS_BASE_URL") + field("OPENAI_TTS_MODEL")),
        _section(gs.GROUPS["podcast"], "", field("NEURONEWS_PODCAST_EMAIL")),
    ]
    return "\n".join([
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        "<title>Keys and models</title>", styles, _KEYS_STYLES, "</head><body><div class='page'>",
        "<header class='hero'><div><p class='eyebrow'><a href='/'>← Dashboard</a></p><h1>Keys and models</h1>",
        f"<p class='hint'>Stored as encrypted GitHub Actions secrets of {html.escape(data['repo'] or 'your repository')}, where the daily runs read them. "
        "Keys can't be read back - not here either; this page only shows whether each is set.</p>",
        "</div></header>", banner, problem,
        "<form method='post' action='/keys'><main class='grid'>", *sections,
        f"<section class='panel wide'><button type='submit'{disabled}>Save</button> "
        "<span class='hint'>A new LLM key is tried on the model before it's saved.</span></section>",
        "</main></form></div>", _KEYS_SCRIPT, "</body></html>",
    ])


def _section(title: str, subtitle: str, body: str) -> str:
    sub = f"<p>{html.escape(subtitle)}</p>" if subtitle else ""
    return f"<section class='panel wide'><div class='panel-head'><h2>{html.escape(title)}</h2>{sub}</div><div class='key-fields'>{body}</div></section>"


_KEYS_STYLES = """<style>
  .key-fields { display: grid; gap: 14px; }
  .key-fields label { display: grid; gap: 4px; }
  .key-fields label .badge { justify-self: start; }
  .key-fields .hint { font-size: 0.85rem; }
  .badge-set { background: rgba(15, 118, 110, 0.14); color: #0f4a44; }
  .provider-note { margin: 0; }
  [hidden] { display: none !important; }
</style>"""

# Shows the chosen provider's links and the address field for "Other", and
# swaps in its suggested model.
_KEYS_SCRIPT = """<script>
  (function () {
    var select = document.getElementById('provider');
    if (!select) { return; }
    select.addEventListener('change', function () {
      var model = document.querySelector("input[name='OPENAI_MODEL']");
      model.value = select.selectedOptions[0].dataset.model || '';
      document.querySelectorAll('.provider-note').forEach(function (note) { note.hidden = note.dataset.provider !== select.value; });
      document.getElementById('custom-url').hidden = select.value !== 'custom';
    });
  })();
</script>"""
