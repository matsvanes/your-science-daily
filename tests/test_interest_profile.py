import json
import os
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from neuronews import profile_lookup, relevance, sources, web
from neuronews.config import AppConfig, load_config
from neuronews.fulltext import FullTextFinder, paper_refs
from neuronews.gitsync import SyncResult
from neuronews.interest_profile import (
    DEFAULT_DESCRIPTION,
    InterestMatcher,
    InterestProfile,
    Journal,
    KeyPaper,
    Researcher,
    load_interest_profile,
    save_interest_profile,
)
from neuronews.models import Paper, RankedPaper
from neuronews.profile_lookup import ResearcherCandidate

# These tests stand in for the network: an OpenAlex key in your shell
# mustn't send them to OpenAlex.
os.environ.pop("OPENALEX_API_KEY", None)

NOW = datetime(2026, 10, 28, tzinfo=timezone.utc)
WOOLRICH = Researcher("Mark Woolrich", "University of Oxford", "0000-0001-8460-8854", given_names="Mark", family_name="Woolrich")


def paper(title="T", authors=(), venue="Brain", url="https://pubmed.ncbi.nlm.nih.gov/1/"):
    return Paper(title, "An abstract about EEG.", url, "PubMed", NOW, authors=list(authors), venue=venue, identifier="1")


class ProfileFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_until_saved_then_round_trip(self):
        profile = load_interest_profile(self.data, ["meg", "eeg"])
        self.assertFalse(profile.saved)
        self.assertEqual((profile.description, profile.keywords), (DEFAULT_DESCRIPTION, ["meg", "eeg"]))
        save_interest_profile(self.data, InterestProfile(
            description="Brain states.", keywords=["HMM, MEG", "meg "], researchers=[WOOLRICH],
            journals=[Journal("NeuroImage", ["1053-8119"])], papers=[KeyPaper("Spontaneous activity", europe_pmc_id="MED:30061566")],
        ))
        loaded = load_interest_profile(self.data, ["ignored"])
        self.assertTrue(loaded.saved)
        self.assertEqual(loaded.keywords, ["hmm", "meg"])
        self.assertEqual(loaded.researchers, [WOOLRICH])
        self.assertEqual(loaded.papers[0].key, "med:30061566")

    def test_saved_keywords_become_the_configs(self):
        save_interest_profile(self.data, InterestProfile(keywords=["hidden markov model"]))
        with mock.patch.dict("os.environ", {"NEURONEWS_DATA_DIR": str(self.data), "NEURONEWS_KEYWORDS": ""}):
            self.assertEqual(load_config().keywords, ["hidden markov model"])


class MatcherTest(unittest.TestCase):
    def test_reasons_and_bonus(self):
        matcher = InterestMatcher(
            InterestProfile(researchers=[WOOLRICH, Researcher("Mats W.J. van Es")], journals=[Journal("NeuroImage", ["1053-8119"])]),
            {"https://x/": ["citing your key paper 'Y'"]},
        )
        hit = paper(authors=["Woolrich MW", "Someone Else"], venue="Neuroimage", url="https://x/")
        self.assertEqual(matcher.reasons(hit), ["citing your key paper 'Y'", "by Mark Woolrich, whom you follow", "in NeuroImage, a journal you follow"])
        self.assertEqual(matcher.bonus(hit), 9.5)
        self.assertEqual(matcher.reasons(paper(authors=["Nick Woolrich", "Jan van Es"])), [])
        self.assertEqual(matcher.reasons(paper(authors=["van Es MWJ"])), ["by Mats W.J. van Es, whom you follow"])

    def test_followed_researcher_ranks_up(self):
        ranked = relevance.rank_papers(
            [paper("Plain", url="a"), paper("By Woolrich", authors=["Mark Woolrich"], url="b")], ["eeg"],
            interest=InterestMatcher(InterestProfile(researchers=[WOOLRICH])),
        )
        self.assertEqual(ranked[0].paper.title, "By Woolrich")
        self.assertGreaterEqual(ranked[0].score - ranked[1].score, 5.0)

    def test_screener_sees_the_profile_and_why(self):
        captured = {}

        def fake_call(base_url, api_key, payload, log_label, **kwargs):
            captured["prompt"] = payload["messages"][1]["content"]
            return json.dumps({"scores": [{"index": 1, "score": 8}]})

        config = AppConfig(keywords=["eeg"], output_dir=Path("out"), data_dir=Path("data"), openai_api_key="k")
        profile = InterestProfile(description="Brain states in MEG.", keywords=["meg"], researchers=[WOOLRICH], papers=[KeyPaper("Key one", authors="Vidaurre D", year="2018")])
        with mock.patch.object(relevance, "call_chat_completion", side_effect=fake_call):
            relevance.llm_filter_and_rank(
                [RankedPaper(paper(authors=["Mark Woolrich"]), 1.0)], config, top_n=3, interest=InterestMatcher(profile),
            )
        prompt = captured["prompt"]
        self.assertIn("their research is about: Brain states in MEG.", prompt)
        self.assertIn("follow closely: Mark Woolrich (University of Oxford)", prompt)
        self.assertIn("- Key one (Vidaurre D, 2018)", prompt)
        self.assertIn("Found because it's by Mark Woolrich, whom you follow.", prompt)


