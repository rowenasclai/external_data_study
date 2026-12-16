import unittest

from scripts.extract_valve_world_2026 import parse_listing, parse_meta, validate_records


class ValveWorldParserTests(unittest.TestCase):
    def test_meta_returns_only_filled_pages_for_crawl(self):
        links = parse_meta({"links": [
            {"link": "a", "label": "A", "isFilled": True},
            {"link": "b", "label": "B", "isFilled": False},
            {"link": "other", "label": "0-9", "isFilled": True},
        ]})
        self.assertEqual([x["link"] for x in links if x["isFilled"]], ["a", "other"])

    def test_listing_preserves_source_id_and_url_provenance(self):
        source = "https://www.valveworldexpo.com/vis-api/vis/v1/en/directory/a"
        rows = parse_listing([{"id": "profile=valveworld2026.fixture", "name": "Fixture Valve Ltd", "country": "Japan", "city": "Tokyo", "location": "Hall 1 / A1", "exhSeoId": "fixture-key"}], link="a", source_page=source)
        self.assertEqual(rows[0]["exhibitor_id"], "profile=valveworld2026.fixture")
        self.assertEqual(rows[0]["company_name"], "Fixture Valve Ltd")
        self.assertEqual(rows[0]["source_page"], source)
        self.assertEqual(rows[0]["source_position"], 1)
        self.assertEqual(rows[0]["profile_url"], "https://www.valveworldexpo.com/vis/v1/en/exhprofiles/fixture-key")
        validate_records(rows, ["a"], {"a": 1})

    def test_rejects_missing_stable_identifier_or_name(self):
        source = "https://www.valveworldexpo.com/vis-api/vis/v1/en/directory/a"
        with self.assertRaises(ValueError):
            parse_listing([{"id": "profile=fixture", "name": "", "exhSeoId": "fixture-key"}], link="a", source_page=source)

    def test_rejects_duplicates_across_pages(self):
        source_a = "https://www.valveworldexpo.com/vis-api/vis/v1/en/directory/a"
        source_b = "https://www.valveworldexpo.com/vis-api/vis/v1/en/directory/b"
        rows = parse_listing([{"id": "profile=fixture", "name": "Fixture One", "exhSeoId": "fixture-one"}], link="a", source_page=source_a)
        rows += parse_listing([{"id": "profile=fixture", "name": "Fixture Two", "exhSeoId": "fixture-two"}], link="b", source_page=source_b)
        with self.assertRaises(ValueError):
            validate_records(rows, ["a", "b"], {"a": 1, "b": 1})


if __name__ == "__main__":
    unittest.main()
