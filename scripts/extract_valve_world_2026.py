#!/usr/bin/env python3
"""Extract the public VALVE WORLD EXPO 2026 directory via its official JSON API."""
from __future__ import annotations

import argparse
import csv
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

BASE_URL = "https://www.valveworldexpo.com"
DIRECTORY_PAGE = f"{BASE_URL}/vis/v1/en/directory/a"
API_ROOT = f"{BASE_URL}/vis-api/vis/v1/en"
META_URL = f"{API_ROOT}/directory/meta"
FIELDS = (
    "exhibitor_id", "company_name", "country", "city", "location",
    "profile_url", "source_page", "source_position",
)
RETRYABLE_HTTP = {408, 429, 500, 502, 503, 504}


def fetch_json(url: str, *, referer: str, timeout: int = 25, retries: int = 2) -> Any:
    """Fetch JSON from the public site with verified TLS, bounded retries, and no auth state."""
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; exhibition-directory-audit/1.0)",
        "Accept": "application/json, text/plain, */*",
        "X-Vis-Domain": BASE_URL,
        "Referer": referer,
        "Origin": BASE_URL,
    }
    for attempt in range(retries + 1):
        try:
            request = Request(url, headers=headers)
            with urlopen(request, timeout=timeout) as response:
                if response.status != 200:
                    raise RuntimeError(f"Unexpected HTTP status {response.status} for {url}")
                charset = response.headers.get_content_charset() or "utf-8"
                return json.loads(response.read().decode(charset))
        except HTTPError as exc:
            if exc.code not in RETRYABLE_HTTP or attempt >= retries:
                raise
            time.sleep(min(2 ** attempt, 4))
        except (URLError, TimeoutError, OSError):
            if attempt >= retries:
                raise
            time.sleep(min(2 ** attempt, 4))
    raise RuntimeError(f"Exhausted retries fetching {url}")


def parse_meta(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("links"), list):
        raise ValueError("Directory meta response is not an object containing links[]")
    links = payload["links"]
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for item in links:
        if not isinstance(item, dict):
            raise ValueError("Directory meta contains a non-object link")
        link = str(item.get("link", "")).strip()
        if not link or link in seen:
            raise ValueError(f"Directory meta contains a blank or duplicate link: {link!r}")
        if not isinstance(item.get("isFilled"), bool):
            raise ValueError(f"Directory meta link {link!r} has no boolean isFilled value")
        seen.add(link)
        result.append({"link": link, "label": str(item.get("label", "")), "isFilled": item["isFilled"]})
    if not result:
        raise ValueError("Directory meta returned no links")
    if not any(item["isFilled"] for item in result):
        raise ValueError("Directory meta reports no filled letter pages")
    return result


def parse_listing(payload: Any, *, link: str, source_page: str, position_start: int = 1) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise ValueError(f"Directory response for {link!r} is not a JSON list")
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(payload, start=position_start):
        if not isinstance(item, dict):
            raise ValueError(f"Directory response for {link!r} contains a non-object record")
        exhibitor_id = str(item.get("id", "")).strip()
        company_name = str(item.get("name", "")).strip()
        profile_key = str(item.get("exhSeoId", "")).strip()
        if not exhibitor_id or not company_name or not profile_key:
            raise ValueError(f"Directory record on {link!r} lacks stable id, name, or profile key")
        rows.append({
            "exhibitor_id": exhibitor_id,
            "company_name": company_name,
            "country": str(item.get("country", "")).strip(),
            "city": str(item.get("city", "")).strip(),
            "location": str(item.get("location", "")).strip(),
            # Proven in the ordinary public directory UI: each card's Details
            # link is /vis/v1/en/exhprofiles/{exhSeoId}.
            "profile_url": f"{BASE_URL}/vis/v1/en/exhprofiles/{profile_key}",
            "source_page": source_page,
            "source_position": index,
        })
    return rows


