#!/usr/bin/env python3
"""Return the latest verified, published Daily Bosch report for a date.

This read-only interface is intended for the daily_bosch_report
capability. It trusts neither chat history nor copied theme summaries: the
manifest, themes, Chartbeat snapshot, preview, and published site index must
agree before a report is returned.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.environ.get("BOSCH_ZONE", "UTC"))
RUNS_ROOT = Path(os.environ["BOSCH_STATE"]) / "bosch-runs"
SITE_REPO = Path(os.environ["BOSCH_SITE"])
SITE_INDEX = SITE_REPO / "src/lib/newsBosch.json"


class ReportUnavailable(Exception):
    pass


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReportUnavailable(f"Could not read valid {path.name}.") from exc


def parse_timestamp(value: Any, label: str) -> datetime:
    if not isinstance(value, str):
        raise ReportUnavailable(f"The run has no valid {label} timestamp.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ReportUnavailable(f"The run has no valid {label} timestamp.") from exc
    if parsed.tzinfo is None:
        raise ReportUnavailable(f"The run's {label} timestamp has no timezone.")
    return parsed


def verified_themes(manifest: dict[str, Any], snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    themes = manifest.get("themes")
    stories = snapshot.get("stories")
    if not isinstance(themes, list) or not themes:
        raise ReportUnavailable("The run has no themes in its manifest.")
    if not isinstance(stories, list) or not stories:
        raise ReportUnavailable("The run has no Chartbeat stories.")

    by_rank: dict[int, dict[str, Any]] = {}
    for story in stories:
        if not isinstance(story, dict) or type(story.get("rank")) is not int:
            raise ReportUnavailable("The Chartbeat snapshot has an invalid story rank.")
        rank = story["rank"]
        if rank in by_rank:
            raise ReportUnavailable("The Chartbeat snapshot repeats a story rank.")
        by_rank[rank] = story

    result: list[dict[str, Any]] = []
    names: set[str] = set()
    for theme in themes:
        if not isinstance(theme, dict):
            raise ReportUnavailable("The manifest contains an invalid theme.")
        name = theme.get("name")
        interpretation = theme.get("interpretation")
        ranks = theme.get("storyRanks")
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ReportUnavailable("A theme name is missing or repeated.")
        names.add(name)
        if not isinstance(interpretation, str) or not interpretation.strip():
            raise ReportUnavailable(f"Theme {name!r} has no interpretation.")
        if not isinstance(ranks, list) or not ranks or any(type(rank) is not int for rank in ranks):
            raise ReportUnavailable(f"Theme {name!r} has invalid story ranks.")
        if len(set(ranks)) != len(ranks) or not set(ranks).issubset(by_rank):
            raise ReportUnavailable(f"Theme {name!r} cites unknown or repeated story ranks.")

        cited_stories = []
        for rank in ranks:
            story = by_rank[rank]
            title = story.get("title")
            url = story.get("url")
            if not isinstance(title, str) or not isinstance(url, str):
                raise ReportUnavailable(f"Chartbeat story rank {rank} lacks a title or URL.")
            cited_stories.append(
                {
                    "rank": rank,
                    "title": title,
                    "url": url,
                    "readers": story.get("readers"),
                }
            )
        result.append(
            {
                "name": name,
                "interpretation": interpretation,
                "storyRanks": ranks,
                "sourceStories": cited_stories,
            }
        )
    return result


def verify_run(run_dir: Path, target_date: date, published_index: list[Any]) -> dict[str, Any]:
    manifest_path = run_dir / "manifest.json"
    preview_path = run_dir / "preview.md"
    themes_path = run_dir / "themes.json"
    metadata_path = run_dir / "themes-meta.json"
    snapshot_path = run_dir / "chartbeat.json"
    required = (manifest_path, preview_path, themes_path, metadata_path, snapshot_path)
    if any(not path.is_file() for path in required):
        raise ReportUnavailable("The run is missing a required provenance artifact.")

    manifest = read_json(manifest_path)
    snapshot = read_json(snapshot_path)
    themes_file = read_json(themes_path)
    theme_meta = read_json(metadata_path)
    if not all(isinstance(item, dict) for item in (manifest, snapshot, theme_meta)):
        raise ReportUnavailable("The run contains invalid provenance data.")
    if manifest.get("schemaVersion") != 1:
        raise ReportUnavailable("The manifest schema is not supported.")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict) or artifacts.get("preview") != "preview.md":
        raise ReportUnavailable("The manifest does not identify the expected preview artifact.")
    if manifest.get("themeSource") != "model" or theme_meta.get("themeSource") != "model":
        raise ReportUnavailable("The theme source is not a verified model result.")
    if manifest.get("themes") != themes_file:
        raise ReportUnavailable("Manifest themes do not match themes.json.")

    if run_dir.name[:10] != target_date.isoformat():
        raise ReportUnavailable("The run directory date does not match the requested date.")
    generated_at = parse_timestamp(manifest.get("generatedAt"), "generated")
    snapshot_at = parse_timestamp(snapshot.get("retrievedAt"), "Chartbeat retrieval")
    manifest_snapshot_at = parse_timestamp(manifest.get("sourceRetrievedAt"), "manifest source")
    if generated_at.astimezone(TZ).date() != target_date:
        raise ReportUnavailable("The manifest was generated on a different local date.")
    if snapshot_at.astimezone(TZ).date() != target_date:
        raise ReportUnavailable("The Chartbeat snapshot is from a different local date.")
    if manifest_snapshot_at != snapshot_at:
        raise ReportUnavailable("The manifest and Chartbeat snapshot timestamps disagree.")
    if manifest.get("sourceSnapshot") != "chartbeat.json":
        raise ReportUnavailable("The manifest does not identify its Chartbeat source snapshot.")
    if manifest.get("storyCount") != len(snapshot.get("stories", [])):
        raise ReportUnavailable("The manifest story count does not match Chartbeat.")

    themes = verified_themes(manifest, snapshot)
    try:
        preview = preview_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReportUnavailable("Could not read the run preview.") from exc
    snapshot_text = snapshot_at.isoformat().replace("+00:00", "Z")
    if snapshot_text not in preview:
        raise ReportUnavailable("The preview does not cite the manifest's Chartbeat snapshot.")
    for theme in themes:
        rendered = f"**{theme['name']}**: {theme['interpretation']}"
        if rendered not in preview:
            raise ReportUnavailable(f"The preview does not match theme {theme['name']!r}.")

    published = next(
        (
            entry
            for entry in published_index
            if isinstance(entry, dict) and entry.get("date") == target_date.isoformat()
        ),
        None,
    )
    if published is None:
        raise ReportUnavailable("No published site-index entry exists for this date.")
    if published.get("generatedAt") != manifest.get("generatedAt"):
        raise ReportUnavailable("The published entry does not match this run's manifest.")
    if published.get("sourceRetrievedAt") != manifest.get("sourceRetrievedAt"):
        raise ReportUnavailable("The published entry cites a different Chartbeat snapshot.")
    if published.get("themes") != manifest.get("themes"):
        raise ReportUnavailable("The published entry's themes do not match the verified manifest.")

    image_rel = published.get("image")
    if not isinstance(image_rel, str) or not image_rel.startswith("/images/news-bosch/"):
        raise ReportUnavailable("The published entry has no valid artwork path.")
    image_path = SITE_REPO / "static" / image_rel.lstrip("/")
    if not image_path.is_file():
        raise ReportUnavailable("The published artwork file is missing from the site repository.")
    try:
        tracked = subprocess.run(
            [
                "git",
                "-C",
                str(SITE_REPO),
                "ls-files",
                "--error-unmatch",
                str(image_path.relative_to(SITE_REPO)),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ReportUnavailable("Could not verify that the published artwork is tracked.") from exc
    if tracked.returncode != 0:
        raise ReportUnavailable("The artwork exists locally but is not tracked as published.")
    try:
        clean = subprocess.run(
            [
                "git",
                "-C",
                str(SITE_REPO),
                "diff",
                "--quiet",
                "HEAD",
                "--",
                "src/lib/newsBosch.json",
                str(image_path.relative_to(SITE_REPO)),
            ],
            check=False,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ReportUnavailable(
            "Could not verify the published site files against Git HEAD."
        ) from exc
    if clean.returncode != 0:
        raise ReportUnavailable(
            "The site index or artwork differs from the committed published version."
        )

    return {
        "capability": "daily_bosch_report",
        "owner": os.environ.get("BOSCH_OWNER", "local"),
        "status": "completed",
        "date": target_date.isoformat(),
        "source": {
            "name": os.environ.get("BOSCH_SOURCE", "news") + " Chartbeat snapshot",
            "retrievedAt": snapshot_text,
            "metric": snapshot.get("metric"),
            "storyCount": len(snapshot["stories"]),
        },
        "themeSource": manifest.get("themeSource"),
        "themeModel": manifest.get("themeModel"),
        "publishedUrl": f"{os.environ['BOSCH_URL']}/{target_date:%Y/%m/%d}",
        "themes": themes,
    }


def render_text(report: dict[str, Any]) -> str:
    lines = [
        f"Daily Bosch themes for {report['date']} (Chartbeat snapshot {report['source']['retrievedAt']})",
        f"Source: {report['publishedUrl']}",
    ]
    for theme in report["themes"]:
        lines.append(f"\n- {theme['name']}: {theme['interpretation']}")
        for story in theme["sourceStories"]:
            readers = (
                f" ({story['readers']} readers)" if isinstance(story.get("readers"), int) else ""
            )
            lines.append(f"  - Rank {story['rank']}: {story['title']}{readers} — {story['url']}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--date", help="edition date YYYY-MM-DD; defaults to today's configured local time date"
    )
    parser.add_argument("--format", choices=("json", "text"), default="json")
    args = parser.parse_args()

    try:
        target_date = date.fromisoformat(args.date) if args.date else datetime.now(TZ).date()
        index = read_json(SITE_INDEX)
        if not isinstance(index, list):
            raise ReportUnavailable("The published site index has an invalid shape.")
        with TemporaryDirectory(prefix="bosch-report-") as scratch:
            root = RUNS_ROOT
            if (
                not any(root.glob(f"{target_date.isoformat()}-*"))
                and target_date < datetime.now(TZ).date()
                and os.environ.get("BOSCH_TRANSFER")
            ):
                root = Path(scratch)
                try:
                    subprocess.run(
                        [
                            os.environ.get("BOSCH_TRANSFER", ""),
                            "pull",
                            f"{os.environ.get('BOSCH_ARCHIVE', 'daily-bosch')}/{target_date.isoformat()}-*",
                            scratch + "/",
                        ],
                        env={**os.environ, "NAS_PULL_EXCLUDE": "*.png"},
                        capture_output=True,
                        timeout=60,
                        check=True,
                    )
                except (OSError, subprocess.SubprocessError) as exc:
                    raise ReportUnavailable(
                        "NAS archive unavailable or no archived run for that date."
                    ) from exc
            candidates = sorted(
                (path for path in root.glob(f"{target_date.isoformat()}-*") if path.is_dir()),
                key=lambda path: path.name,
                reverse=True,
            )
            if not candidates:
                raise ReportUnavailable(f"No Daily Bosch run exists for {target_date.isoformat()}.")

            failures: list[str] = []
            for run_dir in candidates:
                try:
                    report = verify_run(run_dir, target_date, index)
                except ReportUnavailable as exc:
                    failures.append(str(exc))
                    continue
                if args.format == "text":
                    print(render_text(report))
                else:
                    print(json.dumps(report, ensure_ascii=False, indent=2))
                return 0

            raise ReportUnavailable(
                failures[0] if failures else "No complete published run passed verification."
            )
    except (ValueError, ReportUnavailable) as exc:
        unavailable = {
            "capability": "daily_bosch_report",
            "owner": os.environ.get("BOSCH_OWNER", "local"),
            "status": "unavailable",
            "date": args.date or datetime.now(TZ).date().isoformat(),
            "reason": str(exc),
        }
        if args.format == "json":
            print(json.dumps(unavailable, ensure_ascii=False, indent=2))
        else:
            print(
                f"Daily Bosch report unavailable for {unavailable['date']}: {unavailable['reason']}"
            )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
