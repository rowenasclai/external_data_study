import json
import tempfile
import unittest
from pathlib import Path

from scripts.update_control_sheet import (
    ALLOWED_STATUSES,
    load_requested,
    update_control_sheet,
)


class FakeRequest:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class FakeValues:
    def __init__(self, values):
        self.sheet_values = values
        self.batch_update = None

    def get(self, spreadsheetId, range):
        return FakeRequest({"values": self.sheet_values})

    def batchUpdate(self, spreadsheetId, body):
        self.batch_update = {"spreadsheetId": spreadsheetId, "body": body}
        return FakeRequest({"updated": True})


class FakeSpreadsheetApi:
    def __init__(self, values):
        self.values_api = FakeValues(values)

    def get(self, spreadsheetId):
        return FakeRequest(
            {"sheets": [{"properties": {"title": "Control", "sheetType": "GRID"}}]}
        )

    def values(self):
        return self.values_api


class FakeService:
    def __init__(self, values):
        self.api = FakeSpreadsheetApi(values)

    def spreadsheets(self):
        return self.api


def write_manifest(document):
    temp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", delete=False)
    json.dump(document, temp)
    temp.close()
    return Path(temp.name)


class ControlSheetManifestTests(unittest.TestCase):
    def load_doc(self, updates):
        path = write_manifest({"schema_version": 1, "updates": updates})
        try:
            return load_requested([path])
        finally:
            path.unlink()

    def test_exact_allowed_statuses_and_filename_rules(self):
        self.assertEqual(
            ALLOWED_STATUSES,
            {
                "Agent Extraction",
                "Fail",
                "No Exhibitor List",
                "Scope Mismatch",
                "For Review",
                "Visible method not available",
                "Pending with Participation List",
                "In Progress",
            },
        )
        updates = [
            {"event_name": "success", "status": "Agent Extraction", "extracted_file_name": "success.csv"},
            {"event_name": "no list", "status": "No Exhibitor List", "extracted_file_name": ""},
            {"event_name": "scope", "status": "Scope Mismatch", "extracted_file_name": ""},
            {"event_name": "review", "status": "For Review", "extracted_file_name": ""},
            {"event_name": "visible", "status": "Visible method not available", "extracted_file_name": ""},
            {"event_name": "pending", "status": "Pending with Participation List", "extracted_file_name": ""},
            {"event_name": "progress", "status": "In Progress", "extracted_file_name": ""},
            {"event_name": "failure", "status": "Fail", "extracted_file_name": ""},
        ]
        requested = self.load_doc(updates)
        self.assertEqual(len(requested), len(updates))
        self.assertEqual(requested["review"], ("For Review", "", None))
        self.assertEqual(requested["success"], ("Agent Extraction", "success.csv", None))

    def test_expected_current_status_is_retained(self):
        item = {
            "event_name": "CHFE",
            "status": "For Review",
            "extracted_file_name": "",
            "expected_current_status": "Fail",
        }
        self.assertEqual(self.load_doc([item])["CHFE"], ("For Review", "", "Fail"))

    def test_rejects_unknown_status_and_new_as_an_output(self):
        for status in ("", "New", "Done", "Unapproved"):
            with self.subTest(status=status):
                with self.assertRaises(ValueError):
                    self.load_doc([{"event_name": "event", "status": status, "extracted_file_name": ""}])

    def test_rejects_bad_filenames_and_missing_success_filename(self):
        bad = [
            {"event_name": "event", "status": "Agent Extraction", "extracted_file_name": ""},
            {"event_name": "event", "status": "Agent Extraction", "extracted_file_name": "event.json"},
            {"event_name": "event", "status": "Agent Extraction", "extracted_file_name": "../event.csv"},
            {"event_name": "event", "status": "For Review", "extracted_file_name": "event.csv"},
        ]
        for item in bad:
            with self.subTest(item=item):
                with self.assertRaises(ValueError):
                    self.load_doc([item])

    def test_rejects_duplicate_events_and_unexpected_fields(self):
        item = {"event_name": "event", "status": "For Review", "extracted_file_name": ""}
        with self.assertRaisesRegex(ValueError, "duplicate event"):
            self.load_doc([item, item])
        with self.assertRaisesRegex(ValueError, "unexpected or missing fields"):
            self.load_doc([dict(item, unrelated="value")])

    def test_sends_only_explicit_status_and_filename_cells(self):
        sheet = [
            ["Event Name", "Status", "Extracted File Name", "Notes"],
            ["Big 5", "New", "", "preserve me"],
            ["CHFE", "Fail", "", "preserve me too"],
        ]
        service = FakeService(sheet)
        requested: dict[str, tuple[str, str, str | None]] = {
            "Big 5": ("Agent Extraction", "big5.csv", "New"),
            "CHFE": ("For Review", "", "Fail"),
        }
        result = update_control_sheet(service, "spreadsheet", requested)
        self.assertEqual(result["updated_events"], ["Big 5", "CHFE"])
        self.assertEqual(result["cells_updated"], 4)
        self.assertTrue(result["sheet_write_performed"])
        self.assertEqual(
            service.api.values_api.batch_update,
            {
                "spreadsheetId": "spreadsheet",
                "body": {
                    "valueInputOption": "RAW",
                    "data": [
                        {"range": "'Control'!B2", "values": [["Agent Extraction"]]},
                        {"range": "'Control'!C2", "values": [["big5.csv"]]},
                        {"range": "'Control'!B3", "values": [["For Review"]]},
                        {"range": "'Control'!C3", "values": [[""]]},
                    ],
                },
            },
        )

    def test_rejects_stale_status_and_does_not_write(self):
        service = FakeService(
            [["Event Name", "Status", "Extracted File Name"], ["CHFE", "No Exhibitor List", ""]]
        )
        requested: dict[str, tuple[str, str, str | None]] = {
            "CHFE": ("For Review", "", "Fail")
        }
        with self.assertRaisesRegex(ValueError, "expected current status"):
            update_control_sheet(service, "spreadsheet", requested)
        self.assertIsNone(service.api.values_api.batch_update)

    def test_idempotent_manifest_performs_no_sheet_write(self):
        service = FakeService(
            [["Event Name", "Status", "Extracted File Name"], ["CHFE", "For Review", ""]]
        )
        result = update_control_sheet(service, "spreadsheet", {"CHFE": ("For Review", "", "Fail")})
        self.assertEqual(result["cells_updated"], 0)
        self.assertFalse(result["sheet_write_performed"])
        self.assertIsNone(service.api.values_api.batch_update)


if __name__ == "__main__":
    unittest.main()
