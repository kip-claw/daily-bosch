"""Adversarial packaging tests using generated placeholders, never real secrets."""

import runpy
import zipfile
from pathlib import Path

import pytest

gate = runpy.run_path(str(Path(__file__).parents[1] / "tools/check_release.py"))


def test_oidc_permission():
    """Allow a standalone Actions permission, e.g. an indented OIDC grant."""
    gate["inspect_text"]("permissions:\n  id-" + "token: " + "write\n")


@pytest.mark.parametrize(
    "value",
    [
        "gh" + "p_" + "x" * 32,
        "sk" + "-proj-" + "x" * 30,
        "10." + "2.3.4",
        "/ho" + "me/" + "operator/private",
        "TELEGRAM_" + "TARGET=" + str(10**8),
        "API_" + "KEY=" + ("v" * 20),
        "id-" + "token: " + "v" * 20,
        "id-" + "token: " + "write-extra",
    ],
)
def test_no_leaks(value, tmp_path, capsys):
    """Reject a generated sensitive marker and ensure it never appears in diagnostics."""
    path = tmp_path / "sample.whl"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("daily_bosch/cli.py", value)
    assert gate["main"](["--archives-only", str(path)]) == 1
    assert value not in capsys.readouterr().err


@pytest.mark.parametrize(
    "path",
    [
        "../oops.py",
        "daily_bosch/.env",
        "daily_bosch/runs/one.py",
        "daily_bosch/data.png",
        "daily_bosch/run.json",
        "/absolute.py",
    ],
)
def test_unexpected_paths(path):
    """Only distributable text and metadata are allowed."""
    with pytest.raises(gate["Rejected"]):
        gate["check_file"](path, b"clean", "wheel")


def test_clean_wheel(tmp_path):
    """The offline check accepts a harmless wheel member."""
    path = tmp_path / "sample.whl"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("daily_bosch/cli.py", "pass")
    assert gate["main"](["--archives-only", str(path)]) == 0
