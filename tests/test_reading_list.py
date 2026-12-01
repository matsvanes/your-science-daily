import os
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from neuronews import web
from neuronews.config import AppConfig
from neuronews.curation import CurationItem, save_curation
from neuronews.interest_profile import InterestMatcher, InterestProfile, Researcher
from neuronews.models import Paper
from neuronews.relevance import relevance_scores

# These tests stand in for the network: an OpenAlex key in your shell
# mustn't send them to OpenAlex.
os.environ.pop("OPENALEX_API_KEY", None)

NOW = datetime(2026, 10, 28, tzinfo=timezone.utc)
OLD = datetime(2020, 1, 1, tzinfo=timezone.utc)


def paper(title, abstract="", published_at=NOW, authors=()):
    return Paper(title, abstract, f"https://x.org/{len(title)}", "PubMed", published_at, authors=list(authors))


class RelevanceScoresTest(unittest.TestCase):
    def test_topic_counts_and_age_does_not(self):
        on_topic = paper("MEG functional connectivity", "Magnetoencephalography connectivity in resting state networks.", published_at=OLD)
        off_topic = paper("Crop yields", "Wheat harvests under drought.")
        scores = relevance_scores([on_topic, off_topic], ["meg", "functional connectivity"])
        self.assertGreater(scores[0], scores[1])
        self.assertEqual(relevance_scores([on_topic], ["meg"]), relevance_scores([paper(on_topic.title, on_topic.abstract)], ["meg"]))

    def test_followed_researcher_ranks_up(self):
        interest = InterestMatcher(InterestProfile(researchers=[Researcher("Mark Woolrich")]))
        plain, followed = paper("EEG study", "An EEG study."), paper("EEG study", "An EEG study.", authors=["Mark W. Woolrich"])
        scores = relevance_scores([plain, followed], ["eeg"], interest=interest)
        self.assertGreater(scores[1], scores[0])

    def test_a_bare_title_is_not_marked_off_topic(self):
        self.assertGreaterEqual(relevance_scores([paper("Slow wave sleep and memory")], ["meg"])[0], 0.0)


class ReadingListPageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.config = AppConfig(keywords=["meg", "functional connectivity"], output_dir=root / "out", data_dir=root / "data")
        items = [
            CurationItem(id=f"filler-{n}", title=f"Crop yields {n}", url=f"https://x.org/{n}", abstract="Wheat.", added_at=f"2026-08-{n % 28 + 1:02d}T00:00:00+00:00")
            for n in range(205)
        ]
        items.append(CurationItem(
            id="best", title="MEG functional connectivity", url="https://x.org/best", abstract="Magnetoencephalography connectivity.",
            added_at="2026-10-27T09:00:00+00:00", published_at="2026-10-20T00:00:00+00:00", rating=4.5, urgency="this_week",
        ))
        save_curation(self.config.data_dir, items)

    def tearDown(self):
        self.tmp.cleanup()

    def render(self):
        state = web._build_state(self.config.output_dir, self.config.data_dir, item_limit=None)
        state["relevance"] = web._reading_list_relevance(state["curation_items"], self.config, self.config.data_dir, self.config.output_dir)
        state["curation_items"] = sorted(state["curation_items"], key=lambda item: -state["relevance"][item.id])
        return web._render_pool_panel(state["curation_items"], state["relevance"])

    def test_every_item_most_relevant_first_with_sort_data(self):
        page = self.render()
        rows = re.findall(r"<details class='row' id='row-([^']+)'", page)
        self.assertEqual(206, len(rows))
        self.assertEqual("best", rows[0])
        best = re.search(r"<details class='row' id='row-best'([^>]*)>", page).group(1)
        self.assertIn("data-added='2026-10-27T09:00:00+00:00'", best)
        self.assertIn("data-published='2026-10-20T00:00:00+00:00'", best)
        self.assertIn("data-rating='4.5'", best)
        self.assertIn("data-urgency='1'", best)
        self.assertIn("published 20 Oct 2026 · added 27 Oct 2026", page)
        self.assertEqual(["relevance", "added", "published", "rating", "urgency"], re.findall(r"data-sort='(\w+)'", page))

    def test_api_state_keeps_its_cap(self):
        self.assertEqual(200, len(web._build_state(self.config.output_dir, self.config.data_dir)["curation_items"]))


if __name__ == "__main__":
    unittest.main()
