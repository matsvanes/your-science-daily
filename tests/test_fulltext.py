import json
import os
import unittest
from datetime import datetime, timezone
from unittest import mock

from neuronews import fulltext
from neuronews.fulltext import (
    FullTextFinder,
    Section,
    condense,
    excerpt,
    paper_refs,
    sections_from_arxiv_html,
    sections_from_jats,
    sections_from_text,
)
from neuronews.models import Paper

# These tests stand in for the network: an OpenAlex key in your shell
# mustn't send them to OpenAlex.
os.environ.pop("OPENALEX_API_KEY", None)


def paper(**fields):
    defaults = dict(title="T", abstract="A", url="", source="PubMed", published_at=datetime(2026, 10, 1, tzinfo=timezone.utc))
    return Paper(**{**defaults, **fields})


ARXIV_PAGE = """
<html><body>
<header><h2 class="ltx_title ltx_title_section">Site header</h2></header>
<div class="ltx_page_main"><div class="ltx_page_content">
<article class="ltx_document">
<h1 class="ltx_title ltx_title_document">The Paper Title</h1>
<div class="ltx_authors">Ann Author</div>
<div class="ltx_abstract"><h6>Abstract</h6><p class="ltx_p">Abstract text.</p></div>
<section class="ltx_section">
<h2 class="ltx_title ltx_title_section"><span class="ltx_tag">1 </span>Introduction</h2>
<div class="ltx_para"><p class="ltx_p">Decoding works <cite class="ltx_cite ltx_citemacro_cite">[<a>1</a>]</cite>, as
<cite class="ltx_cite ltx_citemacro_citet">Smith et al. (2020)</cite> showed.</p></div>
</section>
<section class="ltx_section">
<h2 class="ltx_title ltx_title_section"><span class="ltx_tag">2 </span>Methods</h2>
<section class="ltx_subsection">
<h3 class="ltx_title ltx_title_subsection"><span class="ltx_tag">2.1 </span>Participants</h3>
<div class="ltx_para"><p class="ltx_p">We recorded <math alttext="N=24" display="inline"><mi>N</mi></math> people
at <math alttext="82.37\\%" display="inline"><mn>82</mn></math> accuracy<span class="ltx_note ltx_role_footnote">a footnote</span> overall.</p></div>
<table class="ltx_equation ltx_eqn_table"><tr><td><math alttext="E=mc^2" display="block"></math></td></tr></table>
<figure class="ltx_table"><figcaption>Table 1: Accuracy per group.</figcaption>
<table class="ltx_tabular"><tr><td>0.91</td></tr></table></figure>
</section>
</section>
<section class="ltx_section"><h2 class="ltx_title ltx_title_section">References</h2></section>
<section class="ltx_bibliography"><h2 class="ltx_title">References</h2><ul><li>Smith 2020</li></ul></section>
<section class="ltx_appendix"><h2 class="ltx_title ltx_title_appendix">Appendix A Extra</h2><p>Appendix text.</p></section>
</article>
</div></div>
<footer>arXiv footer</footer>
</body></html>
"""

JATS = """<?xml version="1.0"?>
<!DOCTYPE article PUBLIC "-//NLM//DTD JATS//EN" "JATS.dtd">
<article xmlns:mml="http://www.w3.org/1998/Math/MathML" xmlns:xlink="http://www.w3.org/1999/xlink">
<front><article-meta><abstract><p>Abstract.</p></abstract></article-meta></front>
<body>
<sec id="s1"><title>1. Introduction</title>
<p>Spindles matter (De Gennaro &amp; Ferrara, <xref ref-type="bibr">2003</xref>) and more&nbsp;so [<xref ref-type="bibr">12</xref>].</p>
</sec>
<sec sec-type="methods"><title>Methods</title>
<sec><title>Recording</title>
<p>EEG at <inline-formula><mml:math alttext="250\\,\\mathrm{Hz}"><mml:mn>250</mml:mn></mml:math></inline-formula> in 24 dogs.
<fig id="f1"><label>Figure 1</label><caption><p>Spindle topography.</p></caption><graphic xlink:href="f1.jpg"/></fig></p>
<table-wrap><label>Table 1</label><caption><p>Sample sizes.</p></caption><table><tr><td>24</td></tr></table></table-wrap>
</sec>
</sec>
<sec sec-type="ack"><title>Acknowledgements</title><p>Thanks.</p></sec>
<sec><title>Funding Statement</title><p>Money.</p></sec>
<sec><title>Peer review</title><p>Reviewers said things.</p></sec>
<sec><title>Contributor Information</title><p>Who did what.</p></sec>
<sec sec-type="ref-list"><title>References</title><ref-list><ref>Ref.</ref></ref-list></sec>
</body>
<back><ref-list><ref>Back ref.</ref></ref-list></back>
</article>
"""


