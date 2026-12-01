import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from neuronews import pipeline
from neuronews.config import AppConfig
from neuronews.curation import add_curation_item, load_curation
from neuronews.models import Paper, RankedPaper
from neuronews.summarize import build_episode_script

# These tests stand in for the network: an OpenAlex key in your shell
# mustn't send them to OpenAlex.
os.environ.pop("OPENALEX_API_KEY", None)

FULL_TEXT = "## Results\n\n" + "A real finding. " * 300
NOW = datetime(2026, 10, 1, tzinfo=timezone.utc)


def make_config(root: Path, detailed=2, total=3) -> AppConfig:
    return AppConfig(
        keywords=["eeg", "meg"],
        output_dir=root / "out",
        data_dir=root / "data",
        max_detailed_papers=detailed,
        max_papers_total=total,
        openai_api_key="test-key",
    )


def add(config, title, urgency, full_text="", url=None, identifier=None):
    return add_curation_item(
        config.data_dir,
        title=title,
        url=url or f"https://example.org/{title}",
        urgency=urgency,
        abstract=f"An EEG study called {title}.",
        paper_identifier=identifier,
        full_text=full_text,
    )


class FakeFinder:
    """Full text exists for the titles in `texts`; `available` also
    believes in `optimistic` ones, whose fetch then fails (PDF-only arXiv)."""

    def __init__(self, texts, optimistic=()):
        self.texts = texts
        self.optimistic = set(optimistic)

    def prefetch(self, papers):
        list(papers)

    def available(self, paper):
        return bool(paper.full_text) or paper.title in self.texts or paper.title in self.optimistic

    def fetch(self, paper):
        return paper.full_text or self.texts.get(paper.title, "")


class TrustedPapersTest(unittest.TestCase):
    def test_only_tomorrow_items_with_full_text_air(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
            first = add(config, "first", "tomorrow", FULL_TEXT)
            add(config, "no-text", "tomorrow")
            second = add(config, "second", "tomorrow", FULL_TEXT)
            add(config, "pool", "general", FULL_TEXT)
            ranked, consumed = pipeline._trusted_papers_from_curation(load_curation(config.data_dir), config)
        self.assertEqual([item.paper.title for item in ranked], ["first", "second"])
        self.assertEqual(consumed, [first.id, second.id])
        self.assertTrue(all(item.paper.full_text for item in ranked))


class ScriptGuardTest(unittest.TestCase):
    def test_refuses_to_narrate_a_paper_without_full_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
        papers = [
            RankedPaper(paper=Paper("With text", "abs", "u1", "arXiv", NOW, full_text=FULL_TEXT), score=1.0),
            RankedPaper(paper=Paper("Abstract only", "abs", "u2", "PubMed", NOW), score=1.0),
        ]
        with mock.patch("neuronews.summarize._generate_script_via_llm") as llm:
            with self.assertRaisesRegex(SystemExit, "Abstract only"):
                build_episode_script(papers, config)
            llm.assert_not_called()


class RunPipelineTest(unittest.TestCase):
    def test_no_full_text_anywhere_fails_without_creating_the_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
            add(config, "paywalled", "tomorrow")
            with mock.patch.object(pipeline, "FullTextFinder", return_value=FakeFinder({})):
                with self.assertRaisesRegex(SystemExit, "nothing to narrate"):
                    pipeline.run_pipeline(config)
            self.assertFalse(any(config.output_dir.glob("*/")))
            self.assertEqual(len(load_curation(config.data_dir)), 1)

    def test_a_second_run_on_the_same_day_does_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
            add(config, "staged", "tomorrow", FULL_TEXT)
            today = config.output_dir / datetime.now(timezone.utc).strftime("%Y-%m-%d")
            today.mkdir(parents=True)
            (today / "digest.json").write_text("{}", encoding="utf-8")
            with mock.patch.object(pipeline, "_build_and_write_episode") as build:
                self.assertEqual(pipeline.run_pipeline(config), {})
            build.assert_not_called()
            self.assertEqual([item.title for item in load_curation(config.data_dir)], ["staged"])

    def test_late_tomorrow_pick_gets_its_full_text_fetched(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp))
            add(config, "late-arxiv-pick", "tomorrow", url="https://arxiv.org/abs/2608.13492")
            add(config, "paywalled", "tomorrow")
            finder = FakeFinder({"late-arxiv-pick": FULL_TEXT})
            with mock.patch.object(pipeline, "FullTextFinder", return_value=finder), \
                    mock.patch.object(pipeline, "_build_and_write_episode", return_value={"ok": True}) as build:
                pipeline.run_pipeline(config)
            ranked = build.call_args[0][0]
            self.assertEqual([item.paper.title for item in ranked], ["late-arxiv-pick"])
            self.assertEqual(ranked[0].paper.full_text, FULL_TEXT.strip())
            # The paywalled one stays in the list, still tagged, for you to deal with.
            remaining = load_curation(config.data_dir)
            self.assertEqual([(item.title, item.urgency) for item in remaining], [("paywalled", "tomorrow")])


