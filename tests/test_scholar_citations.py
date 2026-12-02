"""Offline checks for citation correctness and safe cache refreshes."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/update_scholar_citations.py"
SPEC = importlib.util.spec_from_file_location("scholar", SCRIPT)
scholar = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scholar)
STAMP = "2026-12-02T09:30:00+00:00"


def row(article="example", count="1,188", href="/scholar?cites=123,456"):
    return (
        '<tr class="gsc_a_tr"><td class="gsc_a_t">'
        '<a class="gsc_a_at" href="/citations?citation_for_view=BEI2qi8AAAAJ:'
        + article + '">A &amp; B: a paper</a></td><td class="gsc_a_c">'
        '<a class="gsc_a_ac gs_ibl" href="' + href + '">' + count
        + '</a></td></tr>'
    )


def profile(rows=None, disabled=True):
    return '<html><table>' + (rows if rows is not None else row()) + (
        '</table><button id="gsc_bpf_more"' + (' disabled' if disabled else '')
        + '>Show more</button></html>'
    )


class ScholarTests(unittest.TestCase):
    def test_decodes_declared_latin1_and_entities(self):
        raw = ('<meta content="text/html;charset=ISO-8859-1">' + profile()).encode("latin1")
        raw += b'\xa0'
        papers = scholar.parse_profile(scholar.decode_html(raw), STAMP)
        paper = papers["BEI2qi8AAAAJ:example"]
        self.assertEqual(paper["title"], "A & B: a paper")
        self.assertEqual(paper["citations"], 1188)
        self.assertEqual(paper["cited_by_url"], "https://scholar.google.com/scholar?cites=123,456")

    def test_header_charset_takes_precedence(self):
        self.assertEqual(scholar.decode_html(b"caf\xe9", "iso-8859-1"), "caf\u00e9")

    def test_indexed_blank_count_is_zero(self):
        papers = scholar.parse_profile(profile(row(count="", href="")), STAMP)
        self.assertEqual(papers["BEI2qi8AAAAJ:example"]["citations"], 0)
        self.assertIsNone(papers["BEI2qi8AAAAJ:example"]["cited_by_url"])

    def test_retains_scholar_estimate_marker(self):
        estimated_row = row(count="24").replace(
            '</a></td></tr>',
            '</a><span class="gsc_a_m"><a class="gsc_a_am" href="javascript:void(0)">*</a></span></td></tr>'
        )
        paper = scholar.parse_profile(profile(estimated_row), STAMP)["BEI2qi8AAAAJ:example"]
        self.assertEqual(paper["citations"], 24)
        self.assertTrue(paper["estimated"])

    def test_rejects_partial_blocked_ambiguous_and_invalid_data(self):
        bad_pages = [
            "<html>CAPTCHA: unusual traffic</html>",
            profile(""),
            profile(disabled=False),
            profile(row() + row()),
            profile(row(count="1.2k")),
            profile(row(count="1,18")),
            profile(row(count="-2")),
            profile(row(count="", href="/scholar?cites=123")),
            profile(row(count="12", href="")),
            profile().replace("BEI2qi8AAAAJ:", "another-user:"),
            profile(row(href="https://example.com/scholar?cites=123")),
            profile().replace('class="gsc_a_ac gs_ibl"', 'class="missing"'),
            profile().replace('</tr>', ''),
        ]
        for html in bad_pages:
            with self.subTest(html=html):
                with self.assertRaises(ValueError):
                    scholar.parse_profile(html, STAMP)

    def test_refresh_keeps_missing_records_and_their_original_date(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "citations.json"
            old_stamp = "2026-12-01T09:30:00+00:00"
            scholar.update_cache(profile(row(article="older", count="7")), output, old_stamp)
            self.assertEqual(scholar.update_cache(profile(), output, STAMP), (1, 1))
            cache = json.loads(output.read_text())
            self.assertEqual(cache["updated_at"], STAMP)
            self.assertEqual(cache["papers"]["BEI2qi8AAAAJ:older"]["citations"], 7)
            self.assertEqual(cache["papers"]["BEI2qi8AAAAJ:older"]["updated_at"], old_stamp)
            self.assertEqual(cache["papers"]["BEI2qi8AAAAJ:example"]["citations"], 1188)

    def test_failed_refresh_does_not_modify_existing_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "citations.json"
            scholar.update_cache(profile(), output, STAMP)
            original = output.read_bytes()
            with self.assertRaises(ValueError):
                scholar.update_cache("<html>Access denied</html>", output)
            self.assertEqual(output.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
