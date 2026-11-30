from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("extract_gitex_global_2026_exhibitors.py")
SPEC = importlib.util.spec_from_file_location("extract_gitex_global_2026_exhibitors", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


VALID_CARD = '''
<div class="item col-12 list-group-item"><div class="thumbnail"><div class="row">
<div class="item_heading"><h4 class="heading"> Ácme   株式会社 </h4>
<div class="web"><p style="margin-bottom:0;"> Stand No- H1-A01 </p>
<p style="min-height:27px;margin-bottom:0;"><span style="line-height:22px; font-size:12px;">Japan</span></p>
<p class="list-group-item-text"><span>Public <strong>profile</strong>.</span></p></div>
<div class="sector_block_outer"><ul class="sector_block"><li>AI</li><li>AI</li><li>Robotics</li></ul>
<a href="https://exhibitors.gitex.com/gitex-global-2026/Exhibitor/ExbDetails/NDI=/acme">Read More</a></div>
</div></div></div></div>
'''


class GitexParserTests(unittest.TestCase):
    def test_parse_normalizes_and_preserves_multilingual_fields(self) -> None:
        rows = MODULE.parse_batch(VALID_CARD)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["exhibitor_id"], "NDI=")
        self.assertEqual(row["company_name"], "Ácme 株式会社")
        self.assertEqual(row["stand"], "H1-A01")
        self.assertEqual(row["country"], "Japan")
        self.assertEqual(row["description"], "Public profile.")
        self.assertEqual(row["sectors"], "AI | Robotics")

    def test_empty_terminal_response_is_allowed(self) -> None:
        self.assertEqual(MODULE.parse_batch(" \n"), [])

    def test_decode_response_falls_back_from_bad_declared_utf8(self) -> None:
        self.assertEqual(MODULE.decode_response("Málaga".encode("cp1252"), "utf-8"), "Málaga")

    def test_nonempty_missing_required_identity_fails(self) -> None:
        with self.assertRaisesRegex(ValueError, "stable profile ID or company name"):
            MODULE.parse_batch('<div class="item list-group-item"><h4 class="heading">Example</h4></div>')

    def test_duplicate_and_terminal_invariants_fail_visibly(self) -> None:
        row = MODULE.parse_batch(VALID_CARD)[0]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            MODULE.validate([row, row])
        with self.assertRaisesRegex(ValueError, "terminal offset"):
            MODULE.validate([row], terminal_start=11)

    def test_short_final_batch_requires_an_empty_next_native_offset(self) -> None:
        row = MODULE.parse_batch(VALID_CARD)[0]
        batches = {0: [dict(row) for _ in range(10)], 10: [dict(row) for _ in range(7)], 20: []}
        for offset, batch in batches.items():
            for index, item in enumerate(batch):
                item["exhibitor_id"] = f"{offset}-{index}"
                item["profile_url"] = f"https://exhibitors.gitex.com/gitex-global-2026/Exhibitor/ExbDetails/{offset}-{index}"
        original = MODULE.request_batch
        original_sleep = MODULE.time.sleep
        try:
            setattr(MODULE, "request_batch", lambda start: batches[start])
            MODULE.time.sleep = lambda _: None
            rows = MODULE.extract()
        finally:
            setattr(MODULE, "request_batch", original)
            MODULE.time.sleep = original_sleep
        self.assertEqual(len(rows), 17)
        self.assertEqual(rows[-1]["source_position"], "17")

    def test_outputs_round_trip(self) -> None:
        row = MODULE.parse_batch(VALID_CARD)[0]
        row["source_position"] = "1"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            MODULE.write_outputs([row], root / "out.csv", root / "out.json")
            self.assertTrue((root / "out.csv").read_bytes().startswith(b"\xef\xbb\xbf"))
            payload = MODULE.json.loads((root / "out.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["reported_total"], 1)
            self.assertEqual(len(payload["records"]), 1)


if __name__ == "__main__":
    unittest.main()
