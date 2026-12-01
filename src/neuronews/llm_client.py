from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Dict, Optional

# If a rate-limit response suggests waiting longer than this, it's a structural
# quota wall (e.g. a daily-token-cap reset, sometimes 15-20+ minutes away), not
# a brief transient throttle - retrying would hang a local run or a CI job for
# a long time for no benefit, so give up immediately instead of sleeping.
MAX_RETRY_WAIT_SECONDS = 90.0
DEFAULT_RETRY_DELAY_SECONDS = 12.0
# Free-tier providers are often briefly overloaded; worth a retry, like a 429.
TRANSIENT_STATUSES = (502, 503, 504)


class RateLimited(Exception):
    """Any failure worth waiting out and retrying (429s and busy providers)."""

    def __init__(self, delay_seconds: float, reason: str = "rate-limited"):
        super().__init__(f"{reason}, retry after {delay_seconds}s")
        self.delay_seconds = delay_seconds
        self.reason = reason


class _CallFailed(Exception):
    pass


def parse_retry_delay(error_body: str, default: float = DEFAULT_RETRY_DELAY_SECONDS) -> float:
    # Groq formats this two ways depending on how long the wait is: "12.5s" for
    # short waits, "19m12s" for longer ones (e.g. a daily-quota reset).
    match = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", error_body)
    if not match:
        return default
    try:
        minutes = float(match.group(1)) if match.group(1) else 0.0
        seconds = float(match.group(2))
        return minutes * 60 + seconds + 1.0  # small buffer past what the API suggested
    except ValueError:
        return default


def call_chat_completion(
    base_url: str,
    api_key: str,
    payload: Dict[str, object],
    log_label: str,
    max_attempts: int = 4,
    expect_json: bool = True,
    timeout_seconds: float = 180,
) -> Optional[str]:
    """POST to an OpenAI-compatible /chat/completions endpoint.

    When expect_json (the default - callers wanting a JSON response, like the
    script writer and relevance filter), tries strict JSON mode first, then
    falls back to plain mode if the provider rejects it - some providers
    reject prompts under their own stricter JSON-mode validator even though
    the model can produce valid JSON fine without it (observed on Groq:
    "Failed to validate JSON" 400 in JSON mode, followed by a normal,
    parseable response in plain mode for the identical prompt). Set
    expect_json=False for callers that want plain text (e.g. markdown) back -
    forcing JSON mode there would be actively wrong, not just unnecessary.

    Within each mode, retries on 429 using the provider's own suggested
    delay, capped (see MAX_RETRY_WAIT_SECONDS) - important on a tight-TPM
    free model, where a script-generation call can burn most of a minute's
    budget and a very next call (e.g. the digest summary) collides with it.
    """
    # The configured model first, then free fallbacks: on 2026-10-21 the free
    # Nemotron 3 Super endpoint started answering every request with a 404
    # ("Function ... Not found") while still listed, and the episode failed.
    models = [payload.get("model")] + [model for model in fallback_models(base_url) if model != payload.get("model")]
    for position, model in enumerate(models):
        if model in _UNAVAILABLE_MODELS:
            continue
        if position > 0:
            print(f"[neuronews] {log_label}: trying fallback model {model}.", file=sys.stderr)
        content = _call_one_model(base_url, api_key, {**payload, "model": model}, log_label, max_attempts, expect_json, timeout_seconds)
        if content is not None:
            return content
    return None


# Models seen returning "not found" in this process - skipped by later calls.
_UNAVAILABLE_MODELS: set = set()
_OPENROUTER_FALLBACKS = ["nvidia/nemotron-3.5-super-vl:free", "nvidia/nemotron-3-ultra-550b-a55b:free"]


def fallback_models(base_url: str) -> list:
    """NEURONEWS_FALLBACK_MODELS (comma-separated), else - on OpenRouter -
    the free models that did as well as the default in the Oct 2026 bake-off."""
    # Empty counts as unset: GitHub Actions passes an unset variable as "".
    configured = os.getenv("NEURONEWS_FALLBACK_MODELS")
    if configured:
        return [model.strip() for model in configured.split(",") if model.strip()]
    return list(_OPENROUTER_FALLBACKS) if "openrouter.ai" in base_url else []


