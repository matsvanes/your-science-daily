import io
import os
import unittest
import urllib.error
from contextlib import redirect_stderr
from datetime import datetime, timezone
from unittest import mock

from neuronews import fulltext, openalex, pipeline, profile_lookup, sources
from neuronews.fulltext import FullTextFinder, paper_refs, sections_from_tei
from neuronews.interest_profile import InterestProfile, KeyPaper, Researcher
from neuronews.models import Paper
from neuronews.profile_web import apply_change

NOW = datetime(2026, 10, 28, tzinfo=timezone.utc)
WITH_KEY = {"OPENALEX_API_KEY": "secret-key"}
WITHOUT_KEY = {"OPENALEX_API_KEY": ""}


def work(**fields):
    defaults = {
        "id": "https://openalex.org/W1",
        "doi": "https://doi.org/10.1101/2026.10.01.123456",
        "title": "Travelling waves in human MEG",
        "type": "preprint",
        "publication_date": "2026-10-20",
        "ids": {"openalex": "https://openalex.org/W1", "doi": "https://doi.org/10.1101/2026.10.01.123456"},
        "authorships": [
            {"author": {"display_name": "Ada First"}, "is_corresponding": False},
            {"author": {"display_name": "Bo Last"}, "is_corresponding": True},
        ],
        "primary_location": {"raw_source_name": "bioRxiv", "source": {"display_name": "bioRxiv (Cold Spring Harbor Laboratory)"}},
        "abstract_inverted_index": {"Waves": [0], "travel.": [1]},
        "has_content": {"pdf": True, "grobid_xml": True},
    }
    return {**defaults, **fields}


