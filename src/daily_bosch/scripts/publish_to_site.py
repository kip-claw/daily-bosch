#!/usr/bin/env python3
"""Publish an approved Daily Bosch run to the target site."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

from PIL import Image, ImageOps

EINK_SIZE = (800, 480)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def run(command: list[str], cwd: Path) -> None:
    label = (
        " ".join(command[:3]) if command[0] == "npm" else Path(command[0]).name + " " + command[1]
    )
    started = time.monotonic()
    print(f"publish: starting {label}", flush=True)
    try:
        subprocess.run(command, cwd=cwd, check=True, timeout=240)
    finally:
        print(f"publish: {label} elapsed={time.monotonic() - started:.1f}s", flush=True)


def update_latest_image(destination: Path, latest_image: Path) -> None:
    """Refresh the unlinked, stable image alias from a dated edition."""
    latest_image.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(destination, latest_image)


def render_preview(source: Path, destination: Path) -> None:
    """Encode a separate gallery WebP from the validated original, without cropping.

    Args:
        source: Run PNG, for example image.png.
        destination: Dated preview path, for example previews/2026-12-12.webp.

    Returns:
        None. The original is read only.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as original:
        preview = original.convert("RGB")
        preview.thumbnail((760, 760), Image.Resampling.LANCZOS)
        preview.save(destination, "WEBP", quality=79, method=3)
    with Image.open(destination) as encoded:
        encoded.load()
        if encoded.format != "WEBP" or encoded.size != preview.size:
            raise ValueError("Gallery preview failed validation")


