#!/usr/bin/env python3
"""Extract the public GITEX GLOBAL 2026 exhibitor directory.

The official public listing hydrates normal visible result cards from a
same-origin form POST.  It uses the native ten-record batch size and signals
completion by returning an empty terminal batch; it does not publish a total.
No credentials, cookies, CAPTCHA interaction, or inquiry/profile actions are
used.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import time
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

LANDING_URL = "https://exhibitors.gitex.com/gitex-global-2026/Exhibitor"
ENDPOINT_URL = "https://exhibitors.gitex.com/gitex-global-2026/Exhibitor/fetchExhibitors"
USER_AGENT = "external-data-study-gitex-global-2026-extractor/1.0"
NATIVE_PAGE_SIZE = 10
FIELDS = (
    "exhibitor_id", "company_name", "stand", "country", "description", "sectors",
    "profile_url", "source_url", "source_position",
)


def clean(value: str) -> str:
    return " ".join(html.unescape(value).split())


class CardParser(HTMLParser):
    """Parse one official returned-card fragment without third-party packages."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self._card_depth = 0
        self._card: dict[str, list[str] | str] | None = None
        self._capture: str | None = None
        self._capture_tag: str | None = None
        self._capture_depth = 0
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if tag == "div" and self._card is not None:
            self._card_depth += 1
        if tag == "div" and self._card is None and "item" in classes and "list-group-item" in classes:
            self._card = {"sectors": []}
            self._card_depth = 1
            return
        if self._card is None:
            return
        if tag == "a" and "ExbDetails/" in (attributes.get("href") or ""):
            self._card["profile_url"] = urljoin(LANDING_URL, attributes["href"] or "")
        capture = None
        if tag == "h4" and "heading" in classes:
            capture = "company_name"
        elif tag == "p" and "list-group-item-text" in classes:
            capture = "description"
        # The source puts the sector class on the enclosing <ul>, not its <li>
        # children.  Its returned cards use no other list-item fields.
        elif tag == "li":
            capture = "sector"
        elif tag == "p" and "margin-bottom:0" in (attributes.get("style") or "").replace(" ", ""):
            capture = "stand"
        elif tag == "span" and "line-height:22px" in (attributes.get("style") or "").replace(" ", ""):
            capture = "country"
        if capture:
            self._capture = capture
            self._capture_tag = tag
            self._capture_depth = self._card_depth
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._card is not None and self._capture:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._card is None:
            return
        if self._capture and tag == self._capture_tag and self._capture_depth == self._card_depth:
            value = clean("".join(self._text))
            if self._capture == "sector":
                if value:
                    sectors = self._card["sectors"]
                    assert isinstance(sectors, list)
                    sectors.append(value)
            elif value:
                self._card[self._capture] = value
            self._capture = None
            self._capture_tag = None
            self._text = []
        if tag == "div":
            self._card_depth -= 1
            if self._card_depth == 0:
                self._finish_card()

    def _finish_card(self) -> None:
        assert self._card is not None
        profile_url = str(self._card.get("profile_url") or "")
        exhibitor_id = ""
        if "ExbDetails/" in profile_url:
            exhibitor_id = profile_url.split("ExbDetails/", 1)[1].split("/", 1)[0]
        company_name = clean(str(self._card.get("company_name") or ""))
        if not exhibitor_id or not company_name:
            raise ValueError("GITEX result card missing stable profile ID or company name")
        sectors = self._card["sectors"]
        assert isinstance(sectors, list)
        self.rows.append({
            "exhibitor_id": exhibitor_id,
            "company_name": company_name,
            "stand": clean(str(self._card.get("stand") or "")).removeprefix("Stand No- "),
            "country": clean(str(self._card.get("country") or "")),
            "description": clean(str(self._card.get("description") or "")),
            "sectors": " | ".join(dict.fromkeys(sectors)),
            "profile_url": profile_url,
            "source_url": LANDING_URL,
            "source_position": "",
        })
        self._card = None
        self._card_depth = 0
        self._capture = None
        self._capture_tag = None
        self._text = []


def parse_batch(payload: str) -> list[dict[str, str]]:
    if not payload.strip():
        return []
    parser = CardParser()
    parser.feed(payload)
    parser.close()
    if parser._card is not None:
        raise ValueError("GITEX response ended in an incomplete exhibitor card")
    if not parser.rows:
        raise ValueError("nonempty GITEX response contains no result cards")
    return parser.rows


def decode_response(payload: bytes, declared_charset: str | None) -> str:
    """Decode public HTML, failing only after tested non-lossy alternatives."""
    encodings = [declared_charset or "utf-8", "utf-8", "cp1252"]
    attempted: set[str] = set()
    for encoding in encodings:
        if encoding in attempted:
            continue
        attempted.add(encoding)
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise ValueError("GITEX result response could not be decoded as declared, UTF-8, or cp1252")