class ArxivHtmlTest(unittest.TestCase):
    def setUp(self):
        self.sections = sections_from_arxiv_html(ARXIV_PAGE)
        self.text = "\n".join(f"## {s.title}\n{s.text}" for s in self.sections)

    def test_keeps_body_sections_only(self):
        self.assertEqual([s.title for s in self.sections], ["Introduction", "Methods"])
        for unwanted in ("Site header", "Abstract text", "Ann Author", "Smith 2020", "Appendix text", "arXiv footer", "The Paper Title"):
            self.assertNotIn(unwanted, self.text)

    def test_citations_numeric_dropped_textual_kept(self):
        self.assertIn("Decoding works, as Smith et al. (2020) showed.", self.text)

    def test_inline_maths_kept_display_and_tables_dropped(self):
        self.assertIn("We recorded N=24 people at 82.37% accuracy overall.", self.text)
        self.assertNotIn("E=mc", self.text)
        self.assertNotIn("0.91", self.text)
        self.assertIn("Table 1: Accuracy per group.", self.text)

    def test_subsection_heading_marked(self):
        self.assertIn("### Participants", self.sections[1].text)


class JatsTest(unittest.TestCase):
    def setUp(self):
        self.sections = sections_from_jats(JATS)
        self.text = "\n".join(s.text for s in self.sections)

    def test_body_sections_without_back_matter(self):
        self.assertEqual([s.title for s in self.sections], ["Introduction", "Methods"])
        for unwanted in ("Thanks", "Money", "Ref.", "Abstract.", "Reviewers", "Who did what"):
            self.assertNotIn(unwanted, self.text)

    def test_author_year_citations_keep_their_year(self):
        self.assertIn("(De Gennaro & Ferrara, 2003) and more so.", self.sections[0].text)

    def test_formulas_and_floats(self):
        self.assertIn("EEG at 250 Hz in 24 dogs.", self.text)
        self.assertIn("Figure 1: Spindle topography.", self.text)
        self.assertIn("Table 1: Sample sizes.", self.text)
        self.assertNotIn("<", self.text)

    def test_unparseable_xml_gives_nothing(self):
        self.assertEqual(sections_from_jats("<article><body><p>broken"), [])


class PeopleTest(unittest.TestCase):
    def test_corresponding_by_flag_link_or_note(self):
        from neuronews.fulltext import people_from_jats

        def article(contribs, notes=""):
            return f"<article><front><article-meta><contrib-group>{contribs}</contrib-group>{notes}</article-meta></front><body/></article>"

        def contrib(given, surname, extra="", attrs=' contrib-type="author"'):
            return f"<contrib{attrs}><name><surname>{surname}</surname><given-names>{given}</given-names></name>{extra}</contrib>"

        flagged = people_from_jats(article(contrib("Ann", "Lee") + contrib("Bo", "Kim", attrs=' contrib-type="author" corresp="yes"')))
        self.assertEqual((flagged.authors, flagged.corresponding), (["Ann Lee", "Bo Kim"], ["Bo Kim"]))
        linked = people_from_jats(article(contrib("Ann", "Lee", '<xref ref-type="corresp" rid="c1"/>') + contrib("Bo", "Kim")))
        self.assertEqual(linked.corresponding, ["Ann Lee"])
        noted = people_from_jats(article(contrib("Ann", "Lee", attrs="") + contrib("Bo", "Kim", attrs=""),
                                         "<author-notes><fn><p>Correspondence: Bo Kim, bo@x.org</p></fn></author-notes>"))
        self.assertEqual(noted.corresponding, ["Bo Kim"])
        editors = people_from_jats(article(contrib("Ed", "Itor", attrs=' contrib-type="editor"')))
        self.assertEqual(editors.authors, [])


