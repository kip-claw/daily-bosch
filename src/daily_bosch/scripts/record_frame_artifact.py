#!/usr/bin/env python3
"""Attach the private Frame stage's recorded result to a Bosch manifest."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--status", required=True)
    args = parser.parse_args()
    manifest_path = args.run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    frame = {"status": args.status}
    display = "frame-art.json"
    fallback = args.run_dir / "frame-art-fallback.json"
    if fallback.exists() and (
        not (args.run_dir / display).exists() or json.loads(fallback.read_text()).get("contentId")
    ):
        display = fallback.name
    if "HTTP 429" in args.status:
        frame["editError"] = "HTTP 429"
    for filename, key in (("frame-vellum.json", "vellum"), (display, "display")):
        path = args.run_dir / filename
        if path.exists():
            frame[key] = json.loads(path.read_text(encoding="utf-8"))
    if display == "frame-art-fallback.json" and "display" in frame:
        frame["rendition"] = "color fallback"
    manifest["frameArt"] = frame
    temporary = manifest_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    temporary.replace(manifest_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