class AiredCheckTest(unittest.TestCase):
    def test_a_paper_that_aired_under_another_identifier_is_recognised(self):
        from neuronews.archive import already_aired_keys
        from neuronews.curation import paper_identifying_values
        from neuronews.pipeline import _digest_to_json
        from neuronews.models import Digest

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out" / "2026-09-01"
            out.mkdir(parents=True)
            aired = Paper("Laminar MEG", "abs", "https://arxiv.org/abs/2601.00001", "arXiv", NOW, doi="10.1/abc", identifier="http://arxiv.org/abs/2601.00001v1")
            digest = Digest(generated_at=NOW, keywords=[], ranked_papers=[RankedPaper(paper=aired, score=1.0)], chapters=[], summary_markdown="", transcript="")
            (out / "digest.json").write_text(_digest_to_json(digest), encoding="utf-8")
            keys = already_aired_keys(Path(tmp) / "out")
        journal_version = Paper("Laminar MEG", "abs", "https://pubmed.ncbi.nlm.nih.gov/9/", "PubMed", NOW, doi="10.1/ABC", identifier="9")
        unrelated = Paper("Something else", "abs", "https://pubmed.ncbi.nlm.nih.gov/8/", "PubMed", NOW, identifier="8")
        self.assertTrue(paper_identifying_values(journal_version) & keys)
        self.assertFalse(paper_identifying_values(unrelated) & keys)


class PreviewTest(unittest.TestCase):
    def test_stages_only_papers_whose_full_text_was_retrieved(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp), detailed=2, total=3)
            add(config, "my-paywalled-pick", "tomorrow")  # can't air, so doesn't take a slot
            pool = add(config, "open-pool-item", "general")
            fetched = [
                Paper("pdf-only-arxiv", "An EEG decoding study.", "https://arxiv.org/abs/2608.06230", "arXiv", NOW, identifier="http://arxiv.org/abs/2608.06230v1"),
                Paper("open-pubmed", "An EEG connectivity study.", "https://pubmed.ncbi.nlm.nih.gov/1/", "PubMed", NOW, identifier="1"),
                Paper("paywalled-pubmed", "An EEG oscillation study.", "https://pubmed.ncbi.nlm.nih.gov/2/", "PubMed", NOW, identifier="2"),
            ]
            finder = FakeFinder({"open-pubmed": FULL_TEXT, "open-pool-item": FULL_TEXT}, optimistic={"pdf-only-arxiv"})
            seen = {}

            def fake_llm(candidates, config, top_n, preferences=None, interest=None):
                seen["titles"] = [item.paper.title for item in candidates]
                return candidates[:top_n]

            with mock.patch.object(pipeline, "fetch_recent_papers", return_value=fetched), \
                    mock.patch.object(pipeline, "FullTextFinder", return_value=finder), \
                    mock.patch.object(pipeline, "llm_filter_and_rank", side_effect=fake_llm):
                added = pipeline.generate_tomorrow_preview(config)

            self.assertNotIn("paywalled-pubmed", seen["titles"])
            self.assertEqual(added, 2)
            items = {item.title: item for item in load_curation(config.data_dir)}
            self.assertEqual(items["open-pubmed"].urgency, "tomorrow")
            self.assertEqual(items["open-pubmed"].full_text, FULL_TEXT.strip())
            self.assertEqual(items["open-pool-item"].id, pool.id)  # promoted in place
            self.assertEqual(items["open-pool-item"].urgency, "tomorrow")
            self.assertTrue(items["open-pool-item"].full_text)
            self.assertNotIn("pdf-only-arxiv", items)
            self.assertEqual(items["my-paywalled-pick"].urgency, "tomorrow")


if __name__ == "__main__":
    unittest.main()


class RelevanceTopUpTest(unittest.TestCase):
    def rank(self, scores):
        import json as _json
        from neuronews import relevance

        with tempfile.TemporaryDirectory() as tmp:
            config = make_config(Path(tmp), detailed=4, total=10)
        candidates = [RankedPaper(paper=Paper(f"paper {i}", "An EEG study.", f"u{i}", "PubMed", NOW), score=1.0) for i in range(len(scores))]
        reply = _json.dumps({"scores": [{"index": i + 1, "score": score} for i, score in enumerate(scores)]})
        with mock.patch.object(relevance, "call_chat_completion", return_value=reply):
            return [item.paper.title for item in relevance.llm_filter_and_rank(candidates, config, top_n=10)]

    def test_thin_day_tops_up_only_with_plausibly_related_papers(self):
        self.assertEqual(self.rank([9, 0, 5, 2, 1]), ["paper 0", "paper 2"])

    def test_enough_relevant_papers_means_no_top_up(self):
        self.assertEqual(self.rank([9, 8, 7, 6, 5, 0]), ["paper 0", "paper 1", "paper 2", "paper 3"])
