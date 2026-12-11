#!/usr/bin/env python3
"""Extract the public Big 5 Global 2026 exhibitor directory.

The official directory exposes numbered pages through its normal public
pagination route. This extractor follows those pages at a conservative rate,
keeps source exhibitor IDs, and makes inferred coverage explicit because the
site exposes a last-page offset rather than a separate total count.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from http.cookiejar import CookieJar
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

DIRECTORY_URL = "https://exhibitors.big5global.com/big-5-global-2026/Exhibitor"
EVENT_URL = "https://www.big5global.com/"
USER_AGENT = "external-data-study-big5-exhibitor-extractor/1.0"
PAGE_SIZE = 24
FIELDS = ("exhibitor_id", "company_name", "detail_url", "source_page", "source_position")


def clean(value: str) -> str:
    return " ".join(html.unescape(value).split()).strip()


class DirectoryParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.records: list[dict[str, str]] = []
        self.page_offsets: list[int] = []
        self.current: dict[str, str | list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        values = dict(attrs)
        href = values.get("href") or ""
        class_names = (values.get("class") or "").split()
        if "ajax-pagination-link" in class_names:
            page_value = values.get("data-page") or ""
            if page_value.isdigit():
                self.page_offsets.append(int(page_value))
        exhibitor_id = values.get("data-exb-id") or ""
        if "/ExbDetails/" in href and exhibitor_id:
            self.current = {"exhibitor_id": exhibitor_id, "detail_url": href, "text": []}

    def handle_data(self, data: str) -> None:
        if self.current is not None:
            text = self.current["text"]
            assert isinstance(text, list)
            text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.current is not None:
            text = self.current["text"]
            assert isinstance(text, list)
            self.records.append({
                "exhibitor_id": str(self.current["exhibitor_id"]),
                "company_name": clean("".join(text)),
                "detail_url": str(self.current["detail_url"]),
            })
            self.current = None


def parse_listing(document: str, source_page: str, offset: int) -> tuple[list[dict[str, str]], list[int]]:
    parser = DirectoryParser()
    parser.feed(document)
    grouped: dict[str, dict[str, str]] = {}
    for item in parser.records:
        identifier = item["exhibitor_id"]
        name = item["company_name"]
        detail_url = item["detail_url"]
        if not identifier.isdigit():
            raise ValueError(f"Big 5 Global card has a non-numeric source ID at offset {offset}")
        if identifier not in grouped:
            grouped[identifier] = {"exhibitor_id": identifier, "company_name": name, "detail_url": detail_url}
            continue
        existing = grouped[identifier]
        if name and existing["company_name"] and name != existing["company_name"]:
            raise ValueError(f"Big 5 Global source ID has conflicting names: {identifier}")
        if name and not existing["company_name"]:
            existing["company_name"] = name
        if detail_url and not existing["detail_url"]:
            existing["detail_url"] = detail_url
    rows: list[dict[str, str]] = []
    for position, row in enumerate(grouped.values(), start=offset + 1):
        if not row["company_name"]:
            raise ValueError(f"Big 5 Global source ID has no non-empty company name: {row['exhibitor_id']}")
        rows.append({**row, "source_page": source_page, "source_position": str(position)})
    return rows, sorted(set(parser.page_offsets))


def validate(rows: list[dict[str, str]], expected_total: int | None = None) -> None:
    if not rows:
        raise ValueError("Big 5 Global extraction returned no exhibitors")
    ids = [row.get("exhibitor_id", "") for row in rows]
    if any(not identifier for identifier in ids) or len(ids) != len(set(ids)):
        raise ValueError("Big 5 Global output has missing or duplicate exhibitor IDs")
    if expected_total is not None and len(rows) != expected_total:
        raise ValueError(f"Big 5 Global coverage mismatch: extracted {len(rows)}, expected {expected_total}")
    for row in rows:
        if not row.get("company_name", "").strip():
            raise ValueError(f"Big 5 Global output row missing company name: {row.get('exhibitor_id')}")
        if not row.get("detail_url", "").startswith("https://") or not row.get("source_page", "").startswith("https://"):
            raise ValueError(f"Big 5 Global output row has a non-HTTPS provenance URL: {row.get('exhibitor_id')}")


class HiddenInputParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.values: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "input":
            return
        values = dict(attrs)
        key = values.get("id") or values.get("name") or ""
        if key in {"baseurl", "event_slug", "selected_pass_event"}:
            self.values[key] = values.get("value") or ""


def hidden_inputs(document: str) -> dict[str, str]:
    parser = HiddenInputParser()
    parser.feed(document)
    return parser.values


def fetch(opener, url: str, data: bytes | None = None, timeout: int = 20, retries: int = 2) -> str:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            headers = {
                "User-Agent": USER_AGENT,
                "Accept": "text/html, */*; q=0.01" if data is not None else "text/html,application/xhtml+xml",
                "Referer": DIRECTORY_URL,
            }
            if data is not None:
                headers["X-Requested-With"] = "XMLHttpRequest"
                headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
            request = Request(url, data=data, headers=headers)
            with opener.open(request, timeout=timeout) as response:
                if response.status != 200:
                    raise RuntimeError(f"Big 5 Global unexpected HTTP status {response.status} for {url}")
                return response.read(1500000).decode("utf-8", errors="replace")
        except HTTPError as error:
            last_error = error
            if error.code not in (408, 429, 500, 502, 503, 504) or attempt >= retries:
                raise RuntimeError(f"Big 5 Global request failed with HTTP {error.code} for {url}") from error
        except (URLError, TimeoutError, OSError) as error:
            last_error = error
            if attempt >= retries:
                break
        if attempt < retries:
            time.sleep(1 << attempt)
    raise RuntimeError(f"Big 5 Global request failed after bounded retries for {url}") from last_error


def extract(sleep_seconds: float = 1.0) -> tuple[list[dict[str, str]], dict[str, object]]:
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    first_document = fetch(opener, DIRECTORY_URL)
    form = hidden_inputs(first_document)
    base_url = form.get("baseurl", "")
    event_slug = form.get("event_slug", "")
    event_id = form.get("selected_pass_event", "")
    if not base_url.startswith("https://exhibitors.big5global.com/"):
        raise ValueError(f"Unexpected Big 5 Global pagination base URL: {base_url!r}")
    if event_slug != "big-5-global-2026" or not event_id.isdigit():
        raise ValueError(f"Unexpected Big 5 Global event form metadata: slug={event_slug!r}")
    first_rows, offsets = parse_listing(first_document, DIRECTORY_URL, 0)
    if len(first_rows) != PAGE_SIZE:
        raise ValueError(f"Big 5 Global first page size changed: expected {PAGE_SIZE}, got {len(first_rows)}")
    positive_offsets = [offset for offset in offsets if offset > 0]
    if not positive_offsets:
        raise ValueError("Big 5 Global pagination does not expose a last offset")
    last_offset = max(positive_offsets)
    if last_offset % PAGE_SIZE:
        raise ValueError(f"Big 5 Global last offset is not aligned to page size: {last_offset}")
    page_offsets = list(range(0, last_offset + 1, PAGE_SIZE))
    rows = list(first_rows)
    coverage: list[dict[str, object]] = [{"offset": 0, "records": len(first_rows), "source_page": DIRECTORY_URL}]
    for offset in page_offsets[1:]:
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)
        page_url = base_url + "/Exhibitor/ajaxPaginationData/" + str(offset)
        form_data = {
            "page": str(offset), "keywords": "", "keyword_search": "", "country_id": "",
            "event_prod_cat_id": "", "exb_listed_as": "", "sortBy": "", "event_id": event_id,
            "InitialKey": "", "ExhibitorDataView": "", "certificationId": "", "sub_category": "",
            "companyActivity": "", "brand_search": "", "is_sustainable": "",
            "eco_trail_form_type": "", "event_theme": "", "colocated_event_id": "",
        }
        document = fetch(opener, page_url, urlencode(form_data).encode("utf-8"))
        page_rows, _ = parse_listing(document, page_url, offset)
        if offset < last_offset and len(page_rows) != PAGE_SIZE:
            raise ValueError(f"Big 5 Global page coverage mismatch at offset {offset}: expected {PAGE_SIZE}, got {len(page_rows)}")
        if offset == last_offset and not 0 < len(page_rows) <= PAGE_SIZE:
            raise ValueError(f"Big 5 Global final-page coverage invalid at offset {offset}: got {len(page_rows)}")
        rows.extend(page_rows)
        coverage.append({"offset": offset, "records": len(page_rows), "source_page": page_url})
    inferred_total = last_offset + coverage[-1]["records"]
    if len(rows) != inferred_total:
        raise ValueError(f"Big 5 Global total mismatch: extracted {len(rows)}, pagination implies {inferred_total}")
    validate(rows, inferred_total)
    metadata: dict[str, object] = {
        "event": "Big 5 Global 2026",
        "event_url": EVENT_URL,
        "directory_url": DIRECTORY_URL,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "page_size": PAGE_SIZE,
        "last_page_offset": last_offset,
        "source_reported_total": None,
        "inferred_total_from_last_offset_and_last_page": inferred_total,
        "records_extracted": len(rows),
        "unique_exhibitor_ids": len({row["exhibitor_id"] for row in rows}),
        "pages_fetched": len(coverage),
        "coverage": coverage,
        "method": "Public official directory HTML plus its ordinary UI XHR POST pagination endpoint; event ID and endpoint base URL read from public page form; ephemeral in-memory cookies; default TLS verification; 20s timeout; bounded transient retries; one-second inter-page delay; no login or browser state. The site exposes a Last offset, not a separate reported total; inferred total is confirmed against every fetched page.",
    }
    return rows, metadata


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


def readback_validate(csv_path: Path, json_path: Path, expected_total: int) -> None:
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    json_rows = json.loads(json_path.read_text(encoding="utf-8"))["records"]
    if list(csv_rows[0]) != list(FIELDS) or csv_rows != json_rows:
        raise ValueError("Big 5 Global CSV/JSON field order or values differ")
    validate(json_rows, expected_total)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--json-output", type=Path, required=True)
    parser.add_argument("--sleep", type=float, default=1.0)
    args = parser.parse_args()
    rows, metadata = extract(args.sleep)
    atomic_write(rows, args.output, args.json_output, metadata)
    readback_validate(args.output, args.json_output, len(rows))
    print(f"records={len(rows)} unique_ids={metadata['unique_exhibitor_ids']} pages={metadata['pages_fetched']} last_offset={metadata['last_page_offset']} csv={args.output} json={args.json_output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
