#!/usr/bin/env python3
"""Extract the public Interfoam China 2026 exhibitor directory from the official showroom."""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import tempfile
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from urllib.request import Request, urlopen

BASE_URL = "https://connect.interfoam.cn"
DIRECTORY_PATH = "/en/showroom-2026/institutions"
DIRECTORY_URL = BASE_URL + DIRECTORY_PATH
CONTROL_SHEET_DIRECTORY_URL = "https://www.interfoam.cn/en/index/for-visitors/whyvisit/exhibitorlist-2"
FIELDS = ("exhibitor_id", "company_name", "detail_url", "source_page", "source_position")
FILTERS = {
    "filter_quick_search": "",
    "filter_quick_searchExcluded": "",
    "filter_quick_searchSearchBy": "match_query",
    "filter_alphabetically": "",
    "filter_alphabeticallyExcluded": "",
    "filter_alphabeticallySearchBy": "term_query",
    "filter_product_category": "",
    "filter_product_categoryExcluded": "",
    "filter_product_categorySearchBy": "term_query",
    "filter_application_fields": "",
    "filter_application_fieldsExcluded": "",
    "filter_application_fieldsSearchBy": "term_query",
    "filter_geography": "",
    "filter_geographyExcluded": "",
    "filter_geographySearchBy": "term_query",
    "filter_space_room_code": "",
    "filter_space_room_codeExcluded": "",
    "filter_space_room_codeSearchBy": "term_query",
    "filter_booth_number": "",
    "filter_booth_numberExcluded": "",
    "filter_booth_numberSearchBy": "term_query",
    "sortby": "",
}
RETRYABLE_HTTP = {408, 429, 500, 502, 503, 504}


class DirectoryPageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_h3 = False
        self.name_parts: list[str] = []
        self.names: list[str] = []
        self.ids: list[str] = []
        self.in_count_wrapper = 0
        self.in_count_value = False
        self.count_parts: list[str] = []
        self.page_values: set[int] = set()
        self.in_anchor = False
        self.anchor_parts: list[str] = []
        self.anchor_href = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = dict(attrs)
        classes = set((data.get("class") or "").split())
        if tag == "h3" and "como-card__title" in classes:
            self.in_h3 = True
            self.name_parts = []
        if tag == "div":
            if self.in_count_wrapper:
                self.in_count_wrapper += 1
            elif "content_total_count" in classes:
                self.in_count_wrapper = 1
        if tag == "span" and self.in_count_wrapper and "mdc-theme--primary" in classes:
            self.in_count_value = True
        if tag == "a":
            self.in_anchor = True
            self.anchor_parts = []
            self.anchor_href = data.get("href") or ""
            if "link-area-placeholder" in classes:
                path = urlparse(self.anchor_href).path
                prefix = DIRECTORY_PATH.rstrip("/") + "/"
                if path.startswith(prefix):
                    slug = path[len(prefix):].strip("/")
                    if slug and "/" not in slug:
                        self.ids.append(slug)
        if tag == "a" and self.anchor_href:
            query = parse_qs(urlparse(self.anchor_href).query)
            if query.get("page") and query["page"][0].isdigit():
                self.page_values.add(int(query["page"][0]))

    def handle_endtag(self, tag: str) -> None:
        if tag == "h3" and self.in_h3:
            self.names.append(" ".join("".join(self.name_parts).split()))
            self.in_h3 = False
        elif tag == "span" and self.in_count_value:
            self.in_count_value = False
        elif tag == "div" and self.in_count_wrapper:
            self.in_count_wrapper -= 1
        elif tag == "a":
            self.in_anchor = False

    def handle_data(self, data: str) -> None:
        if self.in_h3:
            self.name_parts.append(data)
        if self.in_count_value:
            self.count_parts.append(data)
        if self.in_anchor:
            self.anchor_parts.append(data)


def build_page_url(page: int) -> str:
    if page < 0:
        raise ValueError("Page number must be non-negative")
    query = dict(FILTERS)
    query["page"] = str(page)
    return f"{DIRECTORY_URL}?{urlencode(query)}"


def fetch_page(page_url: str, *, referer: str = DIRECTORY_URL, timeout: int = 25, retries: int = 2) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; exhibition-directory-audit/1.0)",
        "Accept": "text/html,application/xhtml+xml",
        "Referer": referer,
    }
    for attempt in range(retries + 1):
        try:
            with urlopen(Request(page_url, headers=headers), timeout=timeout) as response:
                if response.status != 200:
                    raise RuntimeError(f"Unexpected HTTP status {response.status} for {page_url}")
                if urlparse(response.geturl()).hostname != "connect.interfoam.cn":
                    raise ValueError(f"Unexpected redirect outside the official directory host: {response.geturl()}")
                raw = response.read(4_000_001)
                if len(raw) > 4_000_000:
                    raise ValueError("Directory page exceeds 4MB response bound")
                return raw.decode(response.headers.get_content_charset() or "utf-8", "replace")
        except HTTPError as exc:
            if exc.code not in RETRYABLE_HTTP or attempt >= retries:
                raise
            time.sleep(min(2 ** attempt, 4))
        except (URLError, TimeoutError, OSError):
            if attempt >= retries:
                raise
            time.sleep(min(2 ** attempt, 4))
    raise RuntimeError(f"Exhausted retries fetching {page_url}")


