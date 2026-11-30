import unittest

from extract_hong_kong_food_festival_2026_exhibitors import parse_page, validate


FIXTURE = '''<div class="threeListBox radius10 exhibitor">
<div class="name">  海港  Foods Ltd. </div>
<div class="threeListBox_booth">Booth No.： A01 </div>
<div class="intro">Description： Fresh &amp; local products </div>
<div class="intro">Website：<a href="https://example.test">x</a></div>
<div class="clear"></div></div><div class="clear"></div>
<select id="exhibitor_paging"><option>1</option></select> / Total 1 Pages'''


class ParserTest(unittest.TestCase):
    def test_parse_multilingual_whitespace_and_url(self):
        rows, pages = parse_page(FIXTURE, "https://source.test/?page=1", 1)
        self.assertEqual(pages, 1)
        self.assertEqual(rows[0]["company_name"], "海港 Foods Ltd.")
        self.assertEqual(rows[0]["booth"], "A01")
        self.assertEqual(rows[0]["description"], "Fresh & local products")
        self.assertEqual(rows[0]["website"], "https://example.test")

    def test_missing_total_is_visible_failure(self):
        with self.assertRaisesRegex(ValueError, "total-page"):
            parse_page(FIXTURE.replace("/ Total 1 Pages", ""), "https://source.test", 1)

    def test_duplicate_compound_ids_is_visible_failure(self):
        rows, _ = parse_page(FIXTURE, "https://source.test", 1)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate(rows + rows, 1, {1: 2})


if __name__ == "__main__":
    unittest.main()