TEI = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><body>
<div><head>Introduction</head><p><s>Waves travel.</s><s>We ask how <ref type="bibr" target="#b0">(1)</ref>.</s></p></div>
<div><head>Waves cross the cortex</head><p><s>A results paragraph citing <ref type="bibr">Smith et al., 2020</ref>.</s></p></div>
<div><head>Methods</head></div>
<div><head>Participants</head><p><s>Twenty people.</s></p></div>
<div><head n="2.2">Recordings</head><p><s>MEG at 1 kHz.</s></p></div>
<div><head>Acknowledgements</head><p><s>Thanks.</s></p></div>
<div><head>Discussion</head><p><s>It matters.</s></p></div>
<figure><head>Figure 1</head><figDesc>Figure 1: The waves.</figDesc></figure>
</body><back><div><listBibl/></div></back></text></TEI>"""


class PaperFromWorkTest(unittest.TestCase):
    def test_preprint_with_full_text_is_keyed_by_the_openalex_work(self):
        paper = openalex.paper_from_work(work())
        self.assertEqual("Preprint", paper.source)
        self.assertEqual("bioRxiv", paper.venue)
        self.assertEqual("https://doi.org/10.1101/2026.10.01.123456", paper.url)
        self.assertEqual("10.1101/2026.10.01.123456", paper.doi)
        self.assertEqual("Waves travel.", paper.abstract)
        self.assertEqual(["Ada First", "Bo Last"], paper.authors)
        self.assertEqual(["Bo Last"], paper.corresponding_authors)
        self.assertEqual("W1", paper_refs(paper).openalex_id)

    def test_pubmed_and_arxiv_papers_take_their_usual_shape(self):
        pubmed = openalex.paper_from_work(work(ids={"pmid": "https://pubmed.ncbi.nlm.nih.gov/4242"}, primary_location={"source": {"display_name": "NeuroImage"}}))
        self.assertEqual(("PubMed", "https://pubmed.ncbi.nlm.nih.gov/4242/", "4242", "NeuroImage"), (pubmed.source, pubmed.url, pubmed.identifier, pubmed.venue))
        arxiv = openalex.paper_from_work(work(doi="https://doi.org/10.48550/arXiv.2510.01234", has_content={}))
        self.assertEqual(("arXiv", "http://arxiv.org/abs/2510.01234"), (arxiv.source, arxiv.url))

    def test_no_full_text_route_means_no_paper(self):
        self.assertIsNone(openalex.paper_from_work(work(has_content={"pdf": False, "grobid_xml": False})))

    def test_keyword_filter_quotes_phrases(self):
        self.assertEqual('"functional connectivity"|meg', openalex.keyword_filter(["functional connectivity", "meg", " "]))


class RequestTest(unittest.TestCase):
    def test_nothing_is_asked_without_a_key(self):
        with mock.patch.dict(os.environ, WITHOUT_KEY), mock.patch("urllib.request.urlopen") as urlopen:
            self.assertIsNone(openalex.get("/works"))
            self.assertEqual([], openalex.search_authors("x"))
        urlopen.assert_not_called()

    def test_failures_never_print_the_key(self):
        error = urllib.error.HTTPError("https://api.openalex.org/works?api_key=secret-key", 429, "Too Many", {}, None)
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, WITH_KEY), mock.patch("urllib.request.urlopen", side_effect=error), redirect_stderr(stderr):
            self.assertIsNone(openalex.get("/works", {"filter": "doi:x"}))
        self.assertIn("429", stderr.getvalue())
        self.assertNotIn("secret-key", stderr.getvalue())


class TeiTest(unittest.TestCase):
    def test_sections_subsections_and_captions(self):
        sections = sections_from_tei(TEI)
        self.assertEqual(["Introduction", "Waves cross the cortex", "Methods", "Discussion", "Figures"], [s.title for s in sections])
        self.assertEqual("Waves travel. We ask how.", sections[0].text)
        self.assertIn("citing Smith et al., 2020.", sections[1].text)
        self.assertEqual("### Participants\n\nTwenty people.\n\n### Recordings\n\nMEG at 1 kHz.", sections[2].text)
        self.assertNotIn("Thanks", "".join(s.text for s in sections))
        self.assertEqual("Figure 1: The waves.", sections[4].text)


    def test_line_numbers_go_but_numbered_things_stay(self):
        text = "### Residual analysis 309 rescaling 310\n\nThe mean or 311 variance in 1,003 people, see Figure 2.\n\nNext Figure 3 and Figure 4 show the parameters 312 of K = 14 states over 30 runs. With 𝐾 = 3 and 𝐿 2 at 𝐾 = 4, (2) (3) (4), 2015; 2016; 2017."
        self.assertEqual(
            "### Residual analysis rescaling\n\nThe mean or variance in 1,003 people, see Figure 2.\n\nNext Figure 3 and Figure 4 show the parameters of K = 14 states over 30 runs. With 𝐾 = 3 and 𝐿 2 at 𝐾 = 4, (2) (3) (4), 2015; 2016; 2017.",
            fulltext._without_line_numbers(text),
        )


class FullTextFinderTest(unittest.TestCase):
    def test_openalex_work_is_fetched_last(self):
        paper = openalex.paper_from_work(work())
        long_tei = TEI.replace("Twenty people.", "Twenty people. " * 300)
        with mock.patch.dict(os.environ, WITH_KEY), mock.patch.object(openalex, "full_text_xml", return_value=long_tei) as download:
            finder = FullTextFinder()
            self.assertTrue(finder.available(paper))
            text = finder.fetch(paper)
        download.assert_called_once_with("W1")
        self.assertIn("## Methods", text)

    def test_doi_outside_pmc_is_looked_up_in_openalex(self):
        paper = Paper("T", "A", "https://pubmed.ncbi.nlm.nih.gov/77/", "PubMed", NOW, doi="10.1016/j.abc.2026.1", identifier="77")
        with mock.patch.dict(os.environ, WITH_KEY), mock.patch.object(fulltext, "_http_get", return_value='{"resultList": {"result": []}}'), \
                mock.patch.object(openalex, "works_with_full_text", return_value={"10.1016/j.abc.2026.1": "W9"}) as lookup:
            finder = FullTextFinder()
            finder.prefetch([paper])
            self.assertTrue(finder.available(paper))
        lookup.assert_called_once_with(["10.1016/j.abc.2026.1"])

    def test_without_a_key_openalex_is_not_a_route(self):
        paper = Paper("T", "A", "https://pubmed.ncbi.nlm.nih.gov/77/", "PubMed", NOW, doi="10.1016/j.abc.2026.1", identifier="77")
        with mock.patch.dict(os.environ, WITHOUT_KEY), mock.patch.object(fulltext, "_http_get", return_value='{"resultList": {"result": []}}'), \
                mock.patch.object(openalex, "works_with_full_text") as lookup:
            self.assertFalse(FullTextFinder().available(paper))
        lookup.assert_not_called()


class FetchTest(unittest.TestCase):
    def test_keyword_preprints_skip_arxiv_and_need_a_key(self):
        arxiv = work(id="https://openalex.org/W2", doi="https://doi.org/10.48550/arxiv.2510.1", title="An arXiv one")
        with mock.patch.dict(os.environ, WITH_KEY), mock.patch.object(openalex, "works", return_value=[work(), arxiv]) as query:
            papers = sources.fetch_openalex_preprints(["functional connectivity", "meg"], max_results_per_source=50)
        self.assertEqual(["Travelling waves in human MEG"], [p.title for p in papers])
        filters = query.call_args.args[0]
        self.assertEqual(("preprint", "true", '"functional connectivity"|meg'), (filters["type"], filters["has_content.grobid_xml"], filters["title_and_abstract.search"]))
        self.assertNotIn("primary_topic.field.id", filters)  # no fields chosen: every field
        with mock.patch.dict(os.environ, WITH_KEY), mock.patch.object(openalex, "works", return_value=[]) as query:
            sources.fetch_openalex_preprints(["meg"], fields=["28", "32"])
        self.assertEqual("28|32", query.call_args.args[0]["primary_topic.field.id"])
        with mock.patch.dict(os.environ, WITHOUT_KEY), mock.patch.object(sources, "fetch_arxiv_papers", return_value=[]), \
                mock.patch.object(sources, "fetch_europe_pmc_papers", return_value=[]), mock.patch.object(sources, "fetch_openalex_preprints") as preprints:
            sources.fetch_recent_papers(["meg"])
        preprints.assert_not_called()

    def test_profile_queries_by_author_id_and_cited_work(self):
        profile = InterestProfile(
            researchers=[Researcher("Mark Woolrich", orcid="0000-0001-8460-8854"), Researcher("Jo Nobody", openalex_id="A7")],
            papers=[KeyPaper("Key", doi="10.48550/arxiv.1234.5678")],
        )
        with mock.patch.dict(os.environ, WITH_KEY), \
                mock.patch.object(openalex, "author_by_orcid", return_value={"id": "https://openalex.org/A5"}), \
                mock.patch.object(openalex, "work_by_doi", return_value={"id": "https://openalex.org/W8"}), \
                mock.patch.object(openalex, "works", return_value=[work()]) as query:
            found = sources._openalex_profile_papers(profile, ["meg"], days=45, per_query=25)
        asked = [call.args[0] for call in query.call_args_list]
        self.assertEqual("A5", asked[0]["authorships.author.id"])
        self.assertEqual("A7", asked[1]["authorships.author.id"])
        self.assertEqual("W8", asked[2]["cites"])
        self.assertEqual("article|preprint|review", asked[0]["type"])
        self.assertEqual(["by Mark Woolrich, whom you follow", "by Jo Nobody, whom you follow", "citing your key paper 'Key'"], [reason for _, reason in found])


class MergeDuplicatesTest(unittest.TestCase):
    def test_first_copy_stays_and_takes_the_reasons(self):
        europe_pmc = Paper("Travelling waves in human MEG", "A", "https://europepmc.org/article/PPR/PPR1", "Preprint", NOW, doi="10.1101/2026.10.01.123456", identifier="PPR1")
        from_openalex = openalex.paper_from_work(work(title="Travelling Waves in Human MEG."))
        other = Paper("Something else entirely different", "A", "https://x.org/1", "PubMed", NOW)
        found_because = {from_openalex.url: ["by Bo Last, whom you follow"]}
        merged = pipeline._merge_duplicates([europe_pmc, other, from_openalex], found_because)
        self.assertEqual([europe_pmc, other], merged)
        self.assertEqual({europe_pmc.url: ["by Bo Last, whom you follow"]}, found_because)


class LookupTest(unittest.TestCase):
    def test_openalex_people_orcid_missed_are_offered(self):
        authors = [
            {"id": "https://openalex.org/A1", "display_name": "Mark Woolrich", "orcid": "https://orcid.org/0000-0001-8460-8854"},
            {"id": "https://openalex.org/A2", "display_name": "M. Woolrich", "orcid": None, "works_count": 12,
             "last_known_institutions": [{"display_name": "University of Oxford"}]},
        ]
        with mock.patch.dict(os.environ, WITH_KEY), mock.patch.object(openalex, "search_authors", return_value=authors):
            found = profile_lookup._openalex_authors("Mark Woolrich", {"0000-0001-8460-8854"})
        self.assertEqual(1, len(found))
        self.assertEqual(("M. Woolrich", "A2", "University of Oxford", 12, "OpenAlex"),
                         (found[0].researcher.name, found[0].researcher.openalex_id, found[0].researcher.affiliation, found[0].paper_count, found[0].counted_in))

    def test_adding_keeps_the_openalex_ids(self):
        profile, _ = apply_change(InterestProfile(), "/profile/researchers/add", {"name": "M. Woolrich", "openalex_id": "A2"})
        self.assertEqual("A2", profile.researchers[0].openalex_id)
        self.assertEqual("a2", profile.researchers[0].key)
        profile, _ = apply_change(profile, "/profile/papers/add", {"title": "Key", "openalex_id": "W8"})
        self.assertEqual("W8", profile.papers[0].openalex_id)


if __name__ == "__main__":
    unittest.main()