class ProfileFetchTest(unittest.TestCase):
    def test_one_query_per_entry_with_reasons(self):
        profile = InterestProfile(
            researchers=[WOOLRICH, Researcher("Jane Doe")],
            journals=[Journal("NeuroImage", ["1053-8119", "1095-9572"])],
            papers=[KeyPaper("Spontaneous cortical activity", europe_pmc_id="MED:30061566"), KeyPaper("Not in Europe PMC")],
        )
        queries = []
        record = {"pmid": "42", "title": "New paper", "abstractText": "EEG.", "firstPublicationDate": "2026-10-01"}

        def fake_get(url):
            queries.append(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["query"][0])
            return json.dumps({"resultList": {"result": [record]}})

        with mock.patch.object(sources, "_http_get", side_effect=fake_get):
            found = sources.fetch_profile_papers(profile, ["eeg"])
        self.assertEqual(len(queries), 4)
        self.assertIn('AUTHORID:"0000-0001-8460-8854" OR (AUTH:"Woolrich M" AND AFF:"Oxford")', queries[0])
        self.assertIn('(AUTH:"Doe J")', queries[1])
        self.assertIn('(ISSN:"1053-8119" OR ISSN:"1095-9572") AND (TITLE:"eeg" OR ABSTRACT:"eeg")', queries[2])
        self.assertIn("CITES:30061566_MED", queries[3])
        self.assertTrue(all("OPEN_ACCESS:y" in query for query in queries))
        self.assertEqual([reason for _, reason in found][2:], ["in NeuroImage, a journal you follow", "citing your key paper 'Spontaneous cortical activity'"])

    def test_preprints(self):
        arxiv = sources._paper_from_europe_pmc({"title": "A", "source": "PPR", "id": "PPR1", "doi": "10.48550/arXiv.2610.01234"})
        self.assertEqual((arxiv.source, arxiv.url), ("arXiv", "http://arxiv.org/abs/2610.01234"))
        biorxiv = {"title": "B", "source": "PPR", "id": "PPR1212634", "doi": "10.64898/x", "bookOrReportDetails": {"publisher": "bioRxiv"}}
        self.assertIsNone(sources._paper_from_europe_pmc(biorxiv))  # no full text in Europe PMC yet
        preprint = sources._paper_from_europe_pmc({**biorxiv, "inEPMC": "Y"})
        self.assertEqual((preprint.venue, preprint.identifier), ("bioRxiv", "PPR1212634"))
        self.assertEqual(paper_refs(preprint).ppr_id, "PPR1212634")
        self.assertTrue(FullTextFinder().available(preprint))


