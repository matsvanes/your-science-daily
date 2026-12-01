import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from neuronews.curation import CurationItem
from neuronews.models import Paper
from neuronews.preferences import PreferenceModel, RatedPaper, collect_rated_papers
from neuronews.relevance import rank_papers

NOW = datetime.now(timezone.utc)


def paper(title, abstract, identifier=None):
    return Paper(title=title, abstract=abstract, url=f"https://x/{title[:10]}", source="PubMed", published_at=NOW, identifier=identifier)


TDCS = (
    "Transcranial direct current stimulation of prefrontal cortex during mindful walking",
    "We applied anodal tDCS to the dorsolateral prefrontal cortex while participants performed mindful walking, "
    "measuring EEG connectivity changes after stimulation sessions in a sham-controlled crossover design.",
)
TDCS_LIKE = (
    "High-definition tDCS over dorsolateral prefrontal cortex modulates working memory",
    "Anodal HD-tDCS stimulation sessions over the dorsolateral prefrontal cortex, sham-controlled, improved "
    "working memory; EEG connectivity was recorded before and after stimulation.",
)
MEG_DECODING = (
    "Decoding visual object categories from MEG with temporal generalization",
    "Multivariate decoding of magnetoencephalography responses to object images reveals the temporal dynamics "
    "of category representations, with temporal generalization matrices and source-level connectivity.",
)
SLEEP = (
    "Sleep spindles and slow oscillations coordinate memory consolidation",
    "Overnight polysomnography with high-density EEG shows sleep spindles nested in slow oscillations predict "
    "overnight memory consolidation in older adults.",
)


class PreferenceTest(unittest.TestCase):
    def model(self, rated, corpus=(), protected=("eeg", "meg", "connectivity", "decoding")):
        texts = [f"{t} {a}" for t, a in (TDCS, TDCS_LIKE, MEG_DECODING, SLEEP)] + list(corpus)
        return PreferenceModel(rated, corpus=texts, protected_terms=protected)

    def test_rating_scale_weighs_dislikes_more(self):
        self.assertEqual([RatedPaper("t", "", r).preference for r in (1, 2, 3, 4, 5)], [-1.0, -0.75, 0.0, 0.5, 1.0])

    def test_dislike_pushes_down_the_same_topic_not_core_methods(self):
        model = self.model([RatedPaper(*TDCS, rating=1)])
        _, same_topic = model.strengths(paper(*TDCS_LIKE))
        _, core_methods = model.strengths(paper(*MEG_DECODING))
        _, unrelated = model.strengths(paper(*SLEEP))
        self.assertGreater(same_topic, 0.5)
        # Shares "EEG connectivity" with the disliked paper - protected terms, so no penalty.
        self.assertEqual(core_methods, 0.0)
        self.assertEqual(unrelated, 0.0)

    def test_like_pulls_up_similar_papers(self):
        model = self.model([RatedPaper(*SLEEP, rating=5)])
        liked, disliked = model.strengths(paper("Sleep spindle density and slow oscillations predict consolidation",
                                                "Spindles coupled to slow oscillations during sleep predict memory consolidation."))
        self.assertGreater(liked, 0.3)
        self.assertEqual(disliked, 0.0)

    def test_neutral_ratings_and_no_ratings_change_nothing(self):
        self.assertFalse(self.model([RatedPaper(*TDCS, rating=3)]))
        self.assertEqual(self.model([]).strengths(paper(*TDCS_LIKE)), (0.0, 0.0))

    def test_ranking_drops_a_paper_on_a_disliked_topic(self):
        candidates = [paper(*TDCS_LIKE), paper(*MEG_DECODING)]
        keywords = ["eeg", "meg", "connectivity", "decoding"]
        before = [r.paper.title for r in rank_papers(candidates, keywords)]
        after = [r.paper.title for r in rank_papers(candidates, keywords, preferences=self.model([RatedPaper(*TDCS, rating=1)]))]
        tdcs_score_before = next(r.score for r in rank_papers(candidates, keywords) if r.paper.title == TDCS_LIKE[0])
        tdcs_score_after = next(r.score for r in rank_papers(candidates, keywords, preferences=self.model([RatedPaper(*TDCS, rating=1)])) if r.paper.title == TDCS_LIKE[0])
        self.assertLess(tdcs_score_after, tdcs_score_before - 4)
        self.assertEqual(after[0], MEG_DECODING[0])
        self.assertEqual(set(before), set(after))

    def test_collects_ratings_from_feedback_and_reading_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            data, out = Path(tmp, "data"), Path(tmp, "out")
            (out / "2026-09-01").mkdir(parents=True)
            data.mkdir()
            aired = {"score": 9, "matched_keywords": [], "paper": {
                "title": TDCS[0], "abstract": TDCS[1], "url": "https://x/1", "source": "PubMed",
                "published_at": NOW.isoformat(), "identifier": "42801828"}}
            (out / "2026-09-01" / "digest.json").write_text(json.dumps({"ranked_papers": [aired]}))
            # Ratings are keyed by identifier > doi > url > title; unknown keys are skipped.
            (data / "feedback.json").write_text(json.dumps({"42801828": 1.0, "no-such-paper": 2.0}))
            item = CurationItem(id="a", title=SLEEP[0], url="https://y", rating=5.0, abstract=SLEEP[1])
            rated = collect_rated_papers(data, out, [item, CurationItem(id="b", title="unrated", url="https://z")])
            self.assertEqual(sorted((r.title, r.rating) for r in rated), sorted([(TDCS[0], 1.0), (SLEEP[0], 5.0)]))


if __name__ == "__main__":
    unittest.main()
