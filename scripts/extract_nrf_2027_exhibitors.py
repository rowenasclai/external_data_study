#!/usr/bin/env python3
"""Extract the public NRF 2027 exhibitor roster from official Next.js SSR HTML.

The public directory page embeds the whole roster in a React Flight payload; the
visible client applies its own 10-record pagination to that embedded array.  This
extractor uses the official HTML contract directly, never requires a login, and
keeps the source's stable numeric exhibitor ID.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DIRECTORY_URL = "https://nrfbigshow.nrf.com/exhibitors"
EVENT_URL = "https://nrfbigshow.nrf.com/"
USER_AGENT = "external-data-study-nrf-2027-exhibitor-extractor/1.0"
FIELDS = (
    "exhibitor_id", "company_name", "booth_numbers", "company_profile_url",
    "map_detail_url", "website", "city", "state", "countries",
    "product_categories", "source_url", "source_position",
)
_FLIGHT_PART = re.compile(r'self\.__next_f\.push\(\[1,("(?:\\.|[^"\\])*")\]\)')


class TextOnly(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def clean_text(value: object) -> str:
    parser = TextOnly()
    parser.feed(html.unescape(str(value or "")))
    parser.close()
    return " ".join("".join(parser.parts).split())


def _flight_payload(document: str) -> str:
    parts = [json.loads(match.group(1)) for match in _FLIGHT_PART.finditer(document)]
    if not parts:
        raise ValueError("NRF directory has no decodable React Flight payload")
    return "".join(parts)


def parse_directory(document: str) -> list[dict[str, str]]:
    """Pure parser for the official SSR document."""
    payload = _flight_payload(document)
    match = re.search(r'\{"exhibitors"\s*:', payload)
    if match is None:
        raise ValueError("NRF directory Flight payload has no exhibitors collection")
    start = match.start()
    try:
        payload_object, _ = json.JSONDecoder().raw_decode(payload[start:])
    except json.JSONDecodeError as error:
        raise ValueError("NRF directory exhibitors collection is malformed") from error
    exhibitors = payload_object.get("exhibitors") if isinstance(payload_object, dict) else None
    if not isinstance(exhibitors, list) or not exhibitors:
        raise ValueError("NRF directory exhibitors collection is missing or empty")

    rows: list[dict[str, str]] = []
    for position, exhibitor in enumerate(exhibitors, start=1):
        if not isinstance(exhibitor, dict):
            raise ValueError(f"NRF exhibitor at position {position} is not an object")
        identifier = str(exhibitor.get("id", "")).strip()
        name = clean_text(exhibitor.get("name", ""))
        if not identifier.isdigit():
            raise ValueError(f"NRF exhibitor at position {position} has invalid ID")
        if not name:
            raise ValueError(f"NRF exhibitor {identifier} has no company name")
        booths = exhibitor.get("booths") or []
        if booths == "[]":
            booths = []
        if not isinstance(booths, list):
            raise ValueError(f"NRF exhibitor {identifier} has malformed booths")
        booth_numbers = ", ".join(
            clean_text(booth.get("boothNumber", ""))
            for booth in booths if isinstance(booth, dict) and clean_text(booth.get("boothNumber", ""))
        )
        countries = exhibitor.get("countries") or []
        categories = exhibitor.get("productCategories") or []
        # The official payload represents some source-omitted category arrays as
        # the literal JSON string "[]"; normalize only that documented empty form.
        if categories == "[]":
            categories = []
        if countries == "[]":
            countries = []
        if not isinstance(countries, list) or not isinstance(categories, list):
            raise ValueError(f"NRF exhibitor {identifier} has malformed category or country data")
        country_names = "; ".join(clean_text(item.get("name", "")) for item in countries if isinstance(item, dict) and clean_text(item.get("name", "")))
        category_names = "; ".join(clean_text(item.get("name", "")) for item in categories if isinstance(item, dict) and clean_text(item.get("name", "")))
        rows.append({
            "exhibitor_id": identifier,
            "company_name": name,
            "booth_numbers": booth_numbers,
            "company_profile_url": f"https://nrfbigshow.nrf.com/company/{identifier}",
            "map_detail_url": f"https://bigshow27.mapyourshow.com/8_0/exhibitor/exhibitor-details.cfm?exhid={identifier}",
            "website": clean_text(exhibitor.get("website", "")),
            "city": clean_text(exhibitor.get("city", "")),
            "state": clean_text(exhibitor.get("state", "")),
            "countries": country_names,
            "product_categories": category_names,
            "source_url": DIRECTORY_URL,
            "source_position": str(position),
        })
    return rows


def validate(rows: list[dict[str, str]], expected_total: int | None = None) -> None:
    if not rows:
        raise ValueError("NRF extraction returned no exhibitors")
    if expected_total is not None and len(rows) != expected_total:
        raise ValueError(f"NRF coverage mismatch: extracted {len(rows)}, expected {expected_total}")
    identifiers = [row.get("exhibitor_id", "") for row in rows]
    seen: set[str] = set()
    duplicates: list[str] = []
    for identifier in identifiers:
        if identifier in seen and identifier not in duplicates:
            duplicates.append(identifier)
        seen.add(identifier)
    if duplicates:
        raise ValueError(f"NRF output has duplicate exhibitor IDs: {duplicates[:5]}")
    for position, row in enumerate(rows, start=1):
        if tuple(row) != FIELDS:
            raise ValueError("NRF output field order changed")
        if not row["exhibitor_id"].isdigit() or not row["company_name"].strip():
            raise ValueError(f"NRF row {position} is missing an ID or company name")
        if row["source_position"] != str(position):
            raise ValueError(f"NRF source ordering changed at position {position}")
        if not all(row[key].startswith("https://") for key in ("company_profile_url", "map_detail_url", "source_url")):
            raise ValueError(f"NRF row {position} has a non-HTTPS provenance URL")


def fetch() -> str:
    request = Request(DIRECTORY_URL, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"})
    try:
        with urlopen(request, timeout=30) as response:
            if response.status != 200:
                raise RuntimeError(f"NRF directory returned HTTP {response.status}")
            return response.read(8_000_000).decode("utf-8")
    except HTTPError as error:
        raise RuntimeError(f"NRF directory returned HTTP {error.code}") from error
    except (URLError, TimeoutError, OSError) as error:
        raise RuntimeError("NRF directory request failed") from error


def atomic_write(rows: list[dict[str, str]], csv_path: Path, json_path: Path, metadata: dict[str, object]) -> None:
    for path in (csv_path, json_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8-sig", newline="", dir=csv_path.parent, delete=False) as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)
        handle.flush(); __import__("os").fsync(handle.fileno())
        csv_temporary = Path(handle.name)
    with NamedTemporaryFile("w", encoding="utf-8", newline="", dir=json_path.parent, delete=False) as handle:
        json.dump({"metadata": metadata, "records": rows}, handle, ensure_ascii=False, indent=2)
        handle.write("\n"); handle.flush(); __import__("os").fsync(handle.fileno())
        json_temporary = Path(handle.name)
    csv_temporary.replace(csv_path)
    json_temporary.replace(json_path)


def readback_validate(csv_path: Path, json_path: Path, expected_total: int) -> None:
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    json_rows = parsed.get("records")
    if not isinstance(json_rows, list) or csv_rows != json_rows:
        raise ValueError("NRF CSV and JSON records differ")
    validate(json_rows, expected_total)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--json-output", required=True, type=Path)
    parser.add_argument("--validation-output", required=True, type=Path)
    args = parser.parse_args()
    document = fetch()
    rows = parse_directory(document)
    expected_total = len(rows)  # Count of the full official embedded collection, not a UI-labeled total.
    validate(rows, expected_total)
    metadata: dict[str, object] = {
        "event": "NRF 2027: Retail's Big Show",
        "event_url": EVENT_URL,
        "directory_url": DIRECTORY_URL,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_reported_total": None,
        "inferred_total_from_official_embedded_collection": expected_total,
        "records_extracted": len(rows),
        "unique_exhibitor_ids": len({row["exhibitor_id"] for row in rows}),
        "native_client_page_size": 10,
        "native_client_pages_implied": (len(rows) + 9) // 10,
        "coverage_status": "complete_against_official_embedded_collection; no separately labeled source total",
        "method": "One bounded HTTPS GET of the official NRF 2027 public directory. The HTML's React Flight payload supplied the full exhibitor array; the public client code paginates this array locally at 10 records per page. No login, cookies, hidden endpoint, browser state, or detail-page enrichment was used.",
    }
    atomic_write(rows, args.output, args.json_output, metadata)
    readback_validate(args.output, args.json_output, expected_total)
    args.validation_output.parent.mkdir(parents=True, exist_ok=True)
    args.validation_output.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"records": expected_total, "csv": str(args.output), "json": str(args.json_output), "validation": str(args.validation_output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
