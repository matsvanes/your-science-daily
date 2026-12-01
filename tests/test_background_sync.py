"""The dashboard replies before it pushes (gitsync.BackgroundSync): quick
changes become one commit, a failed sync is reported rather than hidden,
and a commit whose push failed goes out with the next sync."""
import json
import subprocess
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
from neuronews.gitsync import BackgroundSync, SyncResult, sync_files


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


class BackgroundSyncTest(unittest.TestCase):
    def test_quick_changes_become_one_sync(self):
        calls = []
        syncer = BackgroundSync(lambda message: calls.append(message) or SyncResult(True, "pushed"), threading.Lock(), delay_seconds=0.2)
        first = syncer.request("NeuroNews: update reading-list item")
        syncer.request("NeuroNews: update interest profile")
        self.assertTrue(first.ok)
        self.assertTrue(syncer.status()["pending"])
        self.assertTrue(syncer.wait(5))
        self.assertEqual(len(calls), 1)
        self.assertIn("update reading-list item", calls[0])
        self.assertIn("update interest profile", calls[0])
        self.assertEqual(syncer.status(), {"pending": False, "ok": True, "detail": "pushed"})

    def test_a_failed_sync_is_reported_and_retried(self):
        results = [SyncResult(False, "push rejected"), SyncResult(True, "pushed")]
        syncer = BackgroundSync(lambda message: results.pop(0), threading.Lock(), delay_seconds=0)
        syncer.request("one")
        syncer.wait(5)
        self.assertEqual(syncer.status(), {"pending": False, "ok": False, "detail": "push rejected"})
        again = syncer.request("two")
        self.assertFalse(again.ok)
        self.assertIn("push rejected", again.detail)
        syncer.wait(5)
        self.assertTrue(syncer.status()["ok"])

    def test_an_exception_is_a_failed_sync_not_a_dead_worker(self):
        def explode(message):
            raise RuntimeError("boom")

        syncer = BackgroundSync(explode, threading.Lock(), delay_seconds=0)
        syncer.request("one")
        syncer.wait(5)
        self.assertIn("boom", syncer.status()["detail"])
        syncer.request("two")
        self.assertTrue(syncer.wait(5))


class UnpushedCommitTest(unittest.TestCase):
    def test_an_unpushed_commit_goes_out_with_the_next_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote, clone = Path(tmp) / "remote.git", Path(tmp) / "clone"
            subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
            subprocess.run(["git", "clone", "-q", str(remote), str(clone)], check=True, capture_output=True)
            data = clone / "data.json"
            data.write_text("1")
            self.assertTrue(sync_files(clone, [data], "first").ok)
            branch = git(clone, "rev-parse", "--abbrev-ref", "HEAD")
            # Committed here, but the push "failed": the remote is behind.
            data.write_text("2")
            git(clone, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "second")
            self.assertNotEqual(git(clone, "rev-parse", "HEAD"), git(remote, "rev-parse", branch))
            result = sync_files(clone, [data], "nothing new")
            self.assertTrue(result.ok, result.detail)
            self.assertEqual(git(clone, "rev-parse", "HEAD"), git(remote, "rev-parse", branch))


class DashboardSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.config = AppConfig(keywords=["eeg"], output_dir=root / "out", data_dir=root / "data")
        self.sync = mock.Mock(return_value=SyncResult(ok=False, detail="no network"))
        for patch in [
            mock.patch.object(web, "pull_latest"),
            mock.patch.object(web, "sync_files", self.sync),
            mock.patch.dict("os.environ", {"NEURONEWS_DASHBOARD_PASSWORD": ""}),
        ]:
            patch.start()
            self.addCleanup(patch.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web._make_handler(self.config, root, background_sync=True))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def wait_for_sync(self):
        for _ in range(100):
            with urllib.request.urlopen(self.base + "/api/sync") as response:
                status = json.loads(response.read())
            if not status["pending"]:
                return status
            threading.Event().wait(0.05)
        self.fail("sync never finished")

    def test_replies_before_syncing_and_then_says_the_sync_failed(self):
        body = urllib.parse.urlencode({"keyword": "hippocampus"}).encode()
        with urllib.request.urlopen(self.base + "/profile/keywords/add?auth=", data=body) as response:
            answer = json.loads(response.read())
        self.assertTrue(answer["ok"])
        self.assertTrue(answer["synced"])
        self.assertIn("hippocampus", answer["profile"]["keywords"])
        status = self.wait_for_sync()
        self.assertEqual(status, {"pending": False, "ok": False, "detail": "no network"})
        self.sync.assert_called_once()
        # Every page says so until a sync works.
        with urllib.request.urlopen(self.base + "/profile") as response:
            page = response.read().decode()
        self.assertIn("on GitHub yet: no network", page)
        self.assertIn("nn-toast", page)  # The script that saves without reloading.


if __name__ == "__main__":
    unittest.main()