class CondenseTest(unittest.TestCase):
    def test_short_text_kept_whole(self):
        sections = [Section("Introduction", "Intro."), Section("Results", "Found it.")]
        self.assertEqual(condense(sections, 1000), "## Introduction\n\nIntro.\n\n## Results\n\nFound it.")

    def test_long_text_trimmed_with_results_getting_most(self):
        sentence = "This is a sentence of filler text. "
        sections = [
            Section("Introduction", "\n\n".join([sentence * 10] * 20)),
            Section("Methods", "\n\n".join([sentence * 10] * 20)),
            Section("Results", "\n\n".join([sentence * 10] * 20)),
            Section("Discussion", "\n\n".join([sentence * 10] * 20)),
        ]
        text = condense(sections, 10_000)
        self.assertLessEqual(len(text), 10_000)
        parts = {s.title: len(s.text) for s in sections_from_text(text)}
        self.assertEqual(set(parts), {"Introduction", "Methods", "Results", "Discussion"})
        self.assertEqual(max(parts, key=parts.get), "Results")
        self.assertEqual(min(parts, key=parts.get), "Introduction")
        self.assertIn("[…]", text)

    def test_short_sections_keep_everything_and_free_room(self):
        long = "\n\n".join(["Word " * 100] * 40)
        text = condense([Section("Results", long), Section("Discussion", "Short caveat.")], 5_000)
        self.assertIn("Short caveat.", text)
        self.assertGreater(len(text), 4_000)

    def test_subsections_each_keep_some(self):
        methods = "\n\n".join(f"### Part {i}\n\n" + ("Detail sentence here. " * 60) for i in range(4))
        text = condense([Section("Methods", methods)], 3_000)
        for i in range(4):
            self.assertIn(f"### Part {i}", text)


class ExcerptTest(unittest.TestCase):
    def test_stored_format_round_trips(self):
        stored = "## Introduction\n\nIntro.\n\n## Results\n\nFound it."
        self.assertEqual([s.title for s in sections_from_text(stored)], ["Introduction", "Results"])
        self.assertEqual(excerpt(stored, 10_000), stored)

    def test_captured_page_text_split_on_headings(self):
        page = "Skip to content\nMenu\nIntroduction\nWhy.\nMethods\nHow.\nResults\nWhat.\nReferences\n1. A ref\nCookie banner"
        sections = sections_from_text(page)
        self.assertEqual([s.title for s in sections], ["Introduction", "Methods", "Results"])
        self.assertNotIn("Cookie", " ".join(s.text for s in sections))

    def test_unstructured_text_trimmed_from_the_start(self):
        text = "\n\n".join(["A sentence that goes on. " * 20] * 50)
        self.assertLessEqual(len(excerpt(text, 3_000)), 3_000)


class PaperRefsTest(unittest.TestCase):
    def test_arxiv_from_identifier_url_or_doi(self):
        self.assertEqual(paper_refs(paper(identifier="http://arxiv.org/abs/2608.13492v1")).arxiv_id, "2608.13492v1")
        self.assertEqual(paper_refs(paper(url="https://arxiv.org/abs/1610.08466?utm_source=x")).arxiv_id, "1610.08466")
        self.assertEqual(paper_refs(paper(url="https://arxiv.org/pdf/2604.24658")).arxiv_id, "2604.24658")
        self.assertEqual(paper_refs(paper(doi="10.48550/arXiv.2410.19643")).arxiv_id, "2410.19643")

    def test_pubmed_pmc_and_doi(self):
        refs = paper_refs(paper(identifier="42603228", url="https://pubmed.ncbi.nlm.nih.gov/42603228/", doi="10.1007/S12021-026-09810-4"))
        self.assertEqual((refs.pmid, refs.doi, refs.arxiv_id), ("42603228", "10.1007/s12021-026-09810-4", None))
        self.assertEqual(paper_refs(paper(url="https://pmc.ncbi.nlm.nih.gov/articles/PMC13477484/")).pmcid, "PMC13477484")
        self.assertEqual(paper_refs(paper(url="https://pubmed.ncbi.nlm.nih.gov/38362860/")).pmid, "38362860")

    def test_doi_cleaned_of_publisher_suffixes(self):
        refs = paper_refs(paper(url="https://www.biorxiv.org/content/10.1101/2025.10.02.680057v1.full.pdf"))
        self.assertEqual(refs.doi, "10.1101/2025.10.02.680057")


