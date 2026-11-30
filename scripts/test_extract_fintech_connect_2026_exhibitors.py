import unittest
from scripts.extract_fintech_connect_2026_exhibitors import parse_directory, validate


def card(ident, name, href, stand=""):
    return f'''<h2 class="x" href="exhibitors/{href}" aria-labelledby="m-exhibitors-list-{name}-{ident}">
<a class="m-exhibitors-list__list__items__item__header__title__link u-color" href="exhibitors/{href}" aria-label="Exhibitor - {name} - Name"> {name} </a></h2>
<span class="m-exhibitors-list__list__items__item__header__meta__stand"> Stand: {stand} </span>'''


class ParserTests(unittest.TestCase):
    def test_valid_relative_urls_and_unicode(self):
        rows = parse_directory(card(7, "  東京  FinTech ", "tokyo", "A1") + card(9, "Zeta", "zeta"))
        self.assertEqual([row["exhibitor_id"] for row in rows], ["7", "9"])
        self.assertEqual(rows[0]["company_name"], "東京 FinTech")
        self.assertEqual(rows[0]["detail_page_url"], "https://www.fintechconnect.com/exhibitors/tokyo")
        self.assertEqual(rows[0]["stand"], "A1")
        validate(rows, 2)

    def test_missing_id_and_empty_parse_fail_visible(self):
        with self.assertRaisesRegex(ValueError, "no exhibitor"):
            parse_directory("<html></html>")
        with self.assertRaisesRegex(ValueError, "numeric"):
            parse_directory(card("bad", "Alpha", "alpha"))

    def test_count_and_duplicate_validation(self):
        rows = parse_directory(card(1, "Alpha", "alpha") + card(2, "Beta", "beta"))
        with self.assertRaisesRegex(ValueError, "count mismatch"):
            validate(rows, 3)
        rows[1]["exhibitor_id"] = "1"
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate(rows, 2)

if __name__ == "__main__":
    unittest.main()
