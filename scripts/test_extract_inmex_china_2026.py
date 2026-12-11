from __future__ import annotations

import unittest

from scripts.extract_inmex_china_2026 import DIRECTORY_URL, parse_page, validate


FIXTURE = '''
<div class="image-list">
  <a href="https://example.test/a" class="piclists"><img src="/d/file/zy/czqy/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.png" alt="  Alpha   海事  "></a>
  <a href="#" class="piclists"><img src="https://www.inmexchina.cn/d/file/zy/czqy/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.jpg" alt="Beta &amp; Co."></a>
</div>
<div class="list-nu-fy"><a title="Total record"><b>2</b></a><b>1</b><a href="/zy/czqy/index_2.html">2</a></div>
'''


class InmexParserTests(unittest.TestCase):
    def test_parse_public_cards_total_and_relative_urls(self) -> None:
        rows, total, pages = parse_page(FIXTURE, DIRECTORY_URL)
        self.assertEqual(total, 2)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["company_name"], "Alpha 海事")
        self.assertEqual(rows[0]["website_url"], "https://example.test/a")
        self.assertEqual(rows[0]["exhibitor_id"], "a" * 32)
        self.assertEqual(rows[1]["website_url"], "")
        self.assertEqual(pages, ["https://www.inmexchina.cn/zy/czqy/index_2.html"])

    def test_missing_total_or_name_fails_visibly(self) -> None:
        with self.assertRaisesRegex(ValueError, "reported total"):
            parse_page(FIXTURE.replace('<b>2</b>', ''), DIRECTORY_URL)
        with self.assertRaisesRegex(ValueError, "missing a name"):
            parse_page(FIXTURE.replace('Alpha   海事', ''), DIRECTORY_URL)

    def test_duplicate_asset_id_fails(self) -> None:
        duplicated = FIXTURE.replace('b' * 32, 'a' * 32)
        with self.assertRaisesRegex(ValueError, "Duplicate source asset key"):
            parse_page(duplicated, DIRECTORY_URL)

    def test_validate_rejects_count_mismatch_and_duplicate_ids(self) -> None:
        rows, _, _ = parse_page(FIXTURE, DIRECTORY_URL)
        with self.assertRaisesRegex(ValueError, "official directory reports"):
            validate(rows, 3, [DIRECTORY_URL], {DIRECTORY_URL: 2})
        rows[1]["exhibitor_id"] = rows[0]["exhibitor_id"]
        with self.assertRaisesRegex(ValueError, "Duplicate official source asset identifiers"):
            validate(rows, 2, [DIRECTORY_URL], {DIRECTORY_URL: 2})


if __name__ == "__main__":
    unittest.main()
