import io
import json
import unittest
import urllib.error
from unittest import mock

from neuronews import llm_client


def response(payload):
    body = io.BytesIO(json.dumps(payload).encode())
    body.__enter__ = lambda self=body: self
    body.__exit__ = lambda *args: None
    return body


class PostOnceTest(unittest.TestCase):
    def post(self, payload=None, http_error=None):
        side_effect = http_error if http_error else None
        with mock.patch("urllib.request.urlopen", return_value=response(payload), side_effect=side_effect):
            return llm_client._post_once("https://api.example", "key", {"model": "m"})

    def test_returns_message_content(self):
        self.assertEqual(self.post({"choices": [{"message": {"content": "hi"}}]}), "hi")

    def test_overload_reported_inside_a_200_is_retryable(self):
        # What OpenRouter actually returned for a busy upstream (Oct 2026).
        payload = {"error": {"message": "Upstream error from Nvidia: Service temporarily overloaded", "code": 503}}
        with self.assertRaises(llm_client.RateLimited):
            self.post(payload)

    def test_other_errors_inside_a_200_fail_with_the_providers_message(self):
        with self.assertRaisesRegex(llm_client._CallFailed, "bad request"):
            self.post({"error": {"message": "bad request", "code": 400}})

    def test_empty_content_fails_instead_of_returning_none(self):
        with self.assertRaises(llm_client._CallFailed):
            self.post({"choices": [{"message": {"content": None}}]})

    def test_http_503_is_retryable_but_400_is_not(self):
        busy = urllib.error.HTTPError("u", 503, "Service Unavailable", {}, io.BytesIO(b""))
        with self.assertRaises(llm_client.RateLimited):
            self.post(http_error=busy)
        bad = urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(b"nope"))
        with self.assertRaises(llm_client._CallFailed):
            self.post(http_error=bad)

    def test_retries_through_a_transient_overload(self):
        calls = [llm_client.RateLimited(0, reason="hit a busy provider"), "script"]

        def fake_post(*args):
            outcome = calls.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        with mock.patch.object(llm_client, "_post_once", side_effect=fake_post):
            self.assertEqual(llm_client.call_chat_completion("u", "k", {}, log_label="test", expect_json=False), "script")


class FallbackModelTest(unittest.TestCase):
    def setUp(self):
        llm_client._UNAVAILABLE_MODELS.clear()

    def test_a_model_that_is_gone_hands_over_to_the_next(self):
        seen = []

        def fake_post(base_url, api_key, body, timeout):
            seen.append(body["model"])
            if body["model"] == "dead":
                raise llm_client._CallFailed("HTTP 404 Not Found. Function not found")
            return "script"

        with mock.patch.object(llm_client, "_post_once", side_effect=fake_post), \
                mock.patch.dict("os.environ", {"NEURONEWS_FALLBACK_MODELS": "alive"}):
            first = llm_client.call_chat_completion("https://openrouter.ai/api/v1", "k", {"model": "dead"}, log_label="t", expect_json=False)
            second = llm_client.call_chat_completion("https://openrouter.ai/api/v1", "k", {"model": "dead"}, log_label="t", expect_json=False)
        self.assertEqual((first, second), ("script", "script"))
        self.assertEqual(seen, ["dead", "alive", "alive"])  # not retried once known gone

    def test_default_fallbacks_only_on_openrouter(self):
        with mock.patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop("NEURONEWS_FALLBACK_MODELS", None)
            self.assertTrue(llm_client.fallback_models("https://openrouter.ai/api/v1"))
            self.assertEqual(llm_client.fallback_models("https://api.groq.com/openai/v1"), [])


if __name__ == "__main__":
    unittest.main()
