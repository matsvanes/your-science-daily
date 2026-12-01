import json
import os
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from neuronews import web
from neuronews.config import AppConfig
from neuronews.curation import add_curation_item, load_curation
from neuronews.gitsync import SyncResult

# These tests stand in for the network: an OpenAlex key in your shell
# mustn't send them to OpenAlex.
os.environ.pop("OPENALEX_API_KEY", None)


class DashboardEpisodeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.config = AppConfig(keywords=["eeg"], output_dir=root / "out", data_dir=root / "data")
        patches = [
            mock.patch.object(web, "pull_latest"),
            mock.patch.object(web, "sync_files", return_value=SyncResult(ok=True, detail="pushed")),
            mock.patch.dict("os.environ", {"NEURONEWS_DASHBOARD_PASSWORD": ""}),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web._make_handler(self.config, root))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, path):
        with urllib.request.urlopen(self.base + path) as response:
            return json.loads(response.read())

    def post(self, path, form):
        data = urllib.parse.urlencode(form).encode()
        with urllib.request.urlopen(urllib.request.Request(self.base + path, data=data)) as response:
            return json.loads(response.read())

    def test_episode_format_defaults_then_saved(self):
        settings = self.get("/api/episode-settings")
        self.assertEqual((settings["detailed_papers"], settings["brief_papers"], settings["target_minutes"]), (4, 6, 30))
        self.assertEqual(settings["limits"]["brief_papers"], {"min": 0, "max": 10})
        self.assertEqual(settings["speaking_wpm"], self.config.speaking_wpm)  # the app's live estimate uses it

        result = self.post("/episode-settings?auth=x", {"detailed_papers": "3", "brief_papers": "0", "target_minutes": "20"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["settings"]["detailed_papers"], 3)
        self.assertEqual(self.get("/api/episode-settings")["target_minutes"], 20)
        self.assertTrue((self.config.data_dir / "episode_settings.json").exists())
        self.assertIn(self.config.data_dir / "episode_settings.json", web.sync_files.call_args[0][1])

    def test_narrators_saved_with_the_format_and_samples_served(self):
        settings = self.get("/api/episode-settings")
        self.assertEqual(settings["narrators"], {})
        self.assertIn("af_heart", [voice["id"] for voice in settings["voices"]])
        result = self.post("/episode-settings?auth=x", {"narrator_host": "af_heart", "narrator_voice_a": "am_michael", "narrator_voice_b": ""})
        self.assertEqual(result["settings"]["narrators"], {"host": "af_heart", "voice_a": "am_michael"})
        # Saving only the format keeps the narrators.
        self.post("/episode-settings?auth=x", {"target_minutes": "20"})
        self.assertEqual(self.get("/api/episode-settings")["narrators"], {"host": "af_heart", "voice_a": "am_michael"})
        self.assertFalse(self.post("/episode-settings?auth=x", {"narrator_host": "nonexistent"})["ok"])
        with urllib.request.urlopen(self.base + "/voice-samples/af_heart.mp3") as response:
            self.assertEqual(response.headers["Content-Type"], "audio/mpeg")
            self.assertGreater(len(response.read()), 10_000)

    def test_schedule_saved_with_the_format(self):
        settings = self.get("/api/episode-settings")
        self.assertEqual(settings["schedule"]["every_days"], 1)
        self.assertTrue(settings["schedule"]["weekends"])
        self.assertIn("next_episode_date", settings)
        result = self.post("/episode-settings?auth=x", {"every_days": "2", "weekends": "false"})
        self.assertEqual((result["settings"]["schedule"]["every_days"], result["settings"]["schedule"]["weekends"]), (2, False))
        self.assertEqual(result["settings"]["schedule_description"], "every 2 days, weekdays only")
        self.post("/episode-settings?auth=x", {"target_minutes": "20"})
        self.assertEqual(self.get("/api/episode-settings")["schedule"]["every_days"], 2)
        self.assertFalse(self.post("/episode-settings?auth=x", {"weekends": "sometimes"})["ok"])
        # A dashboard without a password: the app sends a blank auth and still gets JSON.
        self.assertTrue(self.post("/episode-settings?auth=", {"every_days": "3"})["ok"])
        with urllib.request.urlopen(self.base + "/") as response:
            self.assertIn("Episodes come out every 3 days, weekdays only", response.read().decode())

    def test_episode_format_rejects_non_numbers(self):
        result = self.post("/episode-settings?auth=x", {"target_minutes": "half an hour"})
        self.assertFalse(result["ok"])
        self.assertFalse((self.config.data_dir / "episode_settings.json").exists())

    def test_find_full_text(self):
        item = add_curation_item(self.config.data_dir, title="Open", url="https://pubmed.ncbi.nlm.nih.gov/1/", abstract="EEG.")
        finder = mock.Mock()
        finder.fetch.return_value = "## Results\n\nFound."
        with mock.patch.object(web, "FullTextFinder", return_value=finder):
            result = self.post("/curation/fetch-full-text?auth=x", {"item_id": item.id})
        self.assertTrue(result["found"])
        self.assertTrue(result["item"]["has_full_text"])
        self.assertNotIn("full_text", result["item"])
        self.assertEqual(load_curation(self.config.data_dir)[0].full_text, "## Results\n\nFound.")

    def test_find_full_text_when_there_is_none(self):
        item = add_curation_item(self.config.data_dir, title="Paywalled", url="https://example.org/x", abstract="EEG.")
        finder = mock.Mock()
        finder.fetch.return_value = ""
        with mock.patch.object(web, "FullTextFinder", return_value=finder):
            result = self.post("/curation/fetch-full-text?auth=x", {"item_id": item.id})
        self.assertTrue(result["ok"])
        self.assertFalse(result["found"])
        self.assertIn("Firefox extension", result["message"])
        web.sync_files.assert_not_called()

    def test_dashboard_page_shows_format_and_full_text_state(self):
        add_curation_item(self.config.data_dir, title="Stuck", url="https://example.org/x", urgency="tomorrow", abstract="EEG.")
        add_curation_item(self.config.data_dir, title="Preprint", url="https://arxiv.org/abs/2608.13492", abstract="EEG.")
        with urllib.request.urlopen(self.base + "/") as response:
            page = response.read().decode()
        self.assertIn("Episode format", page)
        self.assertIn("1 tagged for tomorrow, 1 without full text (won't air)", page)
        self.assertIn("Full text: auto", page)
        self.assertIn("Find full text", page)


if __name__ == "__main__":
    unittest.main()
