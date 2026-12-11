#!/usr/bin/env python3
"""Update approved control-sheet fields from an explicit manifest allowlist."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

SPREADSHEET_ID = "1WJHV8bBeiCJbY-zo5zFDUuYoUH_LNXPHuIqUlPqP0II"
HEADERS = {"Event Name", "Status", "Extracted File Name"}
ALLOWED_STATUSES = {
    "Agent Extraction",
    "Fail",
    "No Exhibitor List",
    "Scope Mismatch",
    "For Review",
    "Visible method not available",
    "Pending with Participation List",
    "In Progress",
}
REQUIRED_ITEM_FIELDS = {"event_name", "status", "extracted_file_name"}
EXPECTED_STATUS_FIELD = "expected_current_status"


def load_requested(manifest_paths: list[Path]) -> dict[str, tuple[str, str, str | None]]:
    """Load and validate manifest updates before touching the Sheets API."""
    requested: dict[str, tuple[str, str, str | None]] = {}
    for manifest_path in manifest_paths:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError(f"invalid control manifest: {manifest_path}")
        updates = manifest.get("updates")
        if manifest.get("schema_version") != 1 or not isinstance(updates, list) or not updates:
            raise ValueError(f"invalid control manifest: {manifest_path}")

        for item in updates:
            if not isinstance(item, dict):
                raise ValueError("manifest update must be an object")
            keys = set(item)
            if not REQUIRED_ITEM_FIELDS.issubset(keys) or keys - REQUIRED_ITEM_FIELDS not in (set(), {EXPECTED_STATUS_FIELD}):
                raise ValueError("manifest item has unexpected or missing fields")
            if not all(isinstance(item[key], str) for key in REQUIRED_ITEM_FIELDS):
                raise ValueError("manifest event, status, and filename must be strings")

            name = item["event_name"].strip()
            status = item["status"].strip()
            filename = item["extracted_file_name"].strip()
            expected_status = item.get(EXPECTED_STATUS_FIELD)
            if expected_status is not None:
                if not isinstance(expected_status, str) or not expected_status.strip():
                    raise ValueError("expected_current_status must be a non-empty string")
                expected_status = expected_status.strip()

            if not name or status not in ALLOWED_STATUSES:
                raise ValueError("manifest contains an empty event or unapproved status")
            if "/" in filename or "\\" in filename or filename in {".", ".."}:
                raise ValueError("manifest filename must be a basename")

            requires_filename = status == "Agent Extraction"
            if requires_filename and (not filename or not filename.lower().endswith(".csv")):
                raise ValueError("Agent Extraction requires a CSV filename")
            if not requires_filename and filename:
                raise ValueError(f"{status} requires a blank extracted filename")

            if name in requested:
                raise ValueError(f"duplicate event in control manifests: {name}")
            requested[name] = (status, filename, expected_status)
    return requested


def prepare_sheet_updates(
    service: Any, spreadsheet_id: str, requested: dict[str, tuple[str, str, str | None]]
) -> tuple[set[str], list[dict[str, Any]]]:
    """Validate current statuses and construct only the requested cell writes."""
    spreadsheet = service.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
    found: set[str] = set()
    batch: list[dict[str, Any]] = []

    for sheet in spreadsheet["sheets"]:
        properties = sheet["properties"]
        # Interactive-map / chart sheets are non-grid objects and cannot be
        # addressed through the Sheets Values API.
        if properties.get("sheetType", "GRID") != "GRID":
            continue
        title = properties["title"]
        values = (
            service.spreadsheets()
            .values()
            .get(spreadsheetId=spreadsheet_id, range=f"'{title}'!A:Z")
            .execute()
            .get("values", [])
        )
        for header_index, header in enumerate(values):
            if not HEADERS.issubset(set(header)):
                continue
            event_col = header.index("Event Name")
            status_col = header.index("Status")
            file_col = header.index("Extracted File Name")

            for row_number, record in enumerate(values[header_index + 1 :], start=header_index + 2):
                event_name = record[event_col].strip() if len(record) > event_col else ""
                if event_name not in requested:
                    continue

                target_status, target_filename, expected_status = requested[event_name]
                current_status = record[status_col].strip() if len(record) > status_col else ""
                current_filename = record[file_col].strip() if len(record) > file_col else ""
                if current_status == target_status and current_filename == target_filename:
                    found.add(event_name)
                    continue

                # Explicit expected_current_status supports deliberate corrections
                # while preventing a stale manifest from overwriting newer edits.
                if expected_status is not None:
                    if current_status != expected_status:
                        raise ValueError(
                            f"refusing stale update for {event_name!r}: expected current status "
                            f"{expected_status!r}, found {current_status!r}"
                        )
                elif current_status not in {"New", target_status}:
                    raise ValueError(
                        f"refusing to overwrite {event_name!r} with current status {current_status!r}; "
                        "manifest must declare expected_current_status for a correction"
                    )

                for column, value in ((status_col, target_status), (file_col, target_filename)):
                    letter = chr(ord("A") + column)
                    batch.append({"range": f"'{title}'!{letter}{row_number}", "values": [[value]]})
                found.add(event_name)
            break

    missing = set(requested) - found
    if missing:
        raise ValueError(f"events not found in control sheet: {sorted(missing)}")
    return found, batch


def update_control_sheet(service: Any, spreadsheet_id: str, requested: dict[str, tuple[str, str, str | None]]) -> dict[str, Any]:
    found, batch = prepare_sheet_updates(service, spreadsheet_id, requested)
    if batch:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"valueInputOption": "RAW", "data": batch},
        ).execute()
    return {
        "updated_events": sorted(found),
        "cells_updated": len(batch),
        "sheet_write_performed": bool(batch),
    }


def main() -> int:
    manifest_paths = [
        Path(path.strip())
        for path in os.environ.get(
            "CONTROL_MANIFESTS",
            "Result/Exhibition Organizers/completion_manifest.json",
        ).split(",")
        if path.strip()
    ]
    requested = load_requested(manifest_paths)

    credentials_data = json.loads(os.environ["GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON"])
    # Accept one extra JSON-string layer for harmlessly quoted/escaped secrets.
    if isinstance(credentials_data, str):
        credentials_data = json.loads(credentials_data)
    if not isinstance(credentials_data, dict):
        raise ValueError("GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON must decode to a JSON object")

    # Keep Google client imports lazy so manifest validation and unit tests do
    # not require credentials or network access.
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build

    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    credentials = Credentials.from_service_account_info(credentials_data, scopes=scopes)
    service = build("sheets", "v4", credentials=credentials, cache_discovery=False)
    print(json.dumps(update_control_sheet(service, SPREADSHEET_ID, requested)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
