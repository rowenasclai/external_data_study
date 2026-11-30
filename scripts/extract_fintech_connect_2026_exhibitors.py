#!/usr/bin/env python3
"""Extract the public, server-rendered FinTech Connect 2026 exhibitor directory."""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin
from urllib.request import Request, urlopen

SOURCE_URL = "https://www.fintechconnect.com/exhibitors"
ALPHABET = ("0-9",) + tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
FIELDS = ["exhibitor_id", "company_name", "stand", "detail_page_url", "source_url", "source_position"]
TITLE = re.compile(
    r'<a\b(?=[^>]*\bclass="[^"]*m-exhibitors-list__list__items__item__header__title__link)(?=[^>]*\bhref="(?P<href>[^"]+)")(?=[^>]*\baria-label="Exhibitor\s*-\s*(?P<label>[^"-]+?)\s*-\s*Name")[^>]*>(?P<name>.*?)</a>',
    re.I | re.S,
)
STAND = re.compile(r'm-exhibitors-list__list__items__item__header__meta__stand[^>]*>\s*Stand:\s*(.*?)\s*</span>', re.I | re.S)
ID = re.compile(r'-(\d+)$')


def clean(value: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value)).split())


def parse_directory(text: str, source_url: str = SOURCE_URL) -> list[dict[str, str]]:
    """Pure parser for one server-rendered directory response."""
    matches = list(TITLE.finditer(text))
    if not matches:
        raise ValueError("no exhibitor title links found")
    rows = []
    for position, match in enumerate(matches, 1):
        name = clean(match.group("name"))
        if not name:
            raise ValueError(f"missing company name at source position {position}")
        labelled = re.search(r'aria-labelledby="([^"]+)"', text[max(0, match.start()-220):match.start()], re.I)
        stable = ID.search(labelled.group(1) if labelled else "")
        if not stable:
            raise ValueError(f"missing immutable numeric exhibitor ID for {name!r}")
        end = matches[position].start() if position < len(matches) else len(text)
        stand_match = STAND.search(text[match.end():end])
        rows.append({
            "exhibitor_id": stable.group(1),
            "company_name": name,
            "stand": clean(stand_match.group(1)) if stand_match else "",
            "detail_page_url": urljoin(source_url, html.unescape(match.group("href"))),
            "source_url": source_url,
            "source_position": str(position),
        })
    return rows


def fetch(url: str) -> str:
    request = Request(url, headers={"User-Agent": "external-data-study/1.0"})
    with urlopen(request, timeout=45) as response:
        if response.status != 200:
            raise ValueError(f"unexpected HTTP status {response.status} for {url}")
        return response.read().decode("utf-8")


def validate(rows: list[dict[str, str]], expected: int) -> None:
    if not rows or len(rows) != expected:
        raise ValueError(f"count mismatch: parsed={len(rows)} expected={expected}")
    ids = [row["exhibitor_id"] for row in rows]
    dupes = [ident for ident, count in Counter(ids).items() if count > 1]
    if dupes:
        raise ValueError(f"duplicate exhibitor IDs: {dupes[:8]}")
    for row in rows:
        if not row["company_name"] or not row["detail_page_url"].startswith("https://"):
            raise ValueError(f"required field/HTTPS URL violation: {row!r}")


def atomic_write(path: Path, text: str, encoding: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding=encoding, newline="", dir=path.parent, delete=False) as handle:
        handle.write(text)
        handle.flush(); os.fsync(handle.fileno())
        temporary = Path(handle.name)
    temporary.replace(path)


def write_outputs(rows: list[dict[str, str]], csv_path: Path, json_path: Path) -> None:
    import io
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader(); writer.writerows(rows)
    atomic_write(csv_path, stream.getvalue(), "utf-8-sig")
    atomic_write(json_path, json.dumps({"source_url": SOURCE_URL, "reported_total": len(rows), "field_order": FIELDS, "records": rows}, ensure_ascii=False, indent=2) + "\n", "utf-8")


def read_back(csv_path: Path, json_path: Path, expected: int) -> None:
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle); csv_rows = list(reader)
        if reader.fieldnames != FIELDS: raise ValueError("CSV schema order mismatch")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    if payload.get("field_order") != FIELDS or payload.get("records") != csv_rows: raise ValueError("CSV/JSON mismatch")
    validate(csv_rows, expected)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--json-output", type=Path, required=True)
    args = parser.parse_args()
    # The landing view is a partial/default batch; the site's own A–Z/0–9
    # links provide the full public partition.  Retain that native scope order.
    landing_ids = {row["exhibitor_id"] for row in parse_directory(fetch(SOURCE_URL))}
    rows: list[dict[str, str]] = []
    scope_ids: set[str] = set()
    for letter in ALPHABET:
        scoped_rows = parse_directory(fetch(f"{SOURCE_URL}?azletter={letter}"))
        for row in scoped_rows:
            row["source_url"] = f"{SOURCE_URL}?azletter={letter}"
            row["source_position"] = str(len(rows) + 1)
            rows.append(row)
            scope_ids.add(row["exhibitor_id"])
    if len(scope_ids) != len(rows):
        raise ValueError("duplicate exhibitor ID across native alphabetic scopes")
    if not landing_ids <= scope_ids:
        raise ValueError(f"landing IDs omitted by native scopes: {len(landing_ids - scope_ids)}")
    validate(rows, len(scope_ids))
    write_outputs(rows, args.output, args.json_output)
    read_back(args.output, args.json_output, len(scope_ids))
    print(f"validated rows={len(rows)} landing_batch={len(landing_ids)} alphabetic_union={len(scope_ids)} csv={args.output} json={args.json_output}")

if __name__ == "__main__":
    main()