def render_eink_image(source: Path, destination: Path) -> None:
    """Create a high-contrast, dithered 800×480 image for an e-ink display.

    This is a derivative of the completed Daily Bosch artwork, not a second
    image-model generation. ``ImageOps.fit`` produces the landscape TRMNL
    frame exactly; Floyd-Steinberg dithering keeps fine details readable on a
    monochrome e-ink panel.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as image:
        grayscale = image.convert("L")
        fitted = ImageOps.fit(
            grayscale,
            EINK_SIZE,
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )
        contrasted = ImageOps.autocontrast(fitted, cutoff=1)
        dithered = contrasted.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
        dithered.save(destination, "PNG", optimize=True)


def assert_publish_preconditions(repo: Path) -> None:
    """Refuse to publish unless target is on a clean ``main``.

    Guards unattended auto-publish: if the checkout is on another branch or
    already has staged changes, abort before mutating anything so a publish
    commit never sweeps in unrelated work. Raises ``ValueError`` on violation,
    which the top-level handler turns into a clean non-zero exit.
    """
    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if branch != "main":
        raise ValueError(f"repo is on branch '{branch}', expected 'main'")
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=repo, check=False).returncode:
        raise ValueError("repo has staged changes; refusing to publish")


def push_with_retry(repo: Path, attempts: int = 4) -> None:
    """Rebase onto origin/main and push, retrying transient failures.

    A concurrent push produces a non-fast-forward; re-pulling with rebase and
    pushing again resolves it. Network blips are retried with linear backoff.
    The commit is already made locally, so a failed attempt is safe to retry.
    """
    last_error: subprocess.CalledProcessError | None = None
    for attempt in range(1, attempts + 1):
        try:
            run(["git", "pull", "--rebase", "origin", "main"], repo)
            run(["git", "push", "origin", "main"], repo)
            return
        except subprocess.CalledProcessError as exc:
            if subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, timeout=30):
                raise  # Leave conflicts and unexpected edits for manual review.
            last_error = exc
            if attempt < attempts:
                time.sleep(attempt * 5)
    assert last_error is not None
    raise last_error


def display_date(value: str) -> str:
    parsed = date.fromisoformat(value)
    return parsed.strftime("%B %-d, %Y")


def build_entry(run_dir: Path, image_url: str, run_date: str, image_model: str) -> dict:
    source = read_json(run_dir / "chartbeat.json")
    themes = read_json(run_dir / "themes.json")
    manifest = read_json(run_dir / "manifest.json")
    direction = manifest.get("creativeDirection")
    if not direction:
        direction_path = run_dir / "direction.json"
        if direction_path.exists():
            direction = read_json(direction_path)
    if not direction:
        raise ValueError("Run is missing creative direction metadata")

    stories = [
        {
            "title": story["title"],
            "url": story["url"],
        }
        for story in source["stories"]
    ]
    shown_date = display_date(run_date)
    skill_name = os.environ.get("BOSCH_SKILL_NAME", "daily-bosch")
    return {
        "date": run_date,
        "displayDate": shown_date,
        "image": image_url,
        "alt": (run_dir / "alt.txt").read_text(encoding="utf-8").strip(),
        "disclosure": (f"Generated with AI using {image_model} and the {skill_name} skill."),
        "aiModel": image_model,
        "skill": skill_name,
        "generatedAt": manifest["generatedAt"],
        "sourceRetrievedAt": source["retrievedAt"],
        "themes": themes,
        "stories": stories,
        "creativeDirection": {
            key: direction[key]
            for key in (
                "characters",
                "symbolFamilies",
                "composition",
                "atmosphere",
                "palette",
                "scale",
                "narrativeMotion",
            )
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--date")
    parser.add_argument("--model")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()

    run_dir = args.run_dir.resolve()
    repo = args.repo.resolve()
    image_path = run_dir / "image.png"
    index_path = repo / "src/lib/newsBosch.json"
    prettier = repo / "node_modules/.bin/prettier"

    required = [
        image_path,
        run_dir / "chartbeat.json",
        run_dir / "themes.json",
        run_dir / "manifest.json",
        run_dir / "alt.txt",
        run_dir / "caption.md",
        index_path,
        prettier,
    ]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        print("Missing required files: " + ", ".join(missing), file=sys.stderr)
        return 1

    if args.publish:
        assert_publish_preconditions(repo)

    source = read_json(run_dir / "chartbeat.json")
    run_date = args.date or source["retrievedAt"][:10]
    date.fromisoformat(run_date)
    year, month, day = run_date.split("-")
    relative_image = Path("static/images/news-bosch") / year / month / f"{day}.webp"
    destination = repo / relative_image
    latest_image = repo / "static/images/news-bosch/latest.webp"
    relative_eink_image = Path("static/images/news-bosch/eink") / year / month / f"{day}.png"
    eink_destination = repo / relative_eink_image
    latest_eink_image = repo / "static/images/news-bosch/eink/latest.png"
    preview = repo / "static/images/news-bosch/previews" / f"{run_date}.webp"
    assets = (destination, latest_image, preview, eink_destination, latest_eink_image, index_path)
    paths = [str(path.relative_to(repo)) for path in assets]
    if args.publish:
        dirty = subprocess.check_output(
            ["git", "status", "--porcelain", "--", *paths], cwd=repo, text=True, timeout=30
        )
        if dirty:
            raise ValueError("Uncommitted Bosch files: inspect before resuming publication")
    destination.parent.mkdir(parents=True, exist_ok=True)
    render_preview(image_path, preview)
    with Image.open(image_path) as image:
        image = image.convert("RGB")
        image.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
        image.save(destination, "WEBP", quality=88, method=6)
    update_latest_image(destination, latest_image)
    render_eink_image(image_path, eink_destination)
    update_latest_image(eink_destination, latest_eink_image)
    print(f"Gallery preview: {preview.name} ({preview.stat().st_size} bytes)", flush=True)

    manifest = read_json(run_dir / "manifest.json")
    image_model = (
        args.model
        or manifest.get("imageModel")
        or manifest.get("imageProvider")
        or "unknown image model"
    )
    entry = build_entry(
        run_dir,
        "/" + str(relative_image.relative_to("static")),
        run_date,
        image_model,
    )
    entries = read_json(index_path)
    entries = [existing for existing in entries if existing.get("date") != run_date]
    entries.append(entry)
    entries.sort(key=lambda item: item["date"], reverse=True)
    index_path.write_text(json.dumps(entries, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")

    run([str(prettier), "--write", "src/lib/newsBosch.json"], repo)
    run(["npm", "run", "lint"], repo)
    run(["npm", "run", "check"], repo)
    run(["npm", "run", "build"], repo)

    if args.publish:
        assert_publish_preconditions(repo)
        run(["git", "add", "-f", "--", *paths], repo)
        staged = subprocess.check_output(
            ["git", "diff", "--cached", "--name-only"], cwd=repo, text=True, timeout=30
        ).splitlines()
        if set(staged) - set(paths):
            raise ValueError("Unexpected staged paths; stopped before commit")
        if staged:
            run(
                [
                    "git",
                    "commit",
                    "-m",
                    f"Publish Daily Bosch edition for {run_date}",
                ],
                repo,
            )
            push_with_retry(repo)
        # Do not treat an unchanged or merely local edition as a successful push.
        run(["git", "merge-base", "--is-ancestor", "HEAD", "origin/main"], repo)
        run(["git", "cat-file", "-e", f"origin/main:{preview.relative_to(repo)}"], repo)

    print(
        json.dumps(
            {
                "date": run_date,
                "image": str(destination),
                "preview": str(preview),
                "previewBytes": preview.stat().st_size,
                "latestImage": str(latest_image),
                "einkImage": str(eink_destination),
                "latestEinkImage": str(latest_eink_image),
                "index": str(index_path),
                "published": args.publish,
            }
        )
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Publish failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