def validate_records(records: list[dict[str, Any]], expected_pages: list[str], page_counts: dict[str, int]) -> None:
    if not records:
        raise ValueError("No exhibitor records were extracted")
    ids = [row["exhibitor_id"] for row in records]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate stable exhibitor IDs found across letter pages")
    if any(not row["company_name"].strip() for row in records):
        raise ValueError("Blank company name found")
    if any(not row["profile_url"].startswith(f"{BASE_URL}/vis/v1/en/exhprofiles/") for row in records):
        raise ValueError("Invalid public profile URL found")
    allowed_pages = {f"{API_ROOT}/directory/{link}" for link in expected_pages}
    if any(row["source_page"] not in allowed_pages for row in records):
        raise ValueError("Record provenance points outside the covered official directory pages")
    for link in expected_pages:
        observed = sum(row["source_page"] == f"{API_ROOT}/directory/{link}" for row in records)
        if observed != page_counts[link]:
            raise ValueError(f"Coverage mismatch for directory page {link!r}")


def extract(delay: float = 1.0) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if delay < 0:
        raise ValueError("Request delay must be non-negative")
    meta = parse_meta(fetch_json(META_URL, referer=DIRECTORY_PAGE))
    filled = [item for item in meta if item["isFilled"]]
    records: list[dict[str, Any]] = []
    page_counts: dict[str, int] = {}
    for page_index, item in enumerate(filled):
        if delay:
            time.sleep(delay)
        link = item["link"]
        source_page = f"{API_ROOT}/directory/{link}"
        referer = urljoin(BASE_URL, f"/vis/v1/en/directory/{link}")
        page_records = parse_listing(
            fetch_json(source_page, referer=referer), link=link,
            source_page=source_page, position_start=len(records) + 1,
        )
        if not page_records:
            raise ValueError(f"Directory meta marks {link!r} as filled but its response is empty")
        page_counts[link] = len(page_records)
        records.extend(page_records)
    expected_pages = [item["link"] for item in filled]
    validate_records(records, expected_pages, page_counts)
    metadata = {
        "event_name": "VALVE WORLD EXPO 2026",
        "source_listing_url": DIRECTORY_PAGE,
        "source_api_root": API_ROOT,
        "directory_meta_url": META_URL,
        "access_method": "public official JSON API over HTTPS; no login or reusable session state",
        "request_timeout_seconds": 25,
        "retry_policy": "up to two retries for transient network errors and HTTP 408/429/5xx",
        "request_delay_seconds": delay,
        "covered_directory_links": expected_pages,
        "filled_directory_link_count": len(expected_pages),
        "directory_meta_link_count": len(meta),
        "records_by_link": page_counts,
        "records_extracted": len(records),
        "unique_exhibitor_ids": len({row["exhibitor_id"] for row in records}),
        "directory_meta_reports_total": False,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    return records, metadata


def write_outputs(records: list[dict[str, Any]], metadata: dict[str, Any], csv_path: Path, json_path: Path) -> None:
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


def verify_outputs(records: list[dict[str, Any]], csv_path: Path, json_path: Path) -> None:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        csv_records = list(csv.DictReader(handle))
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    json_records = payload.get("records")
    if len(csv_records) != len(records) or len(json_records or []) != len(records):
        raise ValueError("CSV/JSON read-back count differs from extracted record count")
    if csv_records != [{key: str(row[key]) for key in FIELDS} for row in records]:
        raise ValueError("CSV read-back differs from extracted records")
    if json_records != records:
        raise ValueError("JSON read-back differs from extracted records")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("Result/Other Events/Valve World Expo 2026/valve_world_expo_2026_exhibitors.csv"))
    parser.add_argument("--json-output", type=Path, default=Path("Result/Other Events/Valve World Expo 2026/valve_world_expo_2026_exhibitors.json"))
    parser.add_argument("--sleep", type=float, default=1.0, help="Delay in seconds between directory page requests")
    args = parser.parse_args()
    records, metadata = extract(args.sleep)
    write_outputs(records, metadata, args.output, args.json_output)
    verify_outputs(records, args.output, args.json_output)
    print(json.dumps({"status": "ok", "records": len(records), "unique_ids": metadata["unique_exhibitor_ids"], "covered_links": metadata["filled_directory_link_count"], "csv": str(args.output), "json": str(args.json_output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
