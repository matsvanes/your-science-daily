import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from neuronews.episode_settings import EpisodeSettings, load_episode_settings, save_episode_settings, settings_from_form
from neuronews.models import Paper, RankedPaper
from neuronews.relevance import balance_preprints, balanced_pool, is_preprint

NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)


def item(name, score, preprint):
    paper = Paper(name, "A", f"https://x.org/{name}", "Preprint" if preprint else "PubMed", NOW,
                  doi="10.1101/2026.11.01.123456" if preprint else "10.1038/s41467-026-1")
    return RankedPaper(paper=paper, score=score)


def names(items):
    return [i.paper.title for i in items]


class IsPreprintTest(unittest.TestCase):
    def test_servers_by_doi_url_or_source(self):
        pubmed_preprint = Paper("T", "A", "https://pubmed.ncbi.nlm.nih.gov/1/", "PubMed", NOW, doi="10.1101/2026.10.01.680057")
        self.assertTrue(is_preprint(pubmed_preprint))
        self.assertTrue(is_preprint(Paper("T", "A", "http://arxiv.org/abs/2610.00746", "arXiv", NOW)))
        self.assertTrue(is_preprint(Paper("T", "A", "https://doi.org/10.31234/osf.io/abcde", "OpenAlex", NOW, doi="10.31234/osf.io/abcde")))
        self.assertFalse(is_preprint(Paper("T", "A", "https://doi.org/10.1101/gr.278.2024", "OpenAlex", NOW, doi="10.1101/gr.278.2024")))
        self.assertFalse(is_preprint(Paper("T", "A", "https://pubmed.ncbi.nlm.nih.gov/2/", "PubMed", NOW, doi="10.1016/j.neuroimage.2026.1")))


class BalanceTest(unittest.TestCase):
    def test_share_holds_unless_a_preprint_is_far_better(self):
        ranked = [item("p1", 9.0, True), item("p2", 8.6, True), item("p3", 8.5, True), item("j1", 8.0, False), item("j2", 7.0, False), item("j3", 6.8, False)]
        self.assertEqual(["p1", "j1", "j2", "j3", "p2", "p3"], names(balance_preprints(ranked, slots=4, max_preprint_share=0.25)))
        # p2 at 8.9: 1.9 above j2 isn't enough, but 2.1 above j3 is.
        ranked[1] = item("p2", 8.9, True)
        self.assertEqual(["p1", "j1", "j2", "p2"], names(balance_preprints(ranked, slots=4, max_preprint_share=0.25))[:4])

    def test_preprints_fill_in_and_no_limit_keeps_order(self):
        ranked = [item("p1", 9.0, True), item("p2", 8.0, True), item("j1", 7.0, False)]
        self.assertEqual(["p1", "j1", "p2"], names(balance_preprints(ranked, slots=3, max_preprint_share=0.2)))
        self.assertEqual(names(ranked), names(balance_preprints(ranked, slots=3, max_preprint_share=1.0)))

    def test_pool_keeps_room_for_published_papers(self):
        ranked = [item(f"p{n}", 20 - n, True) for n in range(10)] + [item(f"j{n}", 5 - n, False) for n in range(5)]
        self.assertEqual(["p0", "j0", "j1", "j2", "j3", "j4"], names(balanced_pool(ranked, size=6, max_preprint_share=0.2)))
        # Never less than half for published papers.
        self.assertEqual(["p0", "p1", "p2", "j0", "j1", "j2"], names(balanced_pool(ranked, size=6, max_preprint_share=0.9)))
        self.assertEqual(names(ranked[:6]), names(balanced_pool(ranked, size=6, max_preprint_share=1.0)))


class SettingTest(unittest.TestCase):
    def test_older_settings_files_mean_no_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "episode_settings.json").write_text(json.dumps({"detailed_papers": 4, "brief_papers": 0, "target_minutes": 20}))
            self.assertEqual(100, load_episode_settings(data).preprint_percent)
            current = load_episode_settings(data)
            updated = settings_from_form({"preprint_percent": "20"}, current)
            save_episode_settings(data, updated)
            self.assertEqual(EpisodeSettings(4, 0, 20, 20), load_episode_settings(data))
            self.assertEqual(100, settings_from_form({"preprint_percent": "150"}, current).preprint_percent)


if __name__ == "__main__":
    unittest.main()
