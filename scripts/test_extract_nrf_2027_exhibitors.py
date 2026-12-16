from __future__ import annotations

import json
import unittest

from scripts.extract_nrf_2027_exhibitors import FIELDS, parse_directory, validate


def document(exhibitors: list[dict]) -> str:
    flight = '5d:["$","$L66","fixture",' + json.dumps({"exhibitors": exhibitors}, ensure_ascii=False) + ']'
    return '<script>self.__next_f.push([1,' + json.dumps(flight, ensure_ascii=False) + '])</script>'


VALID = [
    {
        "id": 1001,
        "name": "  Alpha &amp; Sons  ",
        "booths": [{"boothNumber": "101"}],
        "website": "https://alpha.example/",
        "city": "Montréal",
        "state": "QC",
        "countries": [{"name": "Canada"}],
        "productCategories": [{"name": "Retail &amp; AI"}],
    },
    {
        "id": 1002,
        "name": "北京示例公司",
        "booths": [],
        "website": "",
        "city": "",
        "state": "",
        "countries": [],
        "productCategories": "[]",
    },
]


class NrfParserTests(unittest.TestCase):
    def test_parses_embedded_collection_and_preserves_unicode(self) -> None:
        rows = parse_directory(document(VALID))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["company_name"], "Alpha & Sons")
        self.assertEqual(rows[0]["booth_numbers"], "101")
        self.assertEqual(rows[0]["product_categories"], "Retail & AI")
        self.assertEqual(rows[1]["company_name"], "北京示例公司")
        self.assertEqual(rows[1]["source_position"], "2")
        self.assertEqual(tuple(rows[0]), FIELDS)
        validate(rows, 2)

    def test_missing_collection_and_malformed_payload_fail_visibly(self) -> None:
        with self.assertRaisesRegex(ValueError, "no decodable React Flight"):
            parse_directory("<html></html>")
        bad = '<script>self.__next_f.push([1,"not a collection"])</script>'
        with self.assertRaisesRegex(ValueError, "no exhibitors collection"):
            parse_directory(bad)

    def test_missing_name_and_invalid_id_fail(self) -> None:
        no_name = [dict(VALID[0], name=" ")]
        with self.assertRaisesRegex(ValueError, "no company name"):
            parse_directory(document(no_name))
        bad_id = [dict(VALID[0], id="abc")]
        with self.assertRaisesRegex(ValueError, "invalid ID"):
            parse_directory(document(bad_id))

    def test_duplicate_ids_fail_validation(self) -> None:
        rows = parse_directory(document([VALID[0], dict(VALID[1], id=1001)]))
        with self.assertRaisesRegex(ValueError, "duplicate exhibitor IDs"):
            validate(rows, 2)

    def test_count_mismatch_and_url_failure_are_rejected(self) -> None:
        rows = parse_directory(document(VALID))
        with self.assertRaisesRegex(ValueError, "coverage mismatch"):
            validate(rows, 3)
        rows[0]["source_url"] = "http://example.test/"
        with self.assertRaisesRegex(ValueError, "non-HTTPS"):
            validate(rows, 2)


if __name__ == "__main__":
    unittest.main()
