#!/usr/bin/env python3
"""Extract the public, paginated 2026 Hong Kong Food Festival exhibitor list."""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://food-expo.com.hk/fc_test/en/exhibitors_list19.php"
PAGE_SIZE = 30
FIELDS = [
    "stable_id", "company_name", "booth", "description", "website",
    "scope", "source_page", "source_url", "source_position",
]
CARD_RE = re.compile(
    r'<div class="threeListBox radius10 exhibitor">(.*?)(?=<div class="threeListBox radius10 exhibitor">|</div>\s*</div>\s*<div class="clear">)',
    re.I | re.S,
)


def text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def parse_page(content: str, source_url: str, source_page: int) -> tuple[list[dict[str, str]], int]:
    """Pure parser for one public category=0 page."""
    total_match = re.search(r"/\s*Total\s+(\d+)\s+Pages", content, re.I)
    if not total_match:
        raise ValueError("missing native total-page marker")
    total_pages = int(total_match.group(1))
    records: list[dict[str, str]] = []
    for card in CARD_RE.findall(content):
        name_match = re.search(r'<div class="name">(.*?)</div>', card, re.I | re.S)
        booth_match = re.search(r'<div class="threeListBox_booth">(.*?)</div>', card, re.I | re.S)
        if not name_match or not booth_match:
            raise ValueError("card lacks required name or booth")
        name, booth = text(name_match.group(1)), text(booth_match.group(1))
        booth = re.sub(r"^Booth\s+No\.\s*[：:]\s*", "", booth, flags=re.I)
        if not name:
            raise ValueError("blank company name")
        descriptions = re.findall(r'<div class="intro">\s*Description\s*[：:](.*?)</div>', card, re.I | re.S)
        website_match = re.search(r'Website\s*[：:]\s*<a\s+href="([^"]*)"', card, re.I | re.S)
        website = html.unescape(website_match.group(1)).strip() if website_match else ""
        if website in {"https://", "http://"}:
            website = ""
        stable_id = hashlib.sha256((name + "\0" + booth).encode("utf-8")).hexdigest()
        records.append({
            "stable_id": stable_id, "company_name": name, "booth": booth,
            "description": text(descriptions[0]) if descriptions else "",
            "website": website, "scope": "All", "source_page": str(source_page),
            "source_url": source_url, "source_position": "",
        })
    if not records:
        raise ValueError(f"no exhibitor cards on page {source_page}")
    return records, total_pages


def fetch(url: str) -> str:
    request = Request(url, headers={"User-Agent": "external-data-study-exhibitor-extractor/1.0"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=45) as response:
                if response.status != 200:
                    raise ValueError(f"HTTP {response.status}")
                return response.read().decode("utf-8")
        except Exception:
            if attempt == 2:
                raise
            time.sleep(1 + attempt)
    raise AssertionError("unreachable")


def atomic_write(path: Path, content: str, encoding: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding=encoding, newline="", dir=path.parent, delete=False) as handle:
        handle.write(content)
        handle.flush()
        temporary = Path(handle.name)
    temporary.replace(path)


def validate(rows: list[dict[str, str]], total_pages: int, page_counts: dict[int, int]) -> None:
    if sorted(page_counts) != list(range(1, total_pages + 1)):
        raise ValueError("missing native pages")
    if any(page_counts[p] != PAGE_SIZE for p in range(1, total_pages)):
        raise ValueError("unexpected non-terminal native page size")
    ids = [row["stable_id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate compound stable IDs (name + booth)")
    if any(not row["company_name"] for row in rows):
        raise ValueError("blank company name")


def write_outputs(rows: list[dict[str, str]], output: Path, json_output: Path) -> None:
    from io import StringIO
    csv_buffer = StringIO(newline="")
    writer = csv.DictWriter(csv_buffer, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader(); writer.writerows(rows)
    atomic_write(output, csv_buffer.getvalue(), "utf-8-sig")
    atomic_write(json_output, json.dumps(rows, ensure_ascii=False, indent=2) + "\n", "utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--json-output", type=Path, required=True)
    args = parser.parse_args()
    rows: list[dict[str, str]] = []; page_counts: dict[int, int] = {}; total_pages: int | None = None
    for page in range(1, 1000):
        source_url = BASE_URL + "?" + urlencode({"page": page, "category": 0, "keyword": ""})
        parsed, reported_pages = parse_page(fetch(source_url), source_url, page)
        if total_pages is None:
            total_pages = reported_pages
        elif reported_pages != total_pages:
            raise ValueError("native total-page count changed during run")
        page_counts[page] = len(parsed); rows.extend(parsed)
        if page == total_pages:
            break
    if total_pages is None:
        raise ValueError("no page fetched")
    for position, row in enumerate(rows, start=1): row["source_position"] = str(position)
    validate(rows, total_pages, page_counts)
    write_outputs(rows, args.output, args.json_output)
    print(f"records={len(rows)} pages={total_pages} page_counts={page_counts}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