class LookupTest(unittest.TestCase):
    def test_researcher_by_name_lists_orcid_matches_and_a_name_only_option(self):
        orcid = {"expanded-result": [{"orcid-id": "0000-0001-8460-8854", "given-names": "mark", "family-names": "woolrich", "institution-name": ["University of Oxford"]}]}
        europe_pmc = {"hitCount": 248, "resultList": {"result": [{"title": "Latest", "pubYear": "2026"}]}}

        def fake_get(url, **kwargs):
            return json.dumps(orcid if "orcid" in url else europe_pmc)

        with mock.patch.object(profile_lookup, "_get", side_effect=fake_get):
            candidates, note = profile_lookup.find_researchers("Mark Woolrich", "Oxford")
        self.assertEqual(note, "")
        self.assertEqual([c.researcher.name for c in candidates], ["Mark Woolrich", "Mark Woolrich"])
        self.assertEqual(candidates[0].researcher.orcid, "0000-0001-8460-8854")
        self.assertEqual((candidates[0].paper_count, candidates[0].latest_paper), (248, "Latest (2026)"))
        self.assertEqual((candidates[1].researcher.orcid, candidates[1].researcher.affiliation), ("", "Oxford"))

    def test_blocked_scholar_page_says_what_to_do(self):
        with mock.patch.object(profile_lookup, "_get", return_value=None):
            candidates, note = profile_lookup.find_researchers("https://scholar.google.com/citations?user=x")
        self.assertEqual(candidates, [])
        self.assertIn("Type the name and university instead", note)

    def test_paper_queries(self):
        query = profile_lookup._paper_query
        self.assertEqual(query("https://doi.org/10.1038/s41467-018-05316-z"), 'DOI:"10.1038/s41467-018-05316-z"')
        self.assertEqual(query("https://pubmed.ncbi.nlm.nih.gov/30061566/"), "EXT_ID:30061566 AND SRC:MED")
        self.assertEqual(query("https://arxiv.org/abs/2610.01234v2"), 'DOI:"10.48550/arxiv.2610.01234"')
        self.assertIsNone(query("Spontaneous cortical activity"))


class ProfileDashboardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.config = AppConfig(keywords=["eeg"], output_dir=root / "out", data_dir=root / "data")
        for patch in [
            mock.patch.object(web, "pull_latest"),
            mock.patch.object(web, "sync_files", return_value=SyncResult(ok=True, detail="pushed")),
            mock.patch.dict("os.environ", {"NEURONEWS_DASHBOARD_PASSWORD": ""}),
        ]:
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
            body = response.read().decode()
            return json.loads(body) if path.startswith("/api/") else body

    def post(self, path, form):
        request = urllib.request.Request(self.base + path + "?auth=", data=urllib.parse.urlencode(form).encode())
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read())

    def test_edit_profile_over_the_api(self):
        self.assertEqual(self.get("/api/profile")["keywords"], ["eeg"])
        result = self.post("/profile/keywords/add", {"keyword": "MEG, hidden markov model"})
        self.assertEqual(result["profile"]["keywords"], ["eeg", "meg", "hidden markov model"])
        self.assertIn(self.config.data_dir / "interest_profile.json", web.sync_files.call_args[0][1])
        added = self.post("/profile/researchers/add", {"name": "Mark Woolrich", "orcid": "0000-0001-8460-8854", "affiliation": "University of Oxford"})
        self.assertEqual(added["message"], "Added Mark Woolrich.")
        self.assertFalse(self.post("/profile/researchers/add", {"name": "Mark Woolrich", "orcid": "0000-0001-8460-8854"})["ok"])
        self.post("/profile/journals/add", {"title": "NeuroImage", "issns": "1053-8119, 1095-9572"})
        self.assertEqual(self.get("/api/profile")["journals"][0]["issns"], ["1053-8119", "1095-9572"])
        self.post("/profile/description", {"description": "Brain states."})
        removed = self.post("/profile/researchers/remove", {"key": "0000-0001-8460-8854"})
        self.assertEqual(removed["profile"]["researchers"], [])
        self.assertEqual(removed["profile"]["description"], "Brain states.")

    def test_find_and_page(self):
        candidate = ResearcherCandidate(WOOLRICH, institutions=["University of Oxford"], paper_count=248, latest_paper="Latest (2026)")
        with mock.patch("neuronews.profile_web.find_researchers", return_value=([candidate], "")):
            found = self.get("/api/profile/find?kind=researcher&q=Mark+Woolrich&affiliation=Oxford")
            page = self.get("/profile?find=researcher&q=Mark+Woolrich")
        self.assertEqual(found["candidates"][0]["researcher"]["orcid"], "0000-0001-8460-8854")
        self.assertIn("248 papers in Europe PMC, latest: Latest (2026)", page)
        self.assertIn("action='/profile/researchers/add'", page)
        self.assertIn("Your research profile", self.get("/"))


if __name__ == "__main__":
    unittest.main()