def parse_directory_page(document: str, source_page: str) -> tuple[list[dict[str, object]], int, list[int]]:
    parser = DirectoryPageParser()
    parser.feed(document)
    count_text = " ".join("".join(parser.count_parts).split())
    if not count_text.isdigit():
        raise ValueError(f"Could not determine reported directory total: {count_text!r}")
    total = int(count_text)
    if not parser.names or len(parser.names) != len(parser.ids):
        raise ValueError(f"Exhibitor card/name ID count mismatch: {len(parser.names)} names vs {len(parser.ids)} IDs")
    if any(not name for name in parser.names):
        raise ValueError("Blank exhibitor name found")
    rows: list[dict[str, object]] = []
    for position, (name, exhibitor_id) in enumerate(zip(parser.names, parser.ids), start=1):
        detail_url = urljoin(BASE_URL, f"{DIRECTORY_PATH}/{exhibitor_id}")
        rows.append({
            "exhibitor_id": exhibitor_id,
            "company_name": name,
            "detail_url": detail_url,
            "source_page": source_page,
            "source_position": position,
        })
    return rows, total, sorted(parser.page_values)


def validate_records(records: list[dict[str, object]], reported_total: int, expected_pages: list[int], page_counts: dict[int, int]) -> None:
    ids = [str(row["exhibitor_id"]) for row in records]
    if not records or len(ids) != len(set(ids)):
        raise ValueError("Directory records are empty or contain duplicate stable IDs")
    if len(records) != reported_total:
        raise ValueError(f"Extracted {len(records)} rows, but directory reports {reported_total}")
    if sorted(page_counts) != expected_pages:
        raise ValueError("Fetched page coverage differs from directory pagination links")
    if sum(page_counts.values()) != reported_total:
        raise ValueError("Sum of page counts differs from the directory-reported total")
    for row in records:
        parsed = urlparse(str(row["detail_url"]))
        if parsed.hostname != "connect.interfoam.cn" or str(row["exhibitor_id"]) not in parsed.path:
            raise ValueError("Profile URL does not match the official stable exhibitor ID")
        if not str(row["source_page"]).startswith(DIRECTORY_URL + "?"):
            raise ValueError("Listing provenance does not point to the official directory page")


def extract(delay: float = 1.0) -> tuple[list[dict[str, object]], dict[str, object]]:
    if delay < 0:
        raise ValueError("Request delay must be non-negative")
    first_url = build_page_url(0)
    first_doc = fetch_page(first_url)
    first_records, reported_total, page_links = parse_directory_page(first_doc, first_url)
    if not page_links or page_links[0] != 0:
        raise ValueError(f"Unexpected pagination link coverage: {page_links}")
    page_size = len(first_records)
    if page_size <= 0:
        raise ValueError("First page has no exhibitors")
    expected_page_count = math.ceil(reported_total / page_size)
    expected_pages = list(range(expected_page_count))
    if page_links != expected_pages:
        raise ValueError(f"Pagination links {page_links} do not match reported total/page size ({expected_pages})")
    records = list(first_records)
    page_counts = {0: len(first_records)}
    for page in expected_pages[1:]:
        if delay:
            time.sleep(delay)
        page_url = build_page_url(page)
        page_records, page_total, page_links_check = parse_directory_page(fetch_page(page_url, referer=first_url), page_url)
        if page_total != reported_total or page_links_check != page_links:
            raise ValueError(f"Directory metadata changed during crawl at page {page}")
        expected_count = min(page_size, reported_total - page * page_size)
        if len(page_records) != expected_count:
            raise ValueError(f"Page {page} returned {len(page_records)} records; expected {expected_count}")
        page_counts[page] = len(page_records)
        records.extend(page_records)
    validate_records(records, reported_total, expected_pages, page_counts)
    metadata: dict[str, object] = {
        "event_name": "Interfoam China 2026",
        "source_listing_url": DIRECTORY_URL,
        "control_sheet_directory_url": CONTROL_SHEET_DIRECTORY_URL,
        "control_sheet_url_note": "The control-sheet URL is a general page showing 2025 lists; the current 2026 showroom link was followed from that official page.",
        "access_method": "public official exhibitor showroom over HTTPS; no login or reusable session state",
        "reported_total": reported_total,
        "records_extracted": len(records),
        "unique_exhibitor_ids": len({str(row["exhibitor_id"]) for row in records}),
        "page_count": len(expected_pages),
        "page_size_first_page": page_size,
        "records_by_page": page_counts,
        "covered_pages_zero_based": expected_pages,
        "request_timeout_seconds": 25,
        "retry_policy": "up to two retries for transient network errors and HTTP 408/429/5xx",
        "request_delay_seconds": delay,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    return records, metadata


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
    expected_csv = [{key: str(row[key]) for key in FIELDS} for row in records]
    if csv_rows != expected_csv or json_rows != records:
        raise ValueError("CSV/JSON read-back does not match the validated records")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("Result/Exhibition Organizers/Interfoam_China_2026_exhibitors.csv"))
    parser.add_argument("--json-output", type=Path, default=Path("Result/Exhibition Organizers/Interfoam_China_2026_exhibitors.json"))
    parser.add_argument("--sleep", type=float, default=1.0, help="Delay in seconds between directory pages")
    args = parser.parse_args()
    records, metadata = extract(args.sleep)
    write_outputs(records, metadata, args.output, args.json_output)
    verify_outputs(records, args.output, args.json_output)
    print(json.dumps({"status": "ok", "records": len(records), "reported_total": metadata["reported_total"], "unique_ids": metadata["unique_exhibitor_ids"], "pages": metadata["page_count"], "csv": str(args.output), "json": str(args.json_output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
