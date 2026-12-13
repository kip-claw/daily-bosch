#!/usr/bin/env python3
"""Capture a timestamped Chartbeat top-story snapshot."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib import parse, request

DEFAULT_HOST = os.environ.get("BOSCH_HOST", "example.invalid")


def normalize_url(value: str, host: str) -> str:
    value = value.strip()
    if value.startswith(("http://", "https://")):
        return value
    if value.startswith("//"):
        return f"https:{value}"
    if value.startswith(f"{host}/"):
        return f"https://{value}"
    if value.startswith("/"):
        return f"https://{host}{value}"
    return f"https://{host}/{value.lstrip('/')}"


def fetch_pages(api_key: str, host: str, limit: int) -> list[dict[str, Any]]:
    query = parse.urlencode({"apikey": api_key, "host": host, "limit": max(limit + 10, 20)})
    url = f"https://api.chartbeat.com/live/toppages/v3/?{query}"
    req = request.Request(url, headers={"User-Agent": "daily-bosch/1.0"})
    with request.urlopen(req, timeout=45) as response:
        payload = json.load(response)
    pages = payload.get("pages", [])
    stories = [page for page in pages if page.get("stats", {}).get("article", 0) > 0]
    return stories[:limit]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    if args.limit < 5:
        parser.error("--limit must be at least 5")

    from daily_bosch.config import secret

    api_key = secret("CHARTBEAT_API_KEY")
    if not api_key:
        print("CHARTBEAT_API_KEY is missing", file=sys.stderr)
        return 2

    from time import sleep
    from urllib.error import HTTPError, URLError

    for attempt in (1, 2, 3):
        try:
            pages = fetch_pages(api_key, args.host, args.limit)
            break
        except (URLError, OSError, ValueError) as exc:
            # Avoid printing the request URL: it contains the Chartbeat key.
            transient = isinstance(exc, OSError)
            if isinstance(exc, HTTPError):
                transient = exc.code in (408, 500, 502, 503, 504)
            reason = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            print(f"Chartbeat attempt {attempt}: {reason}", file=sys.stderr)
            if not transient or attempt == 3:
                return 1
            sleep(5 * attempt)

    if len(pages) < 5:
        print(f"Chartbeat returned only {len(pages)} suitable stories", file=sys.stderr)
        return 1

    retrieved_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    stories = []
    for rank, page in enumerate(pages, start=1):
        stories.append(
            {
                "rank": rank,
                "readers": int(page.get("stats", {}).get("people", 0) or 0),
                "title": page.get("title") or "(untitled)",
                "url": normalize_url(page.get("path", ""), args.host),
                "authors": page.get("authors", []),
                "sections": page.get("sections", []),
            }
        )

    output = {
        "schemaVersion": 1,
        "source": "Chartbeat live toppages v3",
        "host": args.host,
        "retrievedAt": retrieved_at,
        "metric": "concurrent readers",
        "stories": stories,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "stories": len(stories)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
