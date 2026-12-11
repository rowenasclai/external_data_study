from __future__ import annotations

import unittest

from scripts.extract_big5_global_2026 import hidden_inputs, parse_listing, validate


FIXTURE = '''
<div class="card">
<a href="https://exhibitors.big5global.com/big-5-global-2026/Exhibitor/ExbDetails/AAA=" data-exb-id="100" data-rank="0">Alpha &amp; Sons</a>
</div>
<div class="card">
<a href="https://exhibitors.big5global.com/big-5-global-2026/Exhibitor/ExbDetails/BBB=" data-exb-id="101" data-rank="1">Beta Trading Co.</a>
</div>
<a class="page-link ajax-pagination-link" href="#" data-page="24">2</a>
<a class="page-link ajax-pagination-link" href="#" data-page="48">Last</a>
'''


class Big5ParserTests(unittest.TestCase):
    def test_public_page_form_metadata(self) -> None:
        form = hidden_inputs('''<input type="hidden" name="baseurl" id="baseurl" value="https://exhibitors.big5global.com/">
        <input type="hidden" name="event_slug" id="event_slug" value="big-5-global-2026">
        <input type="hidden" name="selected_pass_event" id="selected_pass_event" value="293">''')
        self.assertEqual(form["baseurl"], "https://exhibitors.big5global.com/")
        self.assertEqual(form["event_slug"], "big-5-global-2026")
        self.assertEqual(form["selected_pass_event"], "293")

    def test_names_ids_and_pagination_are_preserved(self) -> None:
        rows, offsets = parse_listing(FIXTURE, "https://example.com/Exhibitor/0", 0)
        self.assertEqual(len(rows), 2)
        self.assertEqual(offsets, [24, 48])
        self.assertEqual(rows[0]["company_name"], "Alpha & Sons")
        self.assertEqual(rows[1]["exhibitor_id"], "101")
        self.assertEqual(rows[1]["source_position"], "2")
        validate(rows, 2)

    def test_missing_name_or_non_numeric_id_fails(self) -> None:
        missing_name = FIXTURE.replace("Alpha &amp; Sons", " ")
        with self.assertRaisesRegex(ValueError, "no non-empty company name"):
            parse_listing(missing_name, "https://example.com/Exhibitor/0", 0)
        non_numeric = FIXTURE.replace('data-exb-id="100"', 'data-exb-id="abc"')
        with self.assertRaisesRegex(ValueError, "non-numeric source ID"):
            parse_listing(non_numeric, "https://example.com/Exhibitor/0", 0)

    def test_duplicate_ids_fail_validation(self) -> None:
        duplicated = FIXTURE.replace('data-exb-id="101"', 'data-exb-id="100"')
        with self.assertRaisesRegex(ValueError, "conflicting names"):
            parse_listing(duplicated, "https://example.com/Exhibitor/0", 0)

    def test_blank_duplicate_anchor_merges_with_named_anchor(self) -> None:
        fixture = '''<a href="https://example.com/ExbDetails/AAA=" data-exb-id="100"></a>
        <a href="https://example.com/ExbDetails/AAA=" data-exb-id="100">Alpha Co.</a>'''
        rows, _ = parse_listing(fixture, "https://example.com/Exhibitor/0", 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["company_name"], "Alpha Co.")

    def test_output_requires_https_provenance(self) -> None:
        rows, _ = parse_listing(FIXTURE, "http://example.com/Exhibitor/0", 0)
        with self.assertRaisesRegex(ValueError, "non-HTTPS provenance"):
            validate(rows)


if __name__ == "__main__":
    unittest.main()