def _call_one_model(
    base_url: str, api_key: str, payload: Dict[str, object], log_label: str, max_attempts: int, expect_json: bool, timeout_seconds: float
) -> Optional[str]:
    modes = (True, False) if expect_json else (False,)
    for use_json_mode in modes:
        body = dict(payload)
        if use_json_mode:
            body["response_format"] = {"type": "json_object"}
        if "openrouter.ai" in base_url:
            # Several of OpenRouter's free-tier models default to emitting a
            # chain-of-thought "reasoning" block before the actual answer,
            # which can consume the entire max_tokens budget on invisible
            # reasoning and leave nothing (or a truncated fragment) for the
            # real response - confirmed directly: with this left on, a
            # request came back with finish_reason "length" and empty
            # content; with it off, a clean, complete, stop-terminated
            # response. Harmless no-op for models that don't support it.
            body["reasoning"] = {"enabled": False}
        content = _attempt_with_retries(base_url, api_key, body, log_label, max_attempts, timeout_seconds)
        if content is not None:
            return content
    return None


def _attempt_with_retries(
    base_url: str, api_key: str, body: Dict[str, object], log_label: str, max_attempts: int, timeout_seconds: float = 180
) -> Optional[str]:
    for attempt in range(1, max_attempts + 1):
        try:
            return _post_once(base_url, api_key, body, timeout_seconds)
        except RateLimited as exc:
            if exc.delay_seconds > MAX_RETRY_WAIT_SECONDS:
                print(f"[neuronews] {log_label} LLM call rate-limited with a {exc.delay_seconds:.0f}s suggested wait - that's a quota wall, not a brief throttle, so giving up rather than blocking this long.", file=sys.stderr)
                return None
            if attempt == max_attempts:
                print(f"[neuronews] {log_label} LLM call {exc.reason} repeatedly ({max_attempts} attempts); giving up.", file=sys.stderr)
                return None
            print(f"[neuronews] {log_label} LLM call {exc.reason}; waiting {exc.delay_seconds:.1f}s and retrying ({attempt}/{max_attempts}).", file=sys.stderr)
            time.sleep(exc.delay_seconds)
        except _CallFailed as exc:
            print(f"[neuronews] {log_label} LLM call failed: {exc}", file=sys.stderr)
            if "HTTP 404" in str(exc):
                _UNAVAILABLE_MODELS.add(body.get("model"))
            return None
    return None


def _post_once(base_url: str, api_key: str, body: Dict[str, object], timeout_seconds: float = 180) -> str:
    request = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "neuronews/0.1 (personal research-paper podcast)",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else ""
        if exc.code == 429:
            raise RateLimited(parse_retry_delay(error_body))
        if exc.code in TRANSIENT_STATUSES:
            raise RateLimited(DEFAULT_RETRY_DELAY_SECONDS, reason=f"hit a busy provider (HTTP {exc.code})")
        raise _CallFailed(f"HTTP {exc.code} {exc.reason}. {error_body}")
    except (urllib.error.URLError, json.JSONDecodeError) as exc:
        raise _CallFailed(str(exc))
    except TimeoutError:
        # Raised directly (not wrapped in URLError) when the response body
        # stalls mid-read.
        raise _CallFailed(f"no complete response within {timeout_seconds:.0f}s")

    # OpenRouter can report an upstream failure inside an HTTP 200 body
    # ({"error": {"code": 503, "message": "...overloaded"}}) - handle it as if
    # it had arrived with that status, rather than failing on a missing key.
    error = data.get("error") if isinstance(data, dict) else None
    if error:
        code = error.get("code") if isinstance(error, dict) else None
        message = error.get("message") if isinstance(error, dict) else str(error)
        if code == 429 or code in TRANSIENT_STATUSES:
            raise RateLimited(DEFAULT_RETRY_DELAY_SECONDS, reason=f"hit a busy provider ({message})")
        raise _CallFailed(f"provider error {code}: {message}")
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise _CallFailed(f"unexpected response shape ({exc!r}): {str(data)[:300]}")
    if not content:
        raise _CallFailed("the model returned an empty response")
    return content


def parse_json_object(content: str, log_label: str) -> Optional[dict]:
    try:
        return json.loads(content)
    except json.JSONDecodeError as exc:
        first_error = exc
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        print(f"[neuronews] {log_label} LLM response wasn't valid JSON ({first_error}); falling back. Raw response (first 500 chars): {content[:500]!r}", file=sys.stderr)
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        print(f"[neuronews] {log_label} LLM response wasn't valid JSON even after extracting the outer braces ({exc}); falling back. Raw response (first 500 chars): {content[:500]!r}", file=sys.stderr)
        return None
