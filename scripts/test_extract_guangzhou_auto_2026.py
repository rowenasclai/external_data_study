import unittest

from scripts.extract_guangzhou_auto_2026 import DIRECTORY_URL, parse_roster, validate_records


class GuangzhouAutoParserTests(unittest.TestCase):
    def test_extracts_only_names_from_roster_table_and_preserves_positions(self):
        fixture = '''<!doctype html><html><head><title>展商名录_广州国际车展</title></head><body>
        <nav><a>Ignore navigation</a></nav><table><tr><td>企业甲有限公司</td></tr><tr><td> </td></tr><tr><td>Company Beta Ltd</td></tr></table>
        <footer><p>Ignore footer contact</p></footer></body></html>'''
        rows, metadata = parse_roster(fixture, DIRECTORY_URL)
        self.assertEqual([row["company_name"] for row in rows], ["企业甲有限公司", "Company Beta Ltd"])
        self.assertEqual([row["source_position"] for row in rows], [1, 3])
        self.assertEqual(metadata["blank_table_row_positions"], [2])
        self.assertTrue(all(row["exhibitor_id"] == "" and row["detail_url"] == "" for row in rows))
        validate_records(rows, metadata)

    def test_rejects_unexpected_title(self):
        with self.assertRaises(ValueError):
            parse_roster("<html><title>Other page</title><table><tr><td>Name</td></tr></table></html>", DIRECTORY_URL)

    def test_rejects_multiple_tables(self):
        with self.assertRaises(ValueError):
            parse_roster("<html><title>展商名录_广州国际车展</title><table></table><table></table></html>", DIRECTORY_URL)


if __name__ == "__main__":
    unittest.main()
