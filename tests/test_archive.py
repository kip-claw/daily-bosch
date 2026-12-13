"""Offline tests of copy, readback, retention and pending recovery."""

import json
import runpy
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from daily_bosch.config import SCRIPTS


@pytest.mark.parametrize("failure", ["unavailable", "unmounted", "bad-readback", "changed", "none"])
def test_retention(tmp_path, monkeypatch, failure):
    """No old artifacts may disappear until a complete verified transfer succeeds."""
    root = tmp_path / "bosch-runs"
    remote = tmp_path / "storage"
    today = datetime.now(UTC).date()
    old = root / f"{today - timedelta(days=1)}-030000"
    current = root / f"{today}-030000"
    for run in (old, current):
        run.mkdir(parents=True)
        (run / "image.png").write_bytes(b"original")
        (run / "manifest.json").write_text(json.dumps({"motifsUsed": [run.name]}))
    monkeypatch.setenv("BOSCH_STATE", str(tmp_path))
    monkeypatch.setenv("BOSCH_MOUNT", str(remote))
    monkeypatch.setenv("BOSCH_ZONE", "UTC")
    archive = runpy.run_path(str(SCRIPTS / "archive.py"))["archive"]

    def transfer(action, *args):
        """Emulate the external transfer interface in two disposable directories."""
        if failure == "unavailable":
            raise OSError("offline")
        if action == "status":
            return "disk /" if failure == "unmounted" else f"disk {remote}"
        if action == "push":
            shutil.copytree(args[0], remote, dirs_exist_ok=True)
        if action == "pull":
            shutil.copytree(remote / Path(args[0]).name, args[1], dirs_exist_ok=True)
            if failure == "bad-readback":
                (Path(args[1]) / "image.png").write_bytes(b"invalid")
            if failure == "changed":
                (current / "image.png").write_bytes(b"changed")
        return ""

    monkeypatch.setitem(archive.__globals__, "transfer", transfer)
    archive(True)
    assert not remote.exists()
    if failure != "none":
        with pytest.raises((OSError, RuntimeError)):
            archive(False)
        assert (old / "image.png").read_bytes() == b"original"
        return
    ticket = tmp_path / "frame-art-pending.json"
    ticket.write_text('{"contentId":"TEST"}')
    (old / "frame-art.json").write_bytes(ticket.read_bytes())
    archive(False)
    assert old.exists()
    ticket.unlink()
    archive(False)
    assert not old.exists()
    assert current.exists()
    archive(False)
    assert (remote / old.name / "image.png").read_bytes() == b"original"
    assert len(json.loads((root / ".recent-motifs.json").read_text())) == 2
