import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from neuronews.config import load_config
from neuronews.episode_settings import EpisodeSettings, load_episode_settings, save_episode_settings, settings_from_form
from neuronews.summarize import LEAD_IN_WORDS, MIN_DETAILED_WORDS, segment_word_budgets


class EpisodeSettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_nothing_saved_yet(self):
        self.assertIsNone(load_episode_settings(self.data_dir))

    def test_saved_values_are_pulled_into_range(self):
        saved = save_episode_settings(self.data_dir, EpisodeSettings(detailed_papers=20, brief_papers=-1, target_minutes=2))
        self.assertEqual(saved, EpisodeSettings(detailed_papers=8, brief_papers=0, target_minutes=5))
        self.assertEqual(load_episode_settings(self.data_dir), saved)

    def test_form_keeps_unsent_fields_and_rejects_non_numbers(self):
        current = EpisodeSettings(4, 6, 30)
        self.assertEqual(settings_from_form({"target_minutes": "20"}, current), EpisodeSettings(4, 6, 20))
        self.assertEqual(settings_from_form({"brief_papers": "0", "detailed_papers": " 2 "}, current), EpisodeSettings(2, 0, 30))
        self.assertIsNone(settings_from_form({"detailed_papers": "four"}, current))

    def test_unreadable_file_falls_back_to_defaults(self):
        (self.data_dir / "episode_settings.json").write_text("{not json", encoding="utf-8")
        self.assertIsNone(load_episode_settings(self.data_dir))

    def test_config_takes_the_saved_format_over_env_defaults(self):
        env = {"NEURONEWS_DATA_DIR": str(self.data_dir), "NEURONEWS_MAX_PAPERS": "10", "NEURONEWS_MAX_DETAILED_PAPERS": "4", "NEURONEWS_MAX_MINUTES": "30"}
        with mock.patch.dict(os.environ, env):
            config = load_config()
            self.assertEqual((config.max_detailed_papers, config.max_papers_total, config.target_episode_minutes), (4, 10, 30))
            save_episode_settings(self.data_dir, EpisodeSettings(detailed_papers=2, brief_papers=3, target_minutes=15))
            config = load_config()
            self.assertEqual((config.max_detailed_papers, config.max_papers_total, config.target_episode_minutes), (2, 5, 15))
        stored = json.loads((self.data_dir / "episode_settings.json").read_text(encoding="utf-8"))
        self.assertIn("changed_at", stored)


class WordBudgetTest(unittest.TestCase):
    def test_budgets_fill_the_target(self):
        budgets = segment_word_budgets(30, 130, 4, 6)
        self.assertEqual(budgets["target_total"], 3900)
        self.assertAlmostEqual(budgets["planned_total"], 3900, delta=10)

    def test_first_paper_gets_most_room_tapering_to_seventy_percent(self):
        detailed = segment_word_budgets(30, 130, 6, 0)["detailed"]
        self.assertEqual(len(detailed), 6)
        self.assertEqual(detailed, sorted(detailed, reverse=True))
        self.assertAlmostEqual(detailed[-1] / detailed[0], 0.7, places=2)

    def test_fewer_papers_means_more_depth_each(self):
        four = segment_word_budgets(30, 130, 4, 6)["detailed"][0]
        two = segment_word_budgets(30, 130, 2, 6)["detailed"][0]
        self.assertGreater(two, 1.5 * four)

    def test_overfull_format_keeps_a_minimum_and_runs_long(self):
        budgets = segment_word_budgets(5, 130, 8, 10)
        self.assertTrue(all(words >= MIN_DETAILED_WORDS for words in budgets["detailed"]))
        self.assertGreater(budgets["planned_total"], budgets["target_total"])

    def test_no_quick_mentions(self):
        budgets = segment_word_budgets(20, 130, 3, 0)
        self.assertEqual(budgets["brief_each"], 0)
        self.assertGreater(sum(budgets["detailed"]), 20 * 130 - 3 * LEAD_IN_WORDS - 200)


if __name__ == "__main__":
    unittest.main()
