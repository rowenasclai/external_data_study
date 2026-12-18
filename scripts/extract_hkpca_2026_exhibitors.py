#!/usr/bin/env python3
"""Extract the public HKPCA Show 2026 Digital Showroom directory.

The organizer's public page embeds the public Digital Showroom in an iframe.
This extractor discovers the current public data-table parameters from that
iframe, then repeats its documented UI request (which natively requests all
records with ``length=10000``).  No account/session state is used.
"""
from __future__ import annotations

import argparse
import csv
import html
import io
import json
import os
import re
import tempfile
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

LANDING_URL = "https://www.hkpcashow.org/en/show/exhibitor-list/"
DIRECTORY_URL = "https://exhibitors.informamarkets-info.com/event/PCB2026/en-US/"
FIELDS = (
    "source_position", "exhibitor_id", "company_name", "country_region",
    "hall", "booth_number", "pavilion", "address", "website",
    "description", "product_categories", "brands", "profile_url",
    "logo_url", "source_url",
)


def clean(value: object) -> str:
    return " ".join(html.unescape(str(value or "")).split())


def public_contract(document: str) -> dict[str, str]:
    fair_id = re.search(r'FairID:\s*"([^"]+)"', document)
    fair_code = re.search(r'FairCode:\s*"([^"]+)"', document)
    source_url = re.search(r'Url:\s*"([^"]+)"', document)
    if not (fair_id and fair_code and source_url):
        raise ValueError("HKPCA public directory contract fields missing")
    return {"FairID": fair_id.group(1), "FairCode": fair_code.group(1), "Url": source_url.group(1)}


def parse_payload(payload: object, contract: dict[str, str]) -> tuple[list[dict[str, str]], int]:
    if not isinstance(payload, dict):
        raise ValueError("HKPCA API payload is not an object")
    total = payload.get("recordsTotal")
    data = payload.get("data")
    if not isinstance(total, int) or total < 0 or not isinstance(data, list):
        raise ValueError("HKPCA API total or data missing")
    if total and not data:
        raise ValueError("HKPCA nonzero total has no rows")
    rows: list[dict[str, str]] = []
    base = contract["Url"].rstrip("/") + "/"
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("HKPCA API record is not an object")
        exhibitor_id = clean(item.get("ExhibitorID"))
        name = clean(item.get("ExhibitorNameEn")) or clean(item.get("ExhibitorNameChs"))
        if not exhibitor_id or not name:
            raise ValueError("HKPCA record missing stable ID or company name")
        stand = clean(item.get("StandNoStr"))
        hall, booth = (stand.split("~", 2) + [""] * 3)[1:3] if "~" in stand else ("", clean(item.get("StandNo")))
        rows.append({
            "source_position": "", "exhibitor_id": exhibitor_id, "company_name": name,
            "country_region": clean(item.get("CountryEn")) or clean(item.get("CountryChs")),
            "hall": clean(hall), "booth_number": clean(booth),
            "pavilion": clean(item.get("Field09")), "address": clean(item.get("Field01")),
            "website": clean(item.get("LinkEn")) or clean(item.get("LinkChs")),
            "description": clean(item.get("DescEn")) or clean(item.get("DescChs")),
            "product_categories": clean(item.get("ProductCategoryEn")) or clean(item.get("ProductCategoryChs")),
            "brands": clean(item.get("BrandEn")) or clean(item.get("BrandChs")),
            # The directory itself renders this ID route; a representative card
            # was opened in the ordinary visible UI before using this contract.
            "profile_url": urljoin(base, f"exhibitor/{exhibitor_id}"),
            "logo_url": clean(item.get("PhotoURL")), "source_url": DIRECTORY_URL,
        })
    return rows, total


def validate(rows: list[dict[str, str]], total: int) -> None:
    if len(rows) != total:
        raise ValueError(f"HKPCA count {len(rows)} != reported total {total}")
    identifiers = [row["exhibitor_id"] for row in rows]
    duplicates = sorted(identifier for identifier, count in Counter(identifiers).items() if count > 1)[:10]
    if duplicates:
        raise ValueError(f"HKPCA duplicate stable IDs: {duplicates}")
    if any(not row["company_name"] for row in rows):
        raise ValueError("HKPCA empty company name")


def fetch_text(url: str) -> str:
    request = Request(url, headers={"User-Agent": "external-data-study-hkpca/1.0"})
    with urlopen(request, timeout=45) as response:
        if response.status != 200:
            raise RuntimeError(f"HTTP {response.status} for {url}")
        return response.read().decode(response.headers.get_content_charset() or "utf-8")


def extract() -> list[dict[str, str]]:
    contract = public_contract(fetch_text(DIRECTORY_URL))
    params = {
        "fn": "getExhibitor", "orderfields": '["FeaturedExhibitor","ExhibitorNameEn","StandNoStr","CountryEn"]',
        "filter[country]": "", "filter[companyprefix]": "", "filter[productcategory]": "",
        "filter[hashtags]": "", "filter[businessnature]": "", "filter[exhibitortype]": "",
        "filter[venue]": "", "filter[fairlocation]": "", "HideEmptyProducts": "0",
        "filter[new]": "", "filter[sustainable]": "", "filter[besustainable]": "",
        "order[0][column]": "0", "order[0][dir]": "desc", "order[1][column]": "1",
        "order[1][dir]": "asc", "start": "0", "length": "10000", "draw": "1", "dt": "1",
        "SearchLog": "1", "FairID": contract["FairID"], "FairCode": contract["FairCode"],
        "DefineCountry": "False", "UseOldCountry": "False", "MyList": "0", "Email": "", "Url": contract["Url"],
    }
    raw = fetch_text("https://exhibitors.informamarkets-info.com/api?" + urlencode(params))
    rows, total = parse_payload(json.loads(raw), contract)
    validate(rows, total)
    for position, row in enumerate(rows, 1):
        row["source_position"] = str(position)
    return rows


def atomic_write(path: Path, content: str, encoding: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding=encoding, newline="", dir=path.parent, delete=False) as handle:
        handle.write(content); handle.flush(); os.fsync(handle.fileno())
        temporary = Path(handle.name)
    temporary.replace(path)


def write(rows: list[dict[str, str]], csv_path: Path, json_path: Path) -> None:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader(); writer.writerows(rows)
    atomic_write(csv_path, stream.getvalue(), "utf-8-sig")
    atomic_write(json_path, json.dumps(rows, ensure_ascii=False, indent=2) + "\n", "utf-8")
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    json_rows = json.loads(json_path.read_text(encoding="utf-8"))
    if csv_rows != json_rows or len(csv_rows) != len(rows):
        raise ValueError("HKPCA CSV/JSON read-back mismatch")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--json-output", type=Path, required=True)
    args = parser.parse_args()
    rows = extract()
    write(rows, args.output, args.json_output)
    print(json.dumps({"records": len(rows), "csv": str(args.output), "json": str(args.json_output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
