from __future__ import annotations

import unittest

from scripts.extract_taipeibex_2026_exhibitors import parse_categories, parse_listing_page, validate, merge_categories


OVERVIEW = '''<a href="/en/exhibitor/show-area-data/Bath &amp; Kitchen Facilities/list.html">Bath &amp; Kitchen Facilities (2)</a><a href="/en/exhibitor/show-area-data/Lighting/list.html">Lighting (1)</a>'''
PAGE = '''
<form><div class="total">Total<span>2</span>Records，The <span>1/1</span> Page</div></form>
<ul class="company_list">
<li id="11111111111111111111111111111111"><h3><a href="/en/exhibitor/AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/info.html?lt=data">A.A.A. Beauty Supply Co., Ltd.</a></h3></li>
<li id="22222222222222222222222222222222"><h3><a href="/en/exhibitor/BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB/info.html?lt=data">BEIXIN HOME &amp; BATH CO., LTD.</a></h3></li>
</ul>'''


class TaipeiBuildParserTests(unittest.TestCase):
    def test_category_links_and_totals(self) -> None:
        categories = parse_categories(OVERVIEW, "https://www.taipeibex.com.tw/en/exhibitor/show-area-data/index.html")
        self.assertEqual([(x["category"], x["reported_total"]) for x in categories], [("Bath & Kitchen Facilities", 2), ("Lighting", 1)])
        self.assertIn("Bath%20%26%20Kitchen%20Facilities", categories[0]["list_url"])

    def test_listing_page_preserves_names_and_stable_ids(self) -> None:
        rows, total, current, pages = parse_listing_page(PAGE, "https://www.taipeibex.com.tw/en/exhibitor/show-area-data/Bath/list.html?currentPage=1&pageSize=40", "Bath", 1, 40)
        self.assertEqual((len(rows), total, current, pages), (2, 2, 1, 1))
        self.assertEqual(rows[0]["exhibitor_id"], "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
        self.assertEqual(rows[1]["company_name"], "BEIXIN HOME & BATH CO., LTD.")
        self.assertEqual(rows[0]["listing_record_id"], "11111111111111111111111111111111")
        validate(rows)

    def test_category_duplicates_merge_without_losing_provenance(self) -> None:
        one = {"exhibitor_id": "A", "listing_record_id": "L1", "company_name": "Company", "profile_url": "https://example.com/a", "categories": "Bath", "source_page": "https://example.com/list1", "source_position": "Bath:1"}
        two = {**one, "listing_record_id": "L2", "categories": "Lighting", "source_page": "https://example.com/list2", "source_position": "Lighting:1"}
        merged = merge_categories([one, two])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["categories"], "Bath; Lighting")

    def test_missing_metadata_or_name_fails(self) -> None:
        with self.assertRaisesRegex(ValueError, "metadata missing"):
            parse_listing_page("<li></li>", "https://example.com/list", "Bath", 1, 40)
        broken = PAGE.replace("A.A.A. Beauty Supply Co., Ltd.", " ")
        with self.assertRaisesRegex(ValueError, "lacks a source ID"):
            parse_listing_page(broken, "https://www.taipeibex.com.tw/en/exhibitor/show-area-data/Bath/list.html?currentPage=1&pageSize=40", "Bath", 1, 40)

    def test_conflicting_names_for_same_profile_id_fail(self) -> None:
        one = {"exhibitor_id": "A", "listing_record_id": "L1", "company_name": "One", "profile_url": "https://example.com/a", "categories": "Bath", "source_page": "https://example.com/list1", "source_position": "Bath:1"}
        two = {**one, "company_name": "Two", "categories": "Lighting"}
        with self.assertRaisesRegex(ValueError, "conflicting names"):
            merge_categories([one, two])


if __name__ == "__main__":
    unittest.main()
