#!/usr/bin/env python3
"""Extract Taipei Building Show 2026's public exhibitor directory.

The official directory exposes categories, reported totals, and page-size controls
in its normal GET interface.  This extractor follows those public pages, preserves
source record IDs and URLs, and verifies per-category coverage before writing.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import math
import re
import time
from collections import OrderedDict
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin, urlsplit, urlunsplit, urlencode
from urllib.request import Request, urlopen

OVERVIEW_URL = "https://www.taipeibex.com.tw/en/exhibitor/show-area-data/index.html"
USER_AGENT = "external-data-study-taipeibex-exhibitor-extractor/1.0"
PAGE_SIZE = 40
FIELDS = (
    "exhibitor_id", "listing_record_id", "company_name", "profile_url",
    "categories", "source_page", "source_position",
)


def clean(value: str) -> str:
    return " ".join(html.unescape(value).split()).strip()


def encoded_url(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, quote(parts.path, safe="/:@!$'()*+,;=-._~%"), parts.query, parts.fragment))


class AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.current: tuple[str, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            href = dict(attrs).get("href") or ""
            self.current = (href, [])

    def handle_data(self, data: str) -> None:
        if self.current is not None:
            self.current[1].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.current is not None:
            href, text = self.current
            self.links.append((href, clean("".join(text))))
            self.current = None


def parse_categories(document: str, source_url: str = OVERVIEW_URL) -> list[dict[str, object]]:
    parser = AnchorParser()
    parser.feed(document)
    categories: list[dict[str, object]] = []
    for href, text in parser.links:
        match = re.fullmatch(r"(.+?)\s*\((\d+)\)", text)
        if not match or not href.rstrip("/").endswith("/list.html"):
            continue
        categories.append({
            "category": match.group(1).strip(),
            "reported_total": int(match.group(2)),
            "list_url": encoded_url(urljoin(source_url, href)),
        })
    if not categories:
        raise ValueError("Taipei Building overview has no category links with reported totals")
    names = [str(category["category"]) for category in categories]
    if len(names) != len(set(names)):
        raise ValueError("Taipei Building overview contains duplicate category names")
    return categories


class ListingParser(HTMLParser):
    def __init__(self, source_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.source_url = source_url
        self.records: list[dict[str, str]] = []
        self.li_depth = 0
        self.record_depth = 0
        self.record: dict[str, str] | None = None
        self.in_h3 = False
        self.in_name_anchor = False
        self.name_buffer: list[str] = []
        self.profile_href = ""
        self.title_buffer: list[str] = []
        self.in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)
        if tag == "title":
            self.in_title = True
        if tag == "li":
            self.li_depth += 1
            record_id = attrs_dict.get("id") or ""
            if re.fullmatch(r"[A-Fa-f0-9]{24,}", record_id):
                if self.record is not None:
                    raise ValueError("Nested Taipei Building exhibitor records are unsupported")
                self.record = {"listing_record_id": record_id}
                self.record_depth = self.li_depth
        elif tag == "h3" and self.record is not None:
            self.in_h3 = True
            self.in_name_anchor = False
            self.name_buffer = []
            self.profile_href = ""
        elif tag == "a" and self.in_h3 and self.record is not None:
            self.in_name_anchor = True
            self.profile_href = attrs_dict.get("href") or ""

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_buffer.append(data)
        if self.in_h3 and self.in_name_anchor:
            self.name_buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        if tag == "a" and self.in_name_anchor:
            self.in_name_anchor = False
        if tag == "h3" and self.in_h3:
            if self.record is not None:
                self.record["company_name"] = clean("".join(self.name_buffer))
                self.record["profile_url"] = urljoin(self.source_url, self.profile_href)
            self.in_h3 = False
        if tag == "li":
            if self.record is not None and self.li_depth == self.record_depth:
                self.records.append(self.record)
                self.record = None
                self.record_depth = 0
            self.li_depth = max(0, self.li_depth - 1)


def parse_listing_page(document: str, source_url: str, category: str, page_number: int, page_size: int = PAGE_SIZE) -> tuple[list[dict[str, str]], int, int, int]:
    total_match = re.search(r"Total\s*<span>\s*(\d+)\s*</span>", document, re.I)
    page_match = re.search(r"The\s*<span>\s*(\d+)\s*/\s*(\d+)\s*</span>\s*Page", document, re.I)
    if not total_match or not page_match:
        raise ValueError(f"Taipei Building page metadata missing for category {category}")
    total, current_page, page_count = int(total_match.group(1)), int(page_match.group(1)), int(page_match.group(2))
    if current_page != page_number or page_count != math.ceil(total / page_size):
        raise ValueError(f"Taipei Building pagination mismatch for {category}: page {current_page}/{page_count}, total {total}, size {page_size}")
    parser = ListingParser(source_url)
    parser.feed(document)
    rows: list[dict[str, str]] = []
    for position, item in enumerate(parser.records, start=(page_number - 1) * page_size + 1):
        profile_match = re.search(r"/exhibitor/([A-Fa-f0-9]{24,})/info\.html", item.get("profile_url", ""))
        if not profile_match or not item.get("company_name"):
            raise ValueError(f"Taipei Building row {category}:{position} lacks a source ID, profile URL, or name")
        rows.append({
            "exhibitor_id": profile_match.group(1),
            "listing_record_id": item["listing_record_id"],
            "company_name": item["company_name"],
            "profile_url": item["profile_url"],
            "categories": category,
            "source_page": source_url,
            "source_position": f"{category}:{position}",
        })
    ids = [row["listing_record_id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError(f"Taipei Building page has duplicate listing IDs in {category} page {page_number}")
    if len(rows) > page_size:
        raise ValueError(f"Taipei Building page exceeds requested page size in {category} page {page_number}")
    return rows, total, current_page, page_count


def merge_categories(source_rows: list[dict[str, str]]) -> list[dict[str, str]]:
    merged: OrderedDict[str, dict[str, str]] = OrderedDict()
    for row in source_rows:
        key = row["exhibitor_id"]
        if key not in merged:
            merged[key] = dict(row)
            continue
        current = merged[key]
        if current["company_name"] != row["company_name"]:
            raise ValueError(f"Taipei Building source ID has conflicting names: {key}")
        categories = current["categories"].split("; ")
        if row["categories"] not in categories:
            categories.append(row["categories"])
        current["categories"] = "; ".join(categories)
    return list(merged.values())


def validate(rows: list[dict[str, str]]) -> None:
    if not rows:
        raise ValueError("Taipei Building extraction returned no exhibitors")
    ids = [row.get("exhibitor_id", "") for row in rows]
    if any(not identifier for identifier in ids) or len(ids) != len(set(ids)):
        raise ValueError("Taipei Building output has missing or duplicate exhibitor IDs")
    for row in rows:
        if not row.get("company_name", "").strip() or not row.get("categories", "").strip():
            raise ValueError(f"Taipei Building output row missing name or category: {row.get('exhibitor_id')}")
        if not row.get("profile_url", "").startswith("https://") or not row.get("source_page", "").startswith("https://"):
            raise ValueError(f"Taipei Building output row has a non-HTTPS source URL: {row.get('exhibitor_id')}")


def fetch(url: str, timeout: int = 20, retries: int = 2) -> str:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"})
            with urlopen(request, timeout=timeout) as response:
                if response.status != 200:
                    raise RuntimeError(f"Taipei Building unexpected HTTP status {response.status} for {url}")
                charset = response.headers.get_content_charset() or "utf-8"
                return response.read(2000000).decode(charset, errors="replace")
        except HTTPError as error:
            last_error = error
            if error.code not in (408, 429, 500, 502, 503, 504) or attempt >= retries:
                raise RuntimeError(f"Taipei Building request failed with HTTP {error.code} for {url}") from error
        except (URLError, TimeoutError, OSError) as error:
            last_error = error
            if attempt >= retries:
                break
        if attempt < retries:
            time.sleep(1 << attempt)
    raise RuntimeError(f"Taipei Building request failed after bounded retries for {url}") from last_error


def extract(sleep_seconds: float = 1.0, page_size: int = PAGE_SIZE) -> tuple[list[dict[str, str]], dict[str, object]]:
    if page_size not in (10, 20, 30, 40):
        raise ValueError("Taipei Building page size must match a source-provided option: 10, 20, 30, or 40")
    overview = fetch(OVERVIEW_URL)
    categories = parse_categories(overview)
    source_rows: list[dict[str, str]] = []
    coverage: list[dict[str, object]] = []
    requests_made = 1
    for category in categories:
        base_url = str(category["list_url"])
        for page_number in range(1, math.ceil(int(category["reported_total"]) / page_size) + 1):
            page_url = base_url + "?" + urlencode({"currentPage": page_number, "pageSize": page_size, "tags": ""})
            document = fetch(page_url)
            rows, reported_total, current_page, page_count = parse_listing_page(document, page_url, str(category["category"]), page_number, page_size)
            if reported_total != int(category["reported_total"]):
                raise ValueError(f"Taipei Building total changed for {category['category']}: overview={category['reported_total']} page={reported_total}")
            expected_rows = min(page_size, reported_total - (page_number - 1) * page_size)
            if len(rows) != expected_rows:
                raise ValueError(f"Taipei Building coverage mismatch for {category['category']} page {page_number}: got {len(rows)}, expected {expected_rows}")
            source_rows.extend(rows)
            coverage.append({"category": category["category"], "page": current_page, "page_count": page_count, "records": len(rows), "reported_total": reported_total, "source_page": page_url})
            requests_made += 1
            time.sleep(sleep_seconds)
    expected_source_rows = sum(int(category["reported_total"]) for category in categories)
    if len(source_rows) != expected_source_rows:
        raise ValueError(f"Taipei Building total mismatch: extracted source rows {len(source_rows)}, overview totals {expected_source_rows}")
    merged = merge_categories(source_rows)
    validate(merged)
    metadata: dict[str, object] = {
        "event": "Taipei Building Show 2026",
        "source_url": OVERVIEW_URL,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "categories": categories,
        "category_total_sum": expected_source_rows,
        "source_listing_rows": len(source_rows),
        "unique_exhibitor_ids": len(merged),
        "duplicate_category_references": len(source_rows) - len(merged),
        "pages_fetched": len(coverage),
        "requests_made": requests_made,
        "page_size": page_size,
        "coverage": coverage,
        "method": "Public official HTML GET pages; source-provided pageSize control; default TLS verification; 20s timeout; bounded retries for transient errors; one-second inter-page delay; no login or browser state",
    }
    return merged, metadata


def atomic_write(rows: list[dict[str, str]], csv_path: Path, json_path: Path, metadata: dict[str, object]) -> None:
    for path in (csv_path, json_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8-sig", newline="", dir=csv_path.parent, delete=False) as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)
        csv_temp = Path(handle.name)
    with NamedTemporaryFile("w", encoding="utf-8", newline="", dir=json_path.parent, delete=False) as handle:
        json.dump({"metadata": metadata, "records": rows}, handle, ensure_ascii=False, indent=2); handle.write("\n")
        json_temp = Path(handle.name)
    csv_temp.replace(csv_path); json_temp.replace(json_path)


def readback_validate(csv_path: Path, json_path: Path) -> None:
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    json_rows = json.loads(json_path.read_text(encoding="utf-8"))["records"]
    if list(csv_rows[0]) != list(FIELDS) or csv_rows != json_rows:
        raise ValueError("Taipei Building CSV/JSON field order or values differ")
    validate(json_rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--json-output", type=Path, required=True)
    parser.add_argument("--sleep", type=float, default=1.0)
    parser.add_argument("--page-size", type=int, default=PAGE_SIZE)
    args = parser.parse_args()
    rows, metadata = extract(args.sleep, args.page_size)
    atomic_write(rows, args.output, args.json_output, metadata)
    readback_validate(args.output, args.json_output)
    print(f"unique_exhibitors={len(rows)} source_listing_rows={metadata['source_listing_rows']} category_total_sum={metadata['category_total_sum']} pages_fetched={metadata['pages_fetched']} csv={args.output} json={args.json_output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
