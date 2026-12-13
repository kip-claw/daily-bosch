#!/usr/bin/env python3
"""Copy private Daily Bosch runs to the NAS and verify before releasing local files."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

STATE = Path(os.environ["BOSCH_STATE"])
ROOT = STATE / "bosch-runs"
QUEUE = STATE / "frame-art-pending.json"
NAS = os.environ.get("BOSCH_TRANSFER", "")
ARCHIVE = os.environ.get("BOSCH_ARCHIVE", "daily-bosch")
RUN = re.compile(r"\d{4}-\d\d-\d\d-\d{6}")


def transfer(*args: str) -> str:
    """Run a checked NAS operation and return its output, e.g. transfer('status')."""
    return subprocess.check_output([NAS, *args], text=True, timeout=240)


def snapshot(run: Path) -> dict[str, str]:
    """Return SHA-256 hashes for one flat run, e.g. snapshot(ROOT / name)."""
    if run.is_symlink() or not run.is_dir():
        raise ValueError(f"not an ordinary directory: {run}")
    hashes = {}
    for file in run.iterdir():
        if file.is_symlink() or not file.is_file():
            raise ValueError(f"unexpected artifact: {file}")
        with file.open("rb") as stream:
            hashes[file.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def save_motifs(runs: list[Path]) -> None:
    """Keep only seven sets of motifs for offline direction, e.g. save_motifs(runs)."""
    path = ROOT / ".recent-motifs.json"
    history = json.loads(path.read_text()) if path.exists() else {}
    for run in runs:
        manifest = run / "manifest.json"
        if manifest.is_file():
            history[run.name] = json.loads(manifest.read_text()).get("motifsUsed", [])
    recent = {name: history[name] for name in sorted(history, reverse=True)[:7]}
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(recent) + "\n")
    temp.replace(path)


def archive(dry: bool) -> None:
    """Sync all runs under the caller's generation lock, e.g. archive(False)."""
    today = datetime.now(ZoneInfo(os.environ.get("BOSCH_ZONE", "UTC"))).date().isoformat()
    runs = sorted(path for path in ROOT.iterdir() if RUN.fullmatch(path.name))
    pending = None
    if QUEUE.exists():
        pending = json.loads(QUEUE.read_text())["contentId"]
        if not pending:
            raise ValueError("empty pending ID")
    hashes = {run: snapshot(run) for run in runs}
    keep = {run for run in runs if run.name[:10] >= today}
    if pending:
        matches = {
            run
            for run in runs
            for name in ("frame-art.json", "frame-art-fallback.json")
            if name in hashes[run]
            and json.loads((run / name).read_text()).get("contentId") == pending
        }
        if len(matches) != 1:
            raise ValueError("cannot uniquely locate pending display; keeping local copies")
        keep.update(matches)
    print(f"runs={len(runs)} keep={len(keep)} archive={ARCHIVE} dry_run={dry}", flush=True)
    if dry or not runs:
        return
    if not any(
        line.split()[-1] == os.environ["BOSCH_MOUNT"]
        for line in transfer("status").splitlines()
        if line.split()
    ):
        raise RuntimeError("primary NAS disk is not mounted")
    with TemporaryDirectory(dir=STATE, prefix=".bosch-send-") as temp:
        # Stage hard links so only these timestamped directories can be copied.
        stage = Path(temp)
        for run in runs:
            (stage / run.name).mkdir(mode=0o700)
            for name in hashes[run]:
                os.link(run / name, stage / run.name / name)
        transfer("push", str(stage) + "/", ARCHIVE + "/")
    for run in runs:
        with TemporaryDirectory(dir=STATE, prefix=".bosch-read-") as temp:
            transfer("pull", f"{ARCHIVE}/{run.name}/", temp + "/")
            if snapshot(Path(temp)) != hashes[run]:
                raise RuntimeError(f"NAS readback mismatch: {run.name}")
    if any(snapshot(run) != hashes[run] for run in runs):
        raise RuntimeError("source changed during transfer")
    save_motifs(runs)
    released = 0
    for run in runs:
        if run in keep:
            continue
        for name in hashes[run]:
            file = run / name
            released += file.stat().st_size
            file.unlink()
        run.rmdir()
    print(
        f"verified={len(runs)} files={sum(map(len, hashes.values()))} retired={len(runs) - len(keep)} released_bytes={released}",
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    try:
        archive(parser.parse_args().dry_run)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(f"Bosch archive failed: {exc}")
