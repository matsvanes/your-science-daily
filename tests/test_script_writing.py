import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from neuronews import summarize
from neuronews.config import AppConfig
from neuronews.models import Paper, RankedPaper
from neuronews.sources import _clean_markup, _paper_from_europe_pmc

NOW = datetime(2026, 10, 1, tzinfo=timezone.utc)
FULL_TEXT = "## Results\n\n" + "They found a clear effect in 24 people. " * 200


def ranked(title, venue="Brain", authors=("Kai Zhang", "Wei Wang")):
    paper = Paper(title, "An abstract.", f"https://example.org/{title}", "PubMed", NOW, authors=list(authors), venue=venue, full_text=FULL_TEXT)
    return RankedPaper(paper=paper, score=1.0)


class FakeLLM:
    """Stands in for call_chat_completion: plain prose for paper segments,
    JSON for the frame."""

    def __init__(self, segment_words=600):
        self.segment_words = segment_words
        self.prompts = []

    def __call__(self, base_url, api_key, payload, log_label, expect_json=True, timeout_seconds=180, **kwargs):
        prompt = payload["messages"][1]["content"]
        self.prompts.append(prompt)
        if not expect_json:
            return "**Question.** " + "They recorded people. " * (self.segment_words // 3)
        indices = [int(i) for i in __import__("re").findall(r"^\[(\d+)\] target", prompt, flags=__import__("re").MULTILINE)]
        return json.dumps({
            "intro": "Here's what's new today.",
            "brief": [{"index": i, "text": "A quick look at a neat result."} for i in indices],
            "outro": "That's all for today.",
        })


class ScriptWritingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.config = AppConfig(keywords=["eeg"], output_dir=root / "out", data_dir=root / "data",
                                max_detailed_papers=2, max_papers_total=3, target_episode_minutes=20, openai_api_key="k")

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_call_per_in_depth_paper_plus_one_for_the_frame(self):
        fake = FakeLLM()
        papers = [ranked("First."), ranked("Second"), ranked("Third")]
        with mock.patch.object(summarize, "call_chat_completion", side_effect=fake):
            script = summarize.build_episode_script(papers, self.config, generated_at=NOW)
        self.assertEqual(len(fake.prompts), 3)
        self.assertIn("Title: First\n", fake.prompts[0])
        self.assertIn("FULL TEXT:", fake.prompts[0])
        self.assertEqual([s.kind for s in script.segments], ["intro", "detailed", "detailed", "brief", "outro"])
        self.assertEqual([s.role for s in script.segments[1:3]], ["voice_a", "voice_b"])
        first = script.segments[1].text
        # Lead-in in code, title's own full stop dropped; markdown stripped.
        self.assertTrue(first.startswith("First, published in Brain. First author: Kai Zhang; senior author: Wei Wang. Question. They recorded"))
        self.assertNotIn("**", first)
        self.assertEqual(script.segments[3].paper_index, 3)
        self.assertIn("A quick look at a neat result.", script.segments[3].text)

    def test_too_short_segment_is_retried_once(self):
        fake = FakeLLM(segment_words=30)
        with mock.patch.object(summarize, "call_chat_completion", side_effect=fake):
            summarize.build_episode_script([ranked("Only")], self.config, generated_at=NOW)
        self.assertEqual(len(fake.prompts), 3)  # segment, its retry, frame

    def test_failed_call_fails_the_script(self):
        with mock.patch.object(summarize, "call_chat_completion", return_value=None):
            with self.assertRaisesRegex(SystemExit, "Script-writing LLM call failed"):
                summarize.build_episode_script([ranked("Only")], self.config, generated_at=NOW)

    def test_overlong_segment_is_trimmed_at_a_sentence(self):
        fake = FakeLLM(segment_words=6000)
        with mock.patch.object(summarize, "call_chat_completion", side_effect=fake):
            script = summarize.build_episode_script([ranked("Only")], self.config, generated_at=NOW)
        budget = summarize.segment_word_budgets(20, self.config.speaking_wpm, 2, 1)["detailed"][0]
        self.assertLessEqual(len(script.segments[1].text.split()), budget * 1.3 + 30)
        self.assertTrue(script.segments[1].text.endswith("."))

    def test_who_wrote_it(self):
        people = summarize._people_sentence
        self.assertEqual(people(["A Ab", "B Bc", "C Cd"], ["C Cd"]), "First author: A Ab; corresponding author: C Cd.")
        self.assertEqual(people(["A Ab", "B Bc"], ["A Ab"]), "First and corresponding author: A Ab.")
        self.assertEqual(people(["A Ab", "B Bc", "C Cd"], []), "First author: A Ab; senior author: C Cd.")
        self.assertEqual(people([], []), "")

    def test_intro_is_a_lineup_and_recent_stock_openings_are_banned(self):
        for day, text in [("2026-09-28", "The gap is clear. Yes."), ("2026-09-29", "The gap is wide. No."), ("2026-09-30", "The gap is there. Maybe.")]:
            (self.config.output_dir / day).mkdir(parents=True)
            (self.config.output_dir / day / "transcript.txt").write_text(text)
        fake = FakeLLM()
        with mock.patch.object(summarize, "call_chat_completion", side_effect=fake):
            summarize.build_episode_script([ranked("First"), ranked("Second")], self.config, generated_at=NOW)
        self.assertIn('Don\'t start any sentence with: "The gap is"', fake.prompts[0])
        frame = fake.prompts[-1]
        self.assertIn("IN-DEPTH PAPERS (for the intro):\n[1] First - An abstract.", frame)
        self.assertNotIn("Here's what's new today", frame)

    def test_segment_wrapped_in_json_is_unwrapped(self):
        unwrap = summarize._unwrap_json_reply
        self.assertEqual(unwrap('{"script": "They did it."}'), "They did it.")
        self.assertEqual(unwrap('{ "script": "They did it.\\n\\nThen they'), "They did it.\n\nThen they")
        self.assertEqual(unwrap("Plain {text}."), "Plain {text}.")

    def test_venue_subtitle_dropped(self):
        paper = ranked("X", venue="Neurotherapeutics : the journal of the American Society").paper
        self.assertEqual(summarize.paper_venue(paper), "Neurotherapeutics")

    def test_clean_narration(self):
        text = "<think>plan</think>\n## Heading\n- They did this.\n1. Then that.\n\n**Bold** move."
        self.assertEqual(summarize._clean_narration(text), "Heading They did this. Then that. Bold move.")


class FramePromptTest(unittest.TestCase):
    def test_no_quick_mentions_means_none_announced(self):
        config = AppConfig(keywords=["eeg"], output_dir=Path("out"), data_dir=Path("data"), max_detailed_papers=2, max_papers_total=2,
                           target_episode_minutes=20, openai_api_key="k")
        fake = FakeLLM()
        with mock.patch.object(summarize, "call_chat_completion", side_effect=fake):
            summarize.build_episode_script([ranked("First"), ranked("Second")], config, generated_at=NOW)
        frame = fake.prompts[-1]
        self.assertNotIn("quick mention", frame.lower())
        self.assertNotIn('"brief"', frame)
        self.assertIn("These are the only papers today", frame)


class EuropePmcRecordTest(unittest.TestCase):
    def test_record_becomes_a_pubmed_paper(self):
        record = {
            "pmid": "42853069", "pmcid": "PMC1", "doi": "10.7554/elife.1", "firstPublicationDate": "2026-10-09",
            "title": "Spindles in &lt;i&gt;dogs&lt;/i&gt;.",
            "abstractText": "<h4>Background</h4>Sleep <i>matters</i>.",
            "authorList": {"author": [{"firstName": "Kai", "lastName": "Zhang", "fullName": "Zhang K"}, {"fullName": "Consortium X"}]},
            "journalInfo": {"journal": {"title": "eLife", "isoabbreviation": "Elife"}},
        }
        paper = _paper_from_europe_pmc(record)
        self.assertEqual(paper.title, "Spindles in dogs.")
        self.assertEqual(paper.abstract, "Background: Sleep matters.")
        self.assertEqual(paper.authors, ["Kai Zhang", "Consortium X"])
        self.assertEqual((paper.identifier, paper.source, paper.venue), ("42853069", "PubMed", "eLife"))
        self.assertEqual(paper.url, "https://pubmed.ncbi.nlm.nih.gov/42853069/")
        self.assertEqual(paper.published_at.date().isoformat(), "2026-10-09")

    def test_records_without_pmid_are_skipped(self):
        self.assertIsNone(_paper_from_europe_pmc({"pmcid": "PMC1", "title": "Not in PubMed yet"}))

    def test_clean_markup_keeps_words_together(self):
        self.assertEqual(_clean_markup("H<sub>2</sub>O and CO&lt;sub&gt;2&lt;/sub&gt;"), "H2O and CO2")


if __name__ == "__main__":
    unittest.main()
