import unittest

from scripts.extract_interfoam_china_2026 import DIRECTORY_URL, parse_directory_page, validate_records


class InterfoamDirectoryTests(unittest.TestCase):
    def test_extracts_names_ids_profile_urls_and_page_positions(self):
        fixture = '''<html><body>
        <div class="wrap_total_count content_total_count"><span class="mdc-theme--primary">2</span> total results</div>
        <div class="card"><h3 class="field-content como-card__title">Fixture Foam Ltd</h3><a class="link-area-placeholder" href="/en/showroom-2026/institutions/a1"></a></div>
        <div class="card"><h3 class="field-content como-card__title">Fixture Materials Inc</h3><a class="link-area-placeholder" href="/en/showroom-2026/institutions/b2"></a></div>
        <a href="?page=0">1</a><a href="?page=1">2</a>
        </body></html>'''
        source = DIRECTORY_URL + "?page=0"
        rows, total, pages = parse_directory_page(fixture, source)
        self.assertEqual(total, 2)
        self.assertEqual(pages, [0, 1])
        self.assertEqual([r["company_name"] for r in rows], ["Fixture Foam Ltd", "Fixture Materials Inc"])
        self.assertEqual([r["exhibitor_id"] for r in rows], ["a1", "b2"])
        self.assertEqual(rows[1]["source_position"], 2)
        validate_records(rows, 2, [0], {0: 2})

    def test_rejects_card_name_id_mismatch(self):
        fixture = '''<div class="wrap_total_count content_total_count"><span class="mdc-theme--primary">1</span></div>
        <h3 class="como-card__title">No profile link</h3>'''
        with self.assertRaises(ValueError):
            parse_directory_page(fixture, DIRECTORY_URL + "?page=0")

    def test_rejects_duplicate_ids(self):
        fixture = '''<div class="wrap_total_count content_total_count"><span class="mdc-theme--primary">2</span></div>
        <h3 class="como-card__title">Company One</h3><a class="link-area-placeholder" href="/en/showroom-2026/institutions/a1"></a>
        <h3 class="como-card__title">Company Two</h3><a class="link-area-placeholder" href="/en/showroom-2026/institutions/a1"></a>'''
        rows, total, pages = parse_directory_page(fixture, DIRECTORY_URL + "?page=0")
        with self.assertRaises(ValueError):
            validate_records(rows, total, [0], {0: 2})


if __name__ == "__main__":
    unittest.main()
