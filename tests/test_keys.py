import base64
import json
import os
import unittest
from unittest import mock

from nacl import encoding, public

from neuronews import github_settings as gs
from neuronews.keys_web import keys_json, render_keys_page, save_keys

ENV = {"GITHUB_TOKEN": "t", "GITHUB_REPO": "someone/podcast"}


class FakeGitHub:
    """Stands in for GitHub's Actions secrets/variables API."""

    def __init__(self):
        self.private = public.PrivateKey.generate()
        self.secrets = {"OPENAI_API_KEY": "2026-08-19T10:00:00Z"}
        self.plaintext = {}
        self.variables = {"OPENAI_BASE_URL": "https://openrouter.ai/api/v1", "OPENAI_MODEL": "old/model:free"}
        self.calls = []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path))
        if path == "actions/secrets/public-key":
            return {"key_id": "k1", "key": self.private.public_key.encode(encoding.Base64Encoder()).decode()}
        if path.startswith("actions/secrets?"):
            return {"total_count": len(self.secrets), "secrets": [{"name": n, "updated_at": u} for n, u in self.secrets.items()]}
        if path.startswith("actions/variables?"):
            return {"total_count": len(self.variables), "variables": [{"name": n, "value": v} for n, v in self.variables.items()]}
        if method == "PUT" and path.startswith("actions/secrets/"):
            name = path.rsplit("/", 1)[1]
            sealed = base64.b64decode(body["encrypted_value"])
            self.plaintext[name] = public.SealedBox(self.private).decrypt(sealed).decode()
            self.secrets[name] = "2026-11-30T12:00:00Z"
            return {}
        if method in ("POST", "PATCH"):
            self.variables[body["name"]] = body["value"]
            return {}
        if method == "DELETE":
            self.variables.pop(path.rsplit("/", 1)[1], None)
            return {}
        raise AssertionError((method, path))


class KeysTest(unittest.TestCase):
    def setUp(self):
        self.github = FakeGitHub()
        patches = [mock.patch.dict(os.environ, ENV), mock.patch.object(gs, "_request", side_effect=self.github)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_status_shows_whether_set_never_secret_values(self):
        data = keys_json(password_set=True)
        self.assertEqual("", data["problem"])
        self.assertEqual("openrouter", data["provider"])
        settings = {s["name"]: s for s in data["settings"]}
        self.assertTrue(settings["OPENAI_API_KEY"]["is_set"])
        self.assertEqual("", settings["OPENAI_API_KEY"]["value"])
        self.assertEqual("old/model:free", settings["OPENAI_MODEL"]["value"])
        self.assertFalse(settings["OPENALEX_API_KEY"]["is_set"])
        page = render_keys_page(data, "", "")
        self.assertIn("set 2026-08-19", page)
        self.assertIn("type='password'", page)

    def test_new_key_is_tried_then_encrypted_for_the_repo(self):
        with mock.patch.object(gs, "test_llm", return_value=None) as tried:
            ok, message = save_keys({"provider": "groq", "OPENAI_MODEL": "", "OPENAI_API_KEY": " gsk_new ", "OPENALEX_API_KEY": ""}, True)
        self.assertTrue(ok, message)
        tried.assert_called_once_with("https://api.groq.com/openai/v1", "gsk_new", "llama-3.3-70b-versatile")
        self.assertEqual("gsk_new", self.github.plaintext["OPENAI_API_KEY"])
        self.assertNotIn("OPENALEX_API_KEY", self.github.plaintext)  # empty = keep
        self.assertEqual("https://api.groq.com/openai/v1", self.github.variables["OPENAI_BASE_URL"])
        self.assertEqual("llama-3.3-70b-versatile", self.github.variables["OPENAI_MODEL"])

    def test_a_key_that_fails_is_not_saved(self):
        with mock.patch.object(gs, "test_llm", return_value="HTTP 401 Unauthorized"):
            ok, message = save_keys({"provider": "openrouter", "OPENAI_MODEL": "x/y:free", "OPENAI_API_KEY": "bad"}, True)
        self.assertFalse(ok)
        self.assertIn("401", message)
        self.assertNotIn(("PUT", "actions/secrets/OPENAI_API_KEY"), self.github.calls)
        self.assertEqual("old/model:free", self.github.variables["OPENAI_MODEL"])

    def test_model_change_without_key_says_untested_and_empty_variable_is_removed(self):
        self.github.variables["NEURONEWS_PODCAST_EMAIL"] = "a@b.c"
        ok, message = save_keys({"provider": "openrouter", "OPENAI_MODEL": "new/model:free", "NEURONEWS_PODCAST_EMAIL": ""}, True)
        self.assertTrue(ok)
        self.assertIn("wasn't tried out", message)
        self.assertEqual("new/model:free", self.github.variables["OPENAI_MODEL"])
        self.assertNotIn("NEURONEWS_PODCAST_EMAIL", self.github.variables)

    def test_needs_a_password_and_only_known_names(self):
        ok, message = save_keys({"OPENAI_API_KEY": "x"}, password_set=False)
        self.assertFalse(ok)
        self.assertIn("password", message)
        with self.assertRaises(gs.SettingsError):
            gs.save({"SOMETHING_ELSE": "x"}, {})


class RefusalTest(unittest.TestCase):
    def test_missing_permission_is_explained(self):
        import urllib.error

        error = urllib.error.HTTPError("https://api.github.com/x", 403, "Forbidden", {}, None)
        with mock.patch.dict(os.environ, ENV), mock.patch("urllib.request.urlopen", side_effect=error):
            data = keys_json(password_set=True)
        self.assertIn("listing the Actions secrets", data["problem"])
        self.assertIn("'Secrets' and 'Variables': Read and write", data["problem"])
        self.assertIn(" disabled", render_keys_page(data, "", ""))

    def test_fine_grained_refusal_names_the_missing_permission(self):
        import io
        import urllib.error
        from email.message import Message

        headers = Message()
        headers["X-Accepted-GitHub-Permissions"] = "secrets=read"
        body = io.BytesIO(b'{"message": "Resource not accessible by personal access token"}')
        error = urllib.error.HTTPError("https://api.github.com/x", 403, "Forbidden", headers, body)
        env = {**ENV, "GITHUB_TOKEN": "github_pat_" + "x" * 20}
        with mock.patch.dict(os.environ, env), mock.patch("urllib.request.urlopen", side_effect=error):
            problem = keys_json(password_set=True)["problem"]
        self.assertIn("Resource not accessible by personal access token", problem)
        self.assertIn("the token needs Secrets: read", problem)
        self.assertIn("fine-grained", problem)
        self.assertNotIn("x" * 20, problem)


if __name__ == "__main__":
    unittest.main()
