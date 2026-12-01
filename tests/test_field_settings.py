"""Your field's settings in the interest profile: the keyword ranking's word
lists, the screener's notes, the OpenAlex fields - and that nothing is
neuroscience-specific without them."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from neuronews import relevance, web
from neuronews.config import AppConfig, load_config
from neuronews.interest_profile import (
    NEUROSCIENCE_EXAMPLE, InterestMatcher, InterestProfile, load_interest_profile, save_interest_profile,
)
from neuronews.models import Paper, RankedPaper
from neuronews.profile_web import apply_change, profile_json, render_profile_page

NOW = datetime.now(timezone.utc)


def paper(title, abstract):
    return Paper(title, abstract, f"https://example.org/{abs(hash(title))}", "PubMed", NOW, identifier=title)


ECOLOGY = InterestProfile(
    description="Pollinator decline in agricultural landscapes.",
    keywords=["pollinator"],
    field_name="ecology",
    core_terms=["bumblebee", "wild bees"],
    broad_terms=["species", "habitat"],
    off_topic_terms=["honey production"],
    caution_terms=["pesticide residue"],
    screening_notes='- "pollinator" in plant breeding programmes',
    openalex_fields=["11", "23"],
)


class RankingTest(unittest.TestCase):
    def scores(self, papers, profile):
        return relevance.relevance_scores(papers, profile.keywords, interest=InterestMatcher(profile))

    def test_core_terms_rank_up_and_off_topic_words_down(self):
        core = paper("Bumblebee foraging", "Wild bees and pollinator visits across habitat edges.")
        broad = paper("Habitat change", "Species turnover in grassland habitat.")
        off = paper("Hive yields", "Pollinator management for honey production.")
        caution = paper("Field margins", "Pesticide residue in field margins and species counts.")
        core_s, broad_s, off_s, caution_s = self.scores([core, broad, off, caution], ECOLOGY)
        self.assertGreater(core_s, broad_s)
        self.assertGreater(broad_s, caution_s)
        # "pollinator" is a keyword, so a core term - but honey production sinks it.
        self.assertLess(off_s, core_s - 4)

    def test_no_field_terms_means_no_built_in_field(self):
        meg = paper("MEG oscillations", "Magnetoencephalography of brain dynamics and connectivity.")
        bees = paper("Bumblebee foraging", "Pollinator visits.")
        empty = InterestProfile(keywords=["pollinator"])
        meg_s, bees_s = self.scores([meg, bees], empty)
        self.assertGreater(bees_s, meg_s)
        # No core terms, no keywords: nothing to judge by - no penalty for anyone.
        self.assertEqual(self.scores([meg], InterestProfile()), self.scores([bees], InterestProfile()))

    def test_neuroscience_example_still_ranks_meg_up(self):
        example = InterestProfile(**NEUROSCIENCE_EXAMPLE)
        meg = paper("MEG oscillations", "Magnetoencephalography of brain dynamics and connectivity.")
        oncology = paper("Brain tumour MRI", "MRI in oncology patients with cancer.")
        meg_s, onc_s = self.scores([meg, oncology], example)
        self.assertGreater(meg_s, onc_s + 8)

    def test_screener_gets_the_notes_and_no_neuroscience_examples(self):
        candidates = [RankedPaper(paper("Bumblebee foraging", "Pollinator visits."), 5.0)]
        prompts = []

        def fake_call(base_url, key, payload, log_label=""):
            prompts.append(payload["messages"][1]["content"])
            return '{"scores": [{"index": 1, "score": 8}]}'

        config = AppConfig(keywords=["pollinator"], output_dir=Path("."), data_dir=Path("."), openai_api_key="k")
        with mock.patch.object(relevance, "call_chat_completion", side_effect=fake_call):
            relevance.llm_filter_and_rank(candidates, config, top_n=1, interest=InterestMatcher(ECOLOGY))
            relevance.llm_filter_and_rank(candidates, config, top_n=1, interest=InterestMatcher(InterestProfile(keywords=["x"])))
        self.assertIn("plant breeding programmes", prompts[0])
        self.assertIn("Their field: ecology.", prompts[0])
        for prompt in prompts:
            self.assertNotIn("connectivity", prompt)
            self.assertNotIn("MEG", prompt)
        self.assertNotIn("own notes", prompts[1])


class ProfileEditTest(unittest.TestCase):
    def test_term_lists_field_form_and_example(self):
        profile, message = apply_change(InterestProfile(), "/profile/core_terms/add", {"keyword": "Wild Bees, bumblebee"})
        self.assertEqual(["wild bees", "bumblebee"], profile.core_terms)
        profile, _ = apply_change(profile, "/profile/core_terms/remove", {"keyword": "wild bees"})
        self.assertEqual(["bumblebee"], profile.core_terms)
        profile, message = apply_change(profile, "/profile/field", {
            "field_name": "  ecology ", "screening_notes": "a\r\nb", "openalex_field": "23,11,99", "openalex_fields": "",
        })
        self.assertEqual(("ecology", "a\nb", ["11", "23"]), (profile.field_name, profile.screening_notes, profile.openalex_fields))
        # The example only fills what's empty.
        profile, message = apply_change(profile, "/profile/example", {})
        self.assertEqual(("ecology", ["bumblebee"]), (profile.field_name, profile.core_terms))
        self.assertEqual(NEUROSCIENCE_EXAMPLE["off_topic_terms"], profile.off_topic_terms)
        self.assertIsNone(apply_change(profile, "/profile/example", {})[0])

    def test_saved_and_shown(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_interest_profile(Path(tmp), ECOLOGY)
            loaded = load_interest_profile(Path(tmp))
        self.assertEqual(ECOLOGY.core_terms, loaded.core_terms)
        self.assertEqual(["11", "23"], loaded.openalex_fields)
        data = profile_json(loaded)
        self.assertEqual("ecology", data["field_name"])
        self.assertEqual("Neuroscience", data["openalex_field_names"]["28"])
        page = render_profile_page(loaded, "", "")
        self.assertIn("value='11' checked", page)
        self.assertIn("plant breeding", page)
        self.assertNotIn("Fill in the neuroscience example", page)
        self.assertIn("Fill in the neuroscience example", render_profile_page(InterestProfile(), "", ""))

    def test_checkbox_values_are_joined(self):
        import io

        class Handler:
            headers = {"Content-Length": "0"}

        body = b"openalex_field=11&openalex_field=23&field_name=a&field_name=b"
        handler = Handler()
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        self.assertEqual({"openalex_field": "11,23", "field_name": "b"}, web._read_form(handler))

    def test_podcast_description_from_the_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_interest_profile(Path(tmp), ECOLOGY)
            with mock.patch.dict("os.environ", {"NEURONEWS_DATA_DIR": tmp}):
                config = load_config(Path(tmp) / "no-config.json")
        self.assertEqual("A daily digest of new research papers in ecology.", config.podcast_description)
        self.assertEqual(["pollinator"], config.keywords)


if __name__ == "__main__":
    unittest.main()