def request_batch(start: int, retries: int = 2) -> list[dict[str, str]]:
    form = {
        "limit": str(NATIVE_PAGE_SIZE), "start": str(start), "keyword_search": "",
        "cuntryId": "", "event_prod_cat_id": "", "exb_listed_as": "", "InitialKey": "",
        "selected_event_id": "", "start_up_exhibitors": "", "pav_country_id": "", "type": "",
        "vacancies": "", "product_search": "", "search_by_hall": "", "new_category": "",
        "new_sub_category": "", "new_sub_sub_category": "", "search_by_venue": "",
        "event_sector_value": "",
    }
    error: Exception | None = None
    for attempt in range(retries + 1):
        request = Request(
            ENDPOINT_URL, data=urlencode(form, doseq=True).encode(),
            headers={"User-Agent": USER_AGENT, "Referer": LANDING_URL,
                     "Content-Type": "application/x-www-form-urlencoded", "Accept": "text/html, */*;q=0.01"},
        )
        try:
            with urlopen(request, timeout=45) as response:
                if response.status != 200:
                    raise RuntimeError(f"start {start}: HTTP {response.status}")
                payload = decode_response(response.read(), response.headers.get_content_charset())
            return parse_batch(payload)
        except (HTTPError, URLError, TimeoutError) as caught:
            error = caught
            if isinstance(caught, HTTPError) and caught.code not in (408, 429, 500, 502, 503, 504):
                raise RuntimeError(f"start {start}: HTTP {caught.code}") from caught
            if attempt < retries:
                time.sleep(min(4, 2**attempt))
    raise RuntimeError(f"start {start}: failed after {retries + 1} attempts") from error


def extract() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    start = 0
    while True:
        batch = request_batch(start)
        if not batch:
            break
        if len(batch) > NATIVE_PAGE_SIZE:
            raise ValueError(f"start {start}: source exceeded native {NATIVE_PAGE_SIZE}-card page size")
        rows.extend(batch)
        if len(batch) < NATIVE_PAGE_SIZE:
            # A short final batch is valid only when the following native
            # offset is explicitly empty; do not infer completion from size.
            terminal_start = start + NATIVE_PAGE_SIZE
            if request_batch(terminal_start):
                raise ValueError(f"start {start}: short batch was followed by more source records")
            start = terminal_start
            break
        start += NATIVE_PAGE_SIZE
        time.sleep(0.2)
    if not rows:
        raise ValueError("GITEX directory returned no exhibitors")
    validate(rows, terminal_start=start)
    for position, row in enumerate(rows, start=1):
        row["source_position"] = str(position)
    return rows


def validate(rows: Iterable[dict[str, str]], terminal_start: int | None = None) -> None:
    records = list(rows)
    if not records:
        raise ValueError("cannot write an empty directory")
    ids = [row.get("exhibitor_id", "") for row in records]
    duplicates = [value for value, count in Counter(ids).items() if count > 1]
    if duplicates:
        raise ValueError(f"duplicate exhibitor IDs: {duplicates[:10]}")
    if any(not clean(row.get("company_name", "")) for row in records):
        raise ValueError("directory contains a missing company name")
    if any(not row.get("profile_url", "").startswith("https://exhibitors.gitex.com/gitex-global-2026/Exhibitor/ExbDetails/") for row in records):
        raise ValueError("directory contains an unexpected profile URL")
    if terminal_start is not None and (
        terminal_start % NATIVE_PAGE_SIZE or not (len(records) <= terminal_start < len(records) + NATIVE_PAGE_SIZE)
    ):
        raise ValueError("terminal offset is incompatible with native-page record coverage")


def atomic_write(path: Path, content: str, encoding: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding=encoding, newline="", dir=path.parent, delete=False) as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
        temporary = Path(handle.name)
    temporary.replace(path)


def write_outputs(rows: list[dict[str, str]], csv_path: Path, json_path: Path) -> None:
    validate(rows)
    buffer = __import__("io").StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader(); writer.writerows(rows)
    payload = {
        "source_csv": csv_path.name,
        "reported_total": len(rows),
        "field_order": list(FIELDS),
        "records": rows,
    }
    atomic_write(csv_path, buffer.getvalue(), "utf-8-sig")
    atomic_write(json_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "utf-8")
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    json_rows = loaded.get("records") if isinstance(loaded, dict) else None
    if (
        not isinstance(loaded, dict)
        or loaded.get("source_csv") != csv_path.name
        or loaded.get("reported_total") != len(rows)
        or loaded.get("field_order") != list(FIELDS)
        or csv_rows != json_rows
        or any(tuple(row) != FIELDS for row in csv_rows)
    ):
        raise ValueError("CSV/JSON read-back equivalence failed")
    validate(csv_rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--json-output", type=Path, required=True)
    args = parser.parse_args()
    rows = extract()
    write_outputs(rows, args.output, args.json_output)
    print(json.dumps({"records": len(rows), "csv": str(args.output), "json": str(args.json_output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
