#!/usr/bin/env python3
"""Extract the public official INMEX China 2026 exhibitor-logo directory."""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

DIRECTORY_URL = "https://www.inmexchina.cn/zy/czqy/"
EVENT_URL = "https://www.inmexchina.cn/"
USER_AGENT = "external-data-study-inmex-directory-extractor/1.0"
FIELDS = ("exhibitor_id", "company_name", "website_url", "logo_url", "source_page", "source_position")
RETRYABLE_HTTP = {408, 429, 500, 502, 503, 504}


def clean(value: str) -> str:
    return " ".join(value.split())


def canonical_page_url(url: str) -> str:
    """Normalize the site's alternate first-page ``index.html`` route."""
    parsed = urlparse(url)
    if parsed.path.endswith("/index.html"):
        parsed = parsed._replace(path=parsed.path[: -len("index.html")])
    return parsed.geturl()


class DirectoryParser(HTMLParser):
    """Parse only official ``a.piclists > img`` cards and native pagination."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cards: list[dict[str, str]] = []
        self._card_href: str | None = None
        self.reported_total: int | None = None
        self.page_urls: set[str] = set()
        self._in_pagination = 0
        self._in_total_anchor = False
        self._total_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = dict(attrs)
        classes = set((data.get("class") or "").split())
        if tag == "a" and "piclists" in classes:
            self._card_href = data.get("href") or ""
        elif tag == "img" and self._card_href is not None:
            name = clean(data.get("alt") or "")
            logo_url = data.get("src") or ""
            if not name or not logo_url:
                raise ValueError("Official exhibitor card is missing a name or logo URL")
            self.cards.append({"company_name": name, "website_url": self._card_href, "logo_url": logo_url})
        if tag == "div" and "list-nu-fy" in classes:
            self._in_pagination += 1
        elif self._in_pagination and tag == "a":
            href = data.get("href") or ""
            if href:
                self.page_urls.add(href)
            if data.get("title") == "Total record":
                self._in_total_anchor = True

    def handle_data(self, data: str) -> None:
        if self._in_total_anchor:
            self._total_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            if self._card_href is not None:
                self._card_href = None
            self._in_total_anchor = False
        if tag == "div" and self._in_pagination:
            self._in_pagination -= 1


def parse_page(document: str, source_page: str) -> tuple[list[dict[str, str]], int, list[str]]:
    parser = DirectoryParser()
    parser.feed(document)
    if not parser.cards:
        raise ValueError("Official directory page contains no exhibitor cards")
    total_matches = re.findall(r"\b(\d+)\b", " ".join(parser._total_text))
    if len(total_matches) != 1:
        raise ValueError("Official directory page does not expose one reported total")
    reported_total = int(total_matches[0])
    if reported_total <= 0:
        raise ValueError("Official directory reported a non-positive total")
    seen: set[str] = set()
    rows: list[dict[str, str]] = []
    for position, card in enumerate(parser.cards, start=1):
        logo_url = urljoin(source_page, card["logo_url"])
        filename = Path(urlparse(logo_url).path).name
        if not filename or not re.fullmatch(r"[0-9a-f]{32}\.(?:png|jpe?g|gif|webp)", filename, re.I):
            raise ValueError(f"Card logo URL does not contain the source asset key: {logo_url!r}")
        exhibitor_id = filename.rsplit(".", 1)[0].lower()
        if exhibitor_id in seen:
            raise ValueError(f"Duplicate source asset key on page: {exhibitor_id}")
        seen.add(exhibitor_id)
        website = card["website_url"].strip()
        if website in {"", "#"}:
            website = ""
        else:
            website = urljoin(source_page, website)
        rows.append({
            "exhibitor_id": exhibitor_id,
            "company_name": card["company_name"],
            "website_url": website,
            "logo_url": logo_url,
            "source_page": source_page,
            "source_position": str(position),
        })
    pages = sorted({canonical_page_url(urljoin(source_page, href)) for href in parser.page_urls})
    return rows, reported_total, pages


def fetch(url: str, *, timeout: int = 25, retries: int = 2) -> str:
    for attempt in range(retries + 1):
        try:
            request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"})
            with urlopen(request, timeout=timeout) as response:
                if response.status != 200:
                    raise RuntimeError(f"Unexpected HTTP {response.status} for {url}")
                if urlparse(response.geturl()).hostname != "www.inmexchina.cn":
                    raise ValueError(f"Unexpected redirect outside official host: {response.geturl()}")
                payload = response.read(2_000_001)
                if len(payload) > 2_000_000:
                    raise ValueError(f"Response exceeded 2 MB bound for {url}")
                return payload.decode(response.headers.get_content_charset() or "utf-8", "replace")
        except HTTPError as exc:
            if exc.code not in RETRYABLE_HTTP or attempt == retries:
                raise RuntimeError(f"HTTP {exc.code} for {url}") from exc
        except (URLError, TimeoutError, OSError) as exc:
            if attempt == retries:
                raise RuntimeError(f"Transport failure for {url}") from exc
        time.sleep(min(2**attempt, 4))
    raise AssertionError("unreachable")


def validate(rows: list[dict[str, str]], reported_total: int, expected_pages: list[str], page_counts: dict[str, int]) -> None:
    if len(rows) != reported_total:
        raise ValueError(f"Extracted {len(rows)} cards, official directory reports {reported_total}")
    identifiers = [row["exhibitor_id"] for row in rows]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("Duplicate official source asset identifiers across pages")
    if sorted(page_counts) != expected_pages:
        raise ValueError("Fetched native pages do not equal expected pagination coverage")
    for row in rows:
        if not row["company_name"]:
            raise ValueError("Blank company name")
        if urlparse(row["logo_url"]).hostname != "www.inmexchina.cn":
            raise ValueError("Logo provenance is outside official host")
        if row["website_url"] and not row["website_url"].startswith(("http://", "https://")):
            raise ValueError("Unexpected non-web website URL")


def extract(delay: float = 1.0) -> tuple[list[dict[str, str]], dict[str, object]]:
    if delay < 0:
        raise ValueError("Delay must be non-negative")
    first_rows, reported_total, linked_pages = parse_page(fetch(DIRECTORY_URL), DIRECTORY_URL)
    native_pages = [DIRECTORY_URL] + [page for page in linked_pages if page != DIRECTORY_URL]
    if len(native_pages) != 4:
        raise ValueError(f"Expected four native pages from official paginator, got {native_pages!r}")
    rows = list(first_rows)
    page_counts = {DIRECTORY_URL: len(first_rows)}
    for page in native_pages[1:]:
        time.sleep(delay)
        page_rows, page_total, page_links = parse_page(fetch(page), page)
        if page_total != reported_total or sorted([page] + [p for p in page_links if p != page]) != native_pages:
            raise ValueError(f"Native pagination metadata changed while fetching {page}")
        rows.extend(page_rows)
        page_counts[page] = len(page_rows)
    for position, row in enumerate(rows, start=1):
        row["source_position"] = str(position)
    validate(rows, reported_total, native_pages, page_counts)
    metadata: dict[str, object] = {
        "event_name": "INMEX China 2026 (International Maritime Exhibition)",
        "event_url": EVENT_URL,
        "source_listing_url": DIRECTORY_URL,
        "access_method": "public official server-rendered directory; normal HTTPS requests only; no login, cookies, or browser state",
        "reported_total": reported_total,
        "records_extracted": len(rows),
        "unique_source_asset_ids": len({row["exhibitor_id"] for row in rows}),
        "source_identifier_note": "The directory publishes no exhibitor/profile IDs. exhibitor_id is the unique source-published logo asset key, retained solely as a stable record identifier for this snapshot.",
        "page_count": len(native_pages),
        "pages_fetched": native_pages,
        "records_by_page": page_counts,
        "request_timeout_seconds": 25,
        "retry_policy": "up to two retries for transient transport errors and HTTP 408/429/5xx",
        "inter_page_delay_seconds": delay,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    return rows, metadata


def atomic_write(path: Path, text: str, encoding: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding=encoding, newline="", dir=path.parent, delete=False) as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
        temporary = Path(handle.name)
    os.replace(temporary, path)


def write_outputs(rows: list[dict[str, str]], metadata: dict[str, object], csv_path: Path, json_path: Path) -> None:
    import io
    csv_buffer = io.StringIO(newline="")
    writer = csv.DictWriter(csv_buffer, fieldnames=FIELDS, lineterminator="\n", extrasaction="raise")
    writer.writeheader(); writer.writerows(rows)
    atomic_write(csv_path, csv_buffer.getvalue(), "utf-8-sig")
    atomic_write(json_path, json.dumps({"metadata": metadata, "records": rows}, ensure_ascii=False, indent=2) + "\n", "utf-8")


def verify_outputs(rows: list[dict[str, str]], metadata: dict[str, object], csv_path: Path, json_path: Path) -> None:
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    decoded = json.loads(json_path.read_text(encoding="utf-8"))
    json_rows = decoded["records"]
    if list(csv_rows[0]) != list(FIELDS) or csv_rows != json_rows or json_rows != rows:
        raise ValueError("CSV/JSON field order or records differ after read-back")
    validate(json_rows, int(metadata["reported_total"]), list(metadata["pages_fetched"]), {str(k): int(v) for k, v in dict(metadata["records_by_page"]).items()})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--json-output", type=Path, required=True)
    parser.add_argument("--sleep", type=float, default=1.0)
    args = parser.parse_args()
    rows, metadata = extract(args.sleep)
    write_outputs(rows, metadata, args.output, args.json_output)
    verify_outputs(rows, metadata, args.output, args.json_output)
    print(json.dumps({"records": len(rows), "reported_total": metadata["reported_total"], "pages": metadata["page_count"], "csv": str(args.output), "json": str(args.json_output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
