"""Offline checks for the Daily Bosch image, theme, and display paths."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from PIL import Image

SCRIPTS = Path(__file__).parents[1] / "src/daily_bosch/scripts"


def load(name):
    """Load a local helper by name for tests, e.g. load('derive_themes')."""
    path = SCRIPTS / f"{name}.py"
    if name == "state":
        path = SCRIPTS / "state.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_preview_preserves_source(tmp_path):
    """Check a real 4K gradient and a decoded 760-pixel preview."""
    image = tmp_path / "image.png"
    output = tmp_path / "previews/2026-12-12.webp"
    Image.linear_gradient("L").resize((3840, 2160)).save(image)
    before = image.read_bytes()
    load("publish_to_site").render_preview(image, output)
    assert image.read_bytes() == before
    with Image.open(output) as preview:
        assert preview.size == (760, 428) and preview.format == "WEBP"
        preview.load()


def test_same_route_only(monkeypatch):
    """Retry a reset, but not unsupported thinking, refusals or prompt-bearing timeouts."""
    helper = load("derive_themes")
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    call = Mock(
        side_effect=[
            subprocess.CompletedProcess([], 1, "", "ECONNRESET"),
            subprocess.CompletedProcess([], 0, "{}", ""),
        ]
    )
    monkeypatch.setattr(helper.subprocess, "run", call)
    assert helper.call_model("private", "model", 10) == {}
    assert call.call_count == 2 and call.call_args_list[0] == call.call_args_list[1]
    cmd = call.call_args.args[0]
    assert cmd[cmd.index("--thinking") + 1] == "low"
    for diagnostic in [
        "unsupported thinking level: private",
        "attribution denied ECONNRESET private",
    ]:
        call = Mock(return_value=subprocess.CompletedProcess([], 1, "", diagnostic))
        monkeypatch.setattr(helper.subprocess, "run", call)
        with pytest.raises(RuntimeError) as error:
            helper.call_model("private", "model", 10)
        assert call.call_count == 1 and "private" not in str(error.value)
    monkeypatch.setattr(
        helper.subprocess,
        "run",
        Mock(side_effect=subprocess.TimeoutExpired(["private"], 10)),
    )
    with pytest.raises(RuntimeError) as error:
        helper.call_model("private", "model", 10)
    assert "private" not in str(error.value)


@pytest.mark.parametrize("code", [124, 1])
def test_acknowledged_upload(tmp_path, monkeypatch, code):
    """Never repeat an upload that returned an ID, even after a late failure."""
    helper = load("display_frame_art")
    output = tmp_path / "frame-art.json"
    call = Mock(
        side_effect=[
            subprocess.CompletedProcess([], code, "Uploaded. content_id: MY_F1234", ""),
            subprocess.CompletedProcess([], 124, "", "timeout"),
        ]
    )
    monkeypatch.setattr(helper, "run", call)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "frame",
            "--frame-cli",
            "fake",
            "--image",
            "test.png",
            "--host",
            "tv",
            "--token-file",
            "fake",
            "--matte",
            "none",
            "--output",
            str(output),
        ],
    )
    assert helper.main() == 0
    assert [c.args[0][1] for c in call.call_args_list] == ["upload", "display"]
    assert json.loads(output.read_text())["status"] == "uploaded-pending-display"


@pytest.mark.parametrize("filename", ["frame-art.json", "frame-art-fallback.json"])
def test_pending(tmp_path, monkeypatch, filename):
    """Require the exact edition and reconcile both display receipts before clearing."""
    state = load("state")
    monkeypatch.setattr(state, "PENDING", tmp_path / "pending.json")
    monkeypatch.setattr(state, "current_run", lambda: tmp_path)
    item = {
        "contentId": "MY_F1234",
        "status": "uploaded-pending-display",
        "error": "timeout",
    }
    state.save(tmp_path / filename, item)
    state.save(tmp_path / "manifest.json", {"frameArt": {"display": item}})
    state.save(state.PENDING, dict(item, contentId="OLD"))
    with pytest.raises(ValueError):
        state.pending()
    state.save(state.PENDING, item)
    assert state.pending() == "MY_F1234"
    with pytest.raises(ValueError):
        state.pending("OLD")
    assert state.PENDING.exists()
    state.pending("MY_F1234")
    assert not state.PENDING.exists()
    assert state.read(tmp_path / filename)["status"] == "displayed"
    assert state.read(tmp_path / "manifest.json")["frameArt"]["display"] == state.read(
        tmp_path / filename
    )


def test_preflight(tmp_path, monkeypatch):
    """Reject local-only or dirty publications and reuse a verified publish checkpoint."""
    state = load("state")
    monkeypatch.setattr(state, "SITE", tmp_path)
    monkeypatch.setattr(state, "ROOT", tmp_path)
    index = tmp_path / state.INDEX
    index.parent.mkdir(parents=True)
    index.write_text("[]")
    monkeypatch.setattr(
        state,
        "git",
        lambda *args: {"branch": "main", "status": "", "rev-list": "0"}.get(args[0], ""),
    )
    assert state.preflight("2026-12-12") == "generate"
    run = tmp_path / "2026-12-12-050000"
    run.mkdir()
    (run / "image.png").touch()
    (run / "publish-ready.json").touch()
    assert state.preflight("2026-12-12") == run.name
    index.write_text('[{"date":"2026-12-12"}]')
    assert state.preflight("2026-12-12") == "published"
    for condition in [{"rev-list": "1"}, {"status": "M src/lib/newsBosch.json"}]:
        monkeypatch.setattr(
            state,
            "git",
            lambda *args, condition=condition: {"branch": "main", **condition}.get(args[0], ""),
        )
        with pytest.raises(ValueError):
            state.preflight("2026-12-12")