def europe_pmc(results):
    return json.dumps({"resultList": {"result": results}})


class FinderTest(unittest.TestCase):
    def test_prefetch_batches_and_respects_open_access(self):
        papers = [paper(identifier=str(1000 + i)) for i in range(45)]
        calls = []

        def fake_get(url, timeout=45.0):
            calls.append(url)
            return europe_pmc([
                {"pmid": "1000", "pmcid": "PMC1", "isOpenAccess": "Y"},
                {"pmid": "1001", "pmcid": "PMC2", "isOpenAccess": "N"},
                {"pmid": "1002", "isOpenAccess": "Y"},
            ])

        finder = FullTextFinder()
        with mock.patch.object(fulltext, "_http_get", side_effect=fake_get):
            finder.prefetch(papers)
            self.assertEqual(len(calls), 2)  # 40 + 5
            self.assertTrue(finder.available(papers[0]))
            self.assertFalse(finder.available(papers[1]))  # in PMC but not open access
            self.assertFalse(finder.available(papers[2]))  # no PMC copy
            self.assertEqual(len(calls), 2)  # answered from the cache
            self.assertTrue(finder.available(paper(identifier="http://arxiv.org/abs/2608.13492v1")))
            self.assertTrue(finder.available(paper(full_text="captured")))

    def test_fetch_uses_pmc_xml_and_rejects_stubs(self):
        body = "<article><body><sec><title>Results</title><p>" + "Real finding. " * 300 + "</p></sec></body></article>"
        stub = "<article><body><sec><title>Erratum</title><p>Fixed a typo.</p></sec></body></article>"
        responses = {
            "search": europe_pmc([{"pmid": "1", "pmcid": "PMC9", "isOpenAccess": "Y"}, {"pmid": "2", "pmcid": "PMC8", "isOpenAccess": "Y"}]),
            "PMC9/fullTextXML": body,
            "PMC8/fullTextXML": stub,
        }

        def fake_get(url, timeout=45.0):
            return next(value for key, value in responses.items() if key in url)

        finder = FullTextFinder()
        with mock.patch.object(fulltext, "_http_get", side_effect=fake_get):
            finder.prefetch([paper(identifier="1"), paper(identifier="2")])
            text = finder.fetch(paper(identifier="1"))
            self.assertTrue(text.startswith("## Results\n\nReal finding."))
            self.assertEqual(finder.fetch(paper(identifier="2")), "")

    def test_missing_arxiv_html_means_no_full_text(self):
        with mock.patch.object(fulltext, "_http_get", return_value=None), mock.patch.object(fulltext, "ARXIV_DELAY_SECONDS", 0):
            self.assertEqual(FullTextFinder().fetch(paper(identifier="http://arxiv.org/abs/2608.06230v1", source="arXiv")), "")

    def test_failed_lookup_is_retried_later(self):
        finder = FullTextFinder()
        with mock.patch.object(fulltext, "_http_get", return_value=None):
            self.assertFalse(finder.available(paper(identifier="5")))
        with mock.patch.object(fulltext, "_http_get", return_value=europe_pmc([{"pmid": "5", "pmcid": "PMC5", "isOpenAccess": "Y"}])):
            self.assertTrue(finder.available(paper(identifier="5")))


if __name__ == "__main__":
    unittest.main()
