#!/usr/bin/env python3
"""Offline parser tests for the public HKPCA 2026 directory extractor."""
import importlib.util
import unittest
from pathlib import Path

PATH = Path(__file__).with_name("extract_hkpca_2026_exhibitors.py")
SPEC = importlib.util.spec_from_file_location("hkpca", PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

CONTRACT = {"FairID": "public-id", "FairCode": "public-code", "Url": "https://example.test/event/"}
VALID = {
    "recordsTotal": 1,
    "data": [{"ExhibitorID": "42", "ExhibitorNameEn": "  Ácme   株式会社 ", "CountryEn": "Japan", "StandNoStr": "Hall A~A~01", "Field09": "  Pavilion ", "PhotoURL": "/logo.png"}],
}

class HkpcaParserTests(unittest.TestCase):
    def test_contract_and_multilingual_row(self):
        document = 'FairID: "public-id", FairCode: "public-code", Url: "https://example.test/event/"'
        self.assertEqual(MODULE.public_contract(document), CONTRACT)
        rows, total = MODULE.parse_payload(VALID, CONTRACT)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["company_name"], "Ácme 株式会社")
        self.assertEqual(rows[0]["hall"], "A")
        self.assertEqual(rows[0]["profile_url"], "https://example.test/event/exhibitor/42")
        MODULE.validate(rows, total)

    def test_visible_failures(self):
        with self.assertRaises(ValueError):
            MODULE.public_contract("FairID: 'not-valid'")
        with self.assertRaises(ValueError):
            MODULE.parse_payload({"recordsTotal": 1, "data": []}, CONTRACT)
        with self.assertRaises(ValueError):
            MODULE.parse_payload({"recordsTotal": 1, "data": [{"ExhibitorID": "", "ExhibitorNameEn": "A"}]}, CONTRACT)
        rows, _ = MODULE.parse_payload({"recordsTotal": 2, "data": [VALID["data"][0], VALID["data"][0]]}, CONTRACT)
        with self.assertRaises(ValueError):
            MODULE.validate(rows, 2)
        rows, _ = MODULE.parse_payload(VALID, CONTRACT)
        with self.assertRaises(ValueError):
            MODULE.validate(rows, 2)

if __name__ == "__main__":
    unittest.main()
