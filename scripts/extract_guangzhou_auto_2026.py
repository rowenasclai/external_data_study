#!/usr/bin/env python3
"""Extract the public exhibitor roster table from Guangzhou International Auto 2026."""
from __future__ import annotations

import argparse
import csv
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DIRECTORY_URL = "https://www.autoguangzhou.org.cn/auto/zhanshangminglu/"
FIELDS = ("exhibitor_id", "company_name", "detail_url", "source_page", "source_position")
MAX_BYTES = 2_000_000


class RosterParser(HTMLParser):
    """Collect the page title and the sole roster table without mixing in nav/footer text."""
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.in_title = False
        self.tables = 0
        self.in_table = False
        self.in_row = False
        self.in_cell = False
        self.current_cell: list[str] = []
        self.current_row: list[str] = []
        self.rows: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self.in_title = True
        elif tag == "table":
            self.tables += 1
            if self.tables > 1:
                self.in_table = False
            else:
                self.in_table = True
        elif tag == "tr" and self.in_table:
            self.in_row = True
            self.current_row = []
        elif tag == "td" and self.in_table and self.in_row:
            self.in_cell = True
            self.current_cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        elif tag == "td" and self.in_cell:
            self.current_row.append(" ".join("".join(self.current_cell).split()))
            self.in_cell = False
        elif tag == "tr" and self.in_row:
            self.rows.append(self.current_row)
            self.current_row = []
            self.in_row = False
        elif tag == "table":
            self.in_table = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
        if self.in_cell:
            self.current_cell.append(data)


def fetch_page(timeout: int = 25, retries: int = 2) -> tuple[str, str]:
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; exhibition-directory-audit/1.0)",
        "Accept": "text/html,application/xhtml+xml",
    }
    for attempt in range(retries + 1):
        try:
            with urlopen(Request(DIRECTORY_URL, headers=headers), timeout=timeout) as response:
                if response.status != 200:
                    raise RuntimeError(f"Unexpected HTTP status {response.status}")
                raw = response.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise ValueError(f"Page exceeds bounded response size ({MAX_BYTES} bytes)")
                charset = response.headers.get_content_charset() or "utf-8"
                return raw.decode(charset, "replace"), response.geturl()
        except HTTPError as exc:
            if exc.code not in {408, 429, 500, 502, 503, 504} or attempt >= retries:
                raise
            time.sleep(min(2 ** attempt, 4))
        except (URLError, TimeoutError, OSError):
            if attempt >= retries:
                raise
            time.sleep(min(2 ** attempt, 4))
    raise RuntimeError("Exhausted retries fetching the official roster page")


def parse_roster(document: str, source_page: str) -> tuple[list[dict[str, object]], dict[str, object]]:
    parser = RosterParser()
    parser.feed(document)
    title = " ".join("".join(parser.title_parts).split())
    if parser.tables != 1:
        raise ValueError(f"Expected exactly one roster table; found {parser.tables}")
    if "展商名录" not in title or "广州国际车展" not in title:
        raise ValueError(f"Unexpected source page title: {title!r}")
    rows: list[dict[str, object]] = []
    blank_positions: list[int] = []
    for position, cells in enumerate(parser.rows, start=1):
        if not cells:
            blank_positions.append(position)
            continue
        if len(cells) != 1:
            raise ValueError(f"Expected one company-name cell at table position {position}; found {len(cells)}")
        name = cells[0].strip()
        if not name:
            blank_positions.append(position)
            continue
        rows.append({
            "exhibitor_id": "",
            "company_name": name,
            "detail_url": "",
            "source_page": source_page,
            "source_position": position,
        })
    if not rows:
        raise ValueError("Roster table contained no nonblank company names")
    if len({row["source_position"] for row in rows}) != len(rows):
        raise ValueError("Duplicate table positions found")
    metadata: dict[str, object] = {
        "event_name": "Guangzhou International Auto 2026",
        "source_listing_url": DIRECTORY_URL,
        "source_page_title": title,
        "access_method": "public official server-rendered HTML over HTTPS",
        "request_timeout_seconds": 25,
        "retry_policy": "up to two retries for transient network errors and HTTP 408/429/5xx",
        "table_count": parser.tables,
        "table_row_count": len(parser.rows),
        "nonblank_names_extracted": len(rows),
        "blank_table_row_positions": blank_positions,
        "source_stable_ids_available": False,
        "source_detail_links_available": False,
        "pagination_not_inferred": True,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    return rows, metadata


def validate_records(records: list[dict[str, object]], metadata: dict[str, object]) -> None:
    if not records:
        raise ValueError("No exhibitor names extracted")
    if any(not str(row["company_name"]).strip() for row in records):
        raise ValueError("Blank company name found")
    if any(row["exhibitor_id"] != "" or row["detail_url"] != "" for row in records):
        raise ValueError("The source does not provide IDs or detail links; do not invent them")
    if any(row["source_page"] != DIRECTORY_URL for row in records):
        raise ValueError("Record provenance does not match the official roster page")
    positions = [int(row["source_position"]) for row in records]
    if len(positions) != len(set(positions)):
        raise ValueError("Duplicate source positions found")
    if len(records) != metadata["nonblank_names_extracted"]:
        raise ValueError("Record count differs from parser metadata")


def write_outputs(records: list[dict[str, object]], metadata: dict[str, object], csv_path: Path, json_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    csv_tmp: Path | None = None
    json_tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8-sig", newline="", dir=csv_path.parent, delete=False) as handle:
            csv_tmp = Path(handle.name)
            writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="raise", lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=json_path.parent, delete=False) as handle:
            json_tmp = Path(handle.name)
            json.dump({"metadata": metadata, "records": records}, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(csv_tmp, csv_path)
        csv_tmp = None
        os.replace(json_tmp, json_path)
        json_tmp = None
    finally:
        for path in (csv_tmp, json_tmp):
            if path is not None:
                path.unlink(missing_ok=True)


def verify_outputs(records: list[dict[str, object]], csv_path: Path, json_path: Path) -> None:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    json_rows = json.loads(json_path.read_text(encoding="utf-8")).get("records")
    if len(csv_rows) != len(records) or len(json_rows or []) != len(records):
        raise ValueError("CSV/JSON read-back count differs from the extraction")
    expected_csv = [{key: str(row[key]) for key in FIELDS} for row in records]
    if csv_rows != expected_csv:
        raise ValueError("CSV read-back differs from extracted records")
    if json_rows != records:
        raise ValueError("JSON read-back differs from extracted records")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("Result/Other Events/Guangzhou International Auto 2026/guangzhou_international_auto_2026_exhibitors.csv"))
    parser.add_argument("--json-output", type=Path, default=Path("Result/Other Events/Guangzhou International Auto 2026/guangzhou_international_auto_2026_exhibitors.json"))
    args = parser.parse_args()
    document, final_url = fetch_page()
    records, metadata = parse_roster(document, final_url)
    validate_records(records, metadata)
    write_outputs(records, metadata, args.output, args.json_output)
    verify_outputs(records, args.output, args.json_output)
    print(json.dumps({"status": "ok", "records": len(records), "source_table_rows": metadata["table_row_count"], "blank_table_rows": metadata["blank_table_row_positions"], "source_stable_ids": False, "csv": str(args.output), "json": str(args.json_output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
