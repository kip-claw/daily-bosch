#!/usr/bin/env python3
"""Validate today's Bosch theme artifacts and format them for delivery."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


def load(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--date", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    manifest = load(args.run_dir / "manifest.json")
    chartbeat = load(args.run_dir / "chartbeat.json")
    themes = load(args.run_dir / "themes.json")

    generated = manifest.get("generatedAt", "")
    retrieved = chartbeat.get("retrievedAt", "")
    zone = ZoneInfo(os.environ.get("BOSCH_ZONE", "UTC"))
    if any(
        datetime.fromisoformat(value).astimezone(zone).date().isoformat() != args.date
        for value in (generated, retrieved)
    ):
        raise SystemExit("theme artifacts are not from the requested date")
    if manifest.get("themes") != themes:
        raise SystemExit("manifest themes do not match themes.json")
    stories = {story.get("rank") for story in chartbeat.get("stories", [])}
    if not stories:
        raise SystemExit("chartbeat snapshot has no ranked stories")

    lines = [f"Themes (Chartbeat snapshot {retrieved.replace('T', ' ', 1).replace('Z', ' UTC')}):"]
    for theme in themes:
        name = theme.get("name")
        interpretation = theme.get("interpretation")
        ranks = theme.get("storyRanks")
        if not name or not interpretation or not isinstance(ranks, list) or not ranks:
            raise SystemExit("theme is missing a name, interpretation, or storyRanks")
        if any(rank not in stories for rank in ranks):
            raise SystemExit(f"theme {name!r} cites a missing Chartbeat story rank")
        lines.append(f"- {name}: {interpretation}")

    args.output.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {args.output} ({len(themes)} themes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
