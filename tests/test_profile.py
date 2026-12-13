"""Safety defaults and offline installed-command behavior."""

from pathlib import Path

import pytest
from click.testing import CliRunner
from PIL import Image

from daily_bosch.cli import main
from daily_bosch.config import environment, secret


@pytest.fixture
def profile(tmp_path):
    """Use only the documented example profile in temporary storage."""
    path = tmp_path / "profile.toml"
    path.write_bytes((Path(__file__).parents[1] / "examples/profile.toml").read_bytes())
    path.chmod(0o600)
    return path


@pytest.mark.parametrize("command", ["run", "archive", "pending", "resume"])
def test_opt_in(profile, command):
    """Live jobs require an explicit integration or opt-in."""
    with pytest.raises(ValueError):
        environment(profile, command)


def test_permissions(profile):
    """A shared profile is never accepted."""
    profile.chmod(0o644)
    with pytest.raises(ValueError):
        environment(profile, "report")


def test_no_inheritance(profile, monkeypatch):
    """Do not send ambient credentials to site subprocesses."""
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder")
    assert "OPENAI_API_KEY" not in environment(profile, "report")


def test_literal_values(profile, monkeypatch):
    """Shell expressions in credentials are never evaluated."""
    profile.write_text("CHARTBEAT_API_KEY=" + "$(false)\n")
    monkeypatch.setenv("BOSCH_CREDENTIALS", str(profile))
    assert secret("CHARTBEAT_API_KEY") == "$(false)"


def test_no_implicit_publish(profile):
    """Omitting the live flag must not launch a child."""
    assert CliRunner().invoke(main, ["--profile", str(profile), "run"]).exit_code != 0


def test_demo(tmp_path):
    """Render and decode the three synthetic images with no profile."""
    target = tmp_path / "sample"
    result = CliRunner().invoke(main, ["demo", str(target)])
    assert result.exit_code == 0, result.exception
    for name, size in [
        ("image.png", (3840, 2160)),
        ("preview.webp", (760, 428)),
        ("eink.png", (800, 480)),
    ]:
        with Image.open(target / name) as im:
            im.load()
            assert im.size == size
