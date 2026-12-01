import html
import json
import re
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from neuronews import fulltext, web
from neuronews.config import AppConfig
from neuronews.curation import add_curation_item, load_curation, match_items_for_full_text
from neuronews.fulltext import (
    FullTextFinder,
    clean_captured_text,
    doi_in_text,
    full_text_for_storage,
    paper_refs,
    sections_from_text,
    text_from_pdf,
)
from neuronews.gitsync import SyncResult
from neuronews.models import Paper
from neuronews.titlefetch import PageMetadata

NOW = datetime(2026, 10, 1, tzinfo=timezone.utc)
FILLER = "The participants completed the task while we recorded their brain activity with MEG."


def make_pdf(pages, title=None) -> bytes:
    """A minimal, valid PDF: one Helvetica text line per entry, per page."""
    def escape(text):
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objects, page_ids, next_id = {}, [], 4
    for lines in pages:
        page_id, content_id = next_id, next_id + 1
        next_id += 2
        stream = "BT /F1 9 Tf 40 760 Td 11 TL " + " ".join(f"({escape(line)}) Tj T*" for line in lines) + " ET"
        objects[content_id] = f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>"
        )
        page_ids.append(page_id)
    objects[1] = "<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = f"<< /Type /Pages /Kids [{' '.join(f'{i} 0 R' for i in page_ids)}] /Count {len(page_ids)} >>"
    objects[3] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    info_id = None
    if title:
        info_id = next_id
        objects[info_id] = f"<< /Title ({escape(title)}) >>"
    out, offsets = b"%PDF-1.4\n", {}
    for object_id in sorted(objects):
        offsets[object_id] = len(out)
        out += f"{object_id} 0 obj\n{objects[object_id]}\nendobj\n".encode("latin-1")
    xref, size = len(out), max(objects) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offsets[i]:010d} 00000 n \n" for i in range(1, size)).encode()
    info = f" /Info {info_id} 0 R" if info_id else ""
    out += f"trailer\n<< /Size {size} /Root 1 0 R{info} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def body_lines(section, n=30):
    # Varied, like real text - identical lines on every page are running heads.
    return [f"{section} sentence {i}: {FILLER}" for i in range(n)]


def paper_pages():
    return [
        ["Journal of Tests", "Laminar MEG resolves cortical depth in humans", "https://doi.org/10.1038/s41467-026-11111-x",
         "Abstract", "We show depth-resolved inference.", "Introduction"] + body_lines("Intro") + ["1"],
        ["Journal of Tests", "Methods"] + body_lines("Methods") + ["Results"] + body_lines("Results") + ["2"],
        ["Journal of Tests", "Discussion"] + body_lines("Discussion") + ["References", "1. Smith J. Old paper. 2001.", "3"],
    ]


class PdfTextTest(unittest.TestCase):
    def test_text_pages_and_title_without_running_heads(self):
        pdf = text_from_pdf(make_pdf(paper_pages(), title="Laminar MEG resolves cortical depth in humans"))
        self.assertEqual(pdf.pages, 3)
        self.assertEqual(pdf.title, "Laminar MEG resolves cortical depth in humans")
        self.assertIn("Laminar MEG resolves cortical depth in humans", pdf.text)
        self.assertIn("Methods", pdf.text.splitlines())
        self.assertNotIn("Journal of Tests", pdf.text)
        self.assertNotIn("2", [line.strip() for line in pdf.text.splitlines()])

    def test_junk_metadata_title_is_dropped(self):
        self.assertIsNone(text_from_pdf(make_pdf(paper_pages(), title="1-s2.0-S105381.pdf")).title)

    def test_not_a_pdf(self):
        with self.assertRaises(ValueError):
            text_from_pdf(b"<html>a login page</html>")


