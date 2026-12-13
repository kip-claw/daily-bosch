#!/usr/bin/env python3
"""Guard Daily Bosch publication and reconcile the Frame's deferred display receipts."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

SITE = Path(os.environ.get("BOSCH_SITE", "."))
INDEX = Path("src/lib/newsBosch.json")
ROOT = Path(os.environ.get("BOSCH_STATE", ".")) / "bosch-runs"
PENDING = Path(os.environ.get("BOSCH_STATE", ".")) / "frame-art-pending.json"


def read(path: Path):
    """Read JSON from path and return its value, e.g. read(PENDING)."""
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, data: dict) -> None:
    """Replace a JSON receipt without partial reads, e.g. save(PENDING, result)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    os.replace(stream.name, path)


def git(*args: str) -> str:
    """Run a time-limited Git command in the site and return stdout, e.g. git('status')."""
    return subprocess.check_output(["git", *args], cwd=SITE, timeout=45, text=True).strip()


def preflight(day: str) -> str:
    """Return the safe next step for an ISO day, e.g. preflight('2026-12-12').

    Caller holds the website lock. Never conflate working files with a push.
    """
    if git("branch", "--show-current") != "main" or git("status", "--porcelain"):
        raise ValueError("site is not clean main; inspect existing changes before resuming")
    git("fetch", "--quiet", "origin", "main")
    if git("rev-list", "--count", "origin/main..HEAD") != "0":
        raise ValueError("unpublished local commits; inspect and finish push before resuming")
    if git("rev-parse", "HEAD") != git("rev-parse", "origin/main"):
        git("merge", "--ff-only", "--quiet", "origin/main")
    entries = read(SITE / INDEX)
    if not isinstance(entries, list) or not all(
        isinstance(row, dict) and row.get("date") for row in entries
    ):
        raise ValueError("invalid site index")
    if os.getenv("BOSCH_FORCE_REPUBLISH") == "1":
        return "generate"
    if any(row["date"] == day for row in entries):
        expected = f"static/images/news-bosch/{day.replace('-', '/')}.webp"
        git("cat-file", "-e", f"origin/main:{expected}")
        return "published"
    for run in sorted(ROOT.glob(f"{day}-*"), reverse=True):
        if not re.fullmatch(r"\d{4}-\d\d-\d\d-\d{6}", run.name):
            continue
        if (run / "publish-ready.json").is_file() and (run / "image.png").is_file():
            return run.name
        if (run / "image.png").is_file() and (run / "manifest.json").is_file():
            raise ValueError(f"preserved edition {run.name} needs review before regeneration")
    return "generate"


def current_run() -> Path:
    """Match the latest committed site entry to a local manifest, e.g. current_run()."""
    entry = max(json.loads(git("show", f"origin/main:{INDEX}")), key=lambda row: row["date"])
    for run in sorted(ROOT.glob(f"{entry['date']}-*"), reverse=True):
        path = run / "manifest.json"
        if path.is_file() and read(path)["generatedAt"] == entry["generatedAt"]:
            return run
    raise ValueError("no matching run for latest published edition")


def pending(expected: str | None = None) -> str:
    """Return a verified queue ID or reconcile a success, e.g. pending('MY_F1234')."""
    ticket = read(PENDING)
    content_id = ticket.get("contentId", "")
    if ticket.get("status") != "uploaded-pending-display" or not re.fullmatch(
        r"[A-Za-z0-9_-]+", content_id
    ):
        raise ValueError("invalid pending receipt")
    if expected is not None and expected != content_id:
        raise ValueError("pending ID changed; retaining queue")
    run = current_run()
    path = run / "manifest.json"
    manifest = read(path)
    display = manifest.get("frameArt", {}).get("display", {})
    for filename in ("frame-art.json", "frame-art-fallback.json"):
        receipt = run / filename
        if not receipt.exists():
            continue
        result = read(receipt)
        if result.get("contentId") != content_id:
            continue
        if display.get("contentId") != content_id:
            raise ValueError("manifest does not confirm pending ID")
        if result["status"] == "displayed":
            expected = content_id  # Finish a previously interrupted receipt update.
        elif (
            result["status"] != "uploaded-pending-display"
            or display.get("status") != result["status"]
        ):
            raise ValueError("mismatched display state")
        if expected is None:
            return content_id
        result.update(
            status="displayed",
            displayedAt=result.get("displayedAt") or datetime.now(UTC).isoformat(),
        )
        result.pop("error", None)
        save(receipt, result)
        label = "displayed color fallback" if "fallback" in filename else "displayed"
        manifest["frameArt"].update(status=label, display=result)
        save(path, manifest)
        if read(PENDING) == ticket:
            PENDING.unlink()
        return ""
    if expected is None and re.fullmatch(r"\d{4}-\d\d-\d\d-\d{6}", run.name):
        for old in ROOT.glob("????-??-??-??????/frame-art*.json"):
            if old.parent.name[:10] >= run.name[:10] or old.name not in (
                "frame-art.json",
                "frame-art-fallback.json",
            ):
                continue
            if read(old).get("contentId") == content_id and read(PENDING) == ticket:
                with NamedTemporaryFile(
                    dir=PENDING.parent,
                    prefix=f"superseded-{old.parent.name}-",
                    suffix=".json",
                    delete=False,
                ) as archived:
                    os.replace(PENDING, archived.name)
                print(
                    f"Archived superseded Frame queue from {old.parent.name}",
                    file=sys.stderr,
                )
                return ""
    raise ValueError("pending ID is not the latest published edition; refusing stale display")


def main() -> None:
    """Run a guard or receipt update, e.g. `state.py pending`."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preflight", "pending", "confirm", "current"])
    parser.add_argument("value", nargs="?")
    args = parser.parse_args()
    if args.action == "preflight":
        if not args.value or not re.fullmatch(r"\d{4}-\d\d-\d\d", args.value):
            parser.error("expected ISO date")
        print(preflight(args.value))
    elif args.action == "current":
        print(current_run())
    elif args.action == "confirm":
        if not args.value:
            parser.error("expected uploaded content ID")
        pending(args.value)
    else:
        print(pending())


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        KeyError,
        OSError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(f"Bosch state: {exc}")