class CapturedTextTest(unittest.TestCase):
    def test_cleaning_rejoins_hyphenated_words(self):
        self.assertEqual(clean_captured_text("magneto-\nencephalography and MEG-\nBased\r\n\n\n\nnext"), "magnetoencephalography and MEG-\nBased\n\nnext")
        # PDFium's re-joined line-break hyphen, and a ligature.
        self.assertEqual(clean_captured_text("con\ufffestraints re\ufb02ect"), "constraints reflect")

    def test_doi_near_the_start(self):
        text = "Header\nhttps://doi.org/10.1038/S41467-026-11111-X.\n" + "x " * 100
        self.assertEqual(doi_in_text(text), "10.1038/s41467-026-11111-x")
        self.assertIsNone(doi_in_text("No identifier here. " * 10))

    def test_stored_format_keeps_sections_and_drops_references(self):
        stored = full_text_for_storage(clean_captured_text(text_from_pdf(make_pdf(paper_pages())).text))
        titles = [section.title for section in sections_from_text(stored)]
        self.assertEqual(titles, ["Introduction", "Methods", "Results", "Discussion"])
        self.assertNotIn("Old paper", stored)

    def test_unstructured_long_text_keeps_some_of_every_part(self):
        parts = [f"Part {i} begins here. " + "Words that fill the page. " * 400 for i in range(10)]
        text = "\n".join(parts) + "\nReferences\n" + "1. A reference. " * 200
        stored = full_text_for_storage(text)
        self.assertLessEqual(len(stored), fulltext.MAX_STORED_CHARS)
        self.assertIn("Part 0 begins", stored)
        self.assertIn("Part 9 begins", stored)
        self.assertNotIn("A reference", stored)


class MatchingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        add_curation_item(self.data, title="Laminar MEG resolves cortical depth in humans | Nature Communications", url="https://www.nature.com/articles/x", urgency="general")
        add_curation_item(self.data, title="Spindle dynamics in sleep", url="https://pubmed.ncbi.nlm.nih.gov/1/", urgency="tomorrow", doi="10.1016/j.sleep.2026.01.001")
        add_curation_item(self.data, title="Editorial", url="https://example.org/e", urgency="tomorrow")

    def tearDown(self):
        self.tmp.cleanup()

    def test_title_match_survives_site_suffix_and_line_breaks(self):
        text = "Article\nLaminar MEG resolves cor-\ntical depth in\nhumans\nAbstract..."
        matches = match_items_for_full_text(load_curation(self.data), clean_captured_text(text))
        self.assertEqual([(item.title.split(" |")[0], how) for item, how in matches], [("Laminar MEG resolves cortical depth in humans", "title")])

    def test_doi_match_comes_first(self):
        text = "Spindle dynamics in sleep\nLaminar MEG resolves cortical depth in humans\ndoi: 10.1016/J.SLEEP.2026.01.001"
        matches = match_items_for_full_text(load_curation(self.data), text, doi_in_text(text))
        self.assertEqual([(item.title.split(" |")[0], how) for item, how in matches],
                         [("Spindle dynamics in sleep", "doi"), ("Laminar MEG resolves cortical depth in humans", "title")])

    def test_short_titles_never_match(self):
        self.assertEqual(match_items_for_full_text(load_curation(self.data), "Editorial board and Editorial policies"), [])


class DoiFallbackTest(unittest.TestCase):
    def paper(self, url, doi=None):
        return Paper("T", "", url, "manual", NOW, doi=doi)

    def test_publisher_links_give_a_doi(self):
        self.assertEqual(paper_refs(self.paper("https://www.nature.com/articles/s41467-025-67740-2")).doi, "10.1038/s41467-025-67740-2")
        self.assertEqual(paper_refs(self.paper("https://elifesciences.org/articles/98765")).doi, "10.7554/elife.98765")
        self.assertIsNone(paper_refs(self.paper("https://www.sciencedirect.com/science/article/pii/S1053811923004275")).doi)

    def test_fetch_reads_the_doi_off_the_page_when_nothing_else_identifies_it(self):
        xml = "<article><body><sec><title>Results</title><p>" + "A finding. " * 400 + "</p></sec></body></article>"

        def fake_get(url, timeout=45.0):
            if "search" in url:
                self.assertIn("10.1016/j.neuroimage.2023.120001", urllib.parse.unquote(url))
                return json.dumps({"resultList": {"result": [{"doi": "10.1016/j.neuroimage.2023.120001", "pmcid": "PMC7", "isOpenAccess": "Y"}]}})
            return xml

        page = PageMetadata(doi="10.1016/j.neuroimage.2023.120001")
        with mock.patch.object(fulltext, "_http_get", side_effect=fake_get), \
                mock.patch("neuronews.titlefetch.enrich_paper_metadata", return_value=page) as scrape:
            text = FullTextFinder().fetch(self.paper("https://www.sciencedirect.com/science/article/pii/S1053811923004275"))
        scrape.assert_called_once()
        self.assertTrue(text.startswith("## Results"))


class FullTextEndpointsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.config = AppConfig(keywords=["eeg"], output_dir=root / "out", data_dir=root / "data")
        for patch in (
            mock.patch.object(web, "pull_latest"),
            mock.patch.object(web, "sync_files", return_value=SyncResult(ok=True, detail="pushed")),
            mock.patch.dict("os.environ", {"NEURONEWS_DASHBOARD_PASSWORD": ""}),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.item = add_curation_item(self.config.data_dir, title="Laminar MEG resolves cortical depth in humans", url="https://example.org/laminar", urgency="tomorrow")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web._make_handler(self.config, root))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def post(self, path, data, content_type="application/x-www-form-urlencoded"):
        request = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": content_type})
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read())

    def test_pdf_preview_then_attach(self):
        preview = self.post("/api/full-text/preview?auth=x", make_pdf(paper_pages()), "application/pdf")
        self.assertTrue(preview["ok"])
        self.assertEqual((preview["kind"], preview["pages"], preview["doi"]), ("pdf", 3, "10.1038/s41467-026-11111-x"))
        self.assertEqual([(m["item"]["id"], m["how"]) for m in preview["matches"]], [(self.item.id, "title")])
        self.assertIn("## Methods", preview["full_text"])
        self.assertEqual(load_curation(self.config.data_dir)[0].full_text, "")  # preview changes nothing

        attached = self.post("/curation/attach-full-text?auth=x", urllib.parse.urlencode({"item_id": self.item.id, "full_text": preview["full_text"]}).encode())
        self.assertTrue(attached["ok"])
        self.assertTrue(attached["item"]["has_full_text"])
        self.assertEqual(load_curation(self.config.data_dir)[0].full_text, preview["full_text"])

    def test_text_preview(self):
        text = "Laminar MEG resolves cortical depth in humans\nIntroduction\n" + "\n".join(body_lines("Intro", 60))
        preview = self.post("/api/full-text/preview?auth=x", urllib.parse.urlencode({"text": text}).encode())
        self.assertEqual((preview["kind"], preview["pages"]), ("text", None))
        self.assertEqual(preview["matches"][0]["item"]["id"], self.item.id)

    def test_too_little_text_and_unreadable_pdf(self):
        short = self.post("/api/full-text/preview?auth=x", urllib.parse.urlencode({"text": "Just the abstract."}).encode())
        self.assertFalse(short["ok"])
        self.assertIn("Select all", short["error"])
        broken = self.post("/api/full-text/preview?auth=x", b"%PDF-1.4 garbage", "application/pdf")
        self.assertEqual(broken, {"ok": False, "error": "Couldn't read that PDF."})

    def test_capture_from_another_address_finds_the_paper_by_title(self):
        # The bookmarklet sends the page's own URL - e.g. the publisher's page
        # of a paper saved from PubMed.
        text = "Laminar MEG resolves cortical depth in humans " + " ".join(body_lines("Results", 60))
        result = self.post("/curation/capture-full-text?auth=x", urllib.parse.urlencode({"url": "https://publisher.example/a/1", "full_text": text}).encode())
        self.assertTrue(result["ok"])
        self.assertTrue(load_curation(self.config.data_dir)[0].full_text)
        unrelated = self.post("/curation/capture-full-text?auth=x", urllib.parse.urlencode({"url": "https://x.example", "full_text": FILLER * 80}).encode())
        self.assertFalse(unrelated["ok"])

    def test_bookmarklets_page_fills_in_this_dashboard(self):
        with urllib.request.urlopen(self.base + "/bookmarklets") as response:
            page = response.read().decode()
        codes = re.findall(r"javascript:[^<\s]+", page)
        self.assertEqual(len(codes), 2)
        decoded = urllib.parse.unquote(html.unescape(codes[0]))
        self.assertIn(f'var DASHBOARD_URL = "{self.base}"', decoded)
        self.assertNotIn("YOUR_DASHBOARD_PASSWORD", decoded)

    def test_attach_to_a_removed_item(self):
        result = self.post("/curation/attach-full-text?auth=x", urllib.parse.urlencode({"item_id": "gone", "full_text": FILLER * 50}).encode())
        self.assertFalse(result["ok"])
        self.assertIn("no longer", result["error"])


if __name__ == "__main__":
    unittest.main()
