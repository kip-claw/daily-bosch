"""User-facing commands for installed distributions."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import click
from PIL import Image, features

from .config import SCRIPTS, environment, secret
from .scripts.direction_card import build_card
from .scripts.publish_to_site import render_eink_image, render_preview
from .scripts.validate_image import validate


@click.group()
@click.version_option(package_name="daily-bosch")
@click.option("--profile", type=click.Path(path_type=Path), envvar="DAILY_BOSCH_PROFILE")
@click.pass_context
def main(ctx: click.Context, profile: Path | None) -> None:
    """Create and manage daily editorial triptychs. Start with demo or doctor."""
    os.umask(0o077)
    ctx.obj = profile


@main.command()
@click.argument("destination", type=click.Path(path_type=Path))
def demo(destination: Path) -> None:
    """Render an offline synthetic example in a NEW directory, e.g. demo sample."""
    import json

    destination.mkdir(parents=True, exist_ok=False)
    image = destination / "image.png"
    Image.linear_gradient("L").resize((3840, 2160)).convert("RGB").save(image, compress_level=1)
    problems = validate(image)
    if problems:
        raise click.ClickException("; ".join(problems))
    render_preview(image, destination / "preview.webp")
    render_eink_image(image, destination / "eink.png")
    card = build_card("2000-01-01", destination, 7)
    (destination / "direction.json").write_text(json.dumps(card, indent=2) + "\n")
    click.echo("Offline sample: original, gallery WebP, e-ink PNG and direction card.")


@main.command()
def skill() -> None:
    """Print the location of the packaged agent instructions."""
    click.echo(Path(__file__).parent / "skill" / "SKILL.md")


def launch(command: str, *args: str) -> None:
    """Run a named bundled stage with a private profile, e.g. launch('report')."""
    profile = click.get_current_context().obj
    if not profile:
        raise click.UsageError("set --profile or DAILY_BOSCH_PROFILE")
    try:
        env = environment(profile, command)
    except (ValueError, OSError, KeyError) as exc:
        raise click.ClickException(str(exc)) from None
    if command == "doctor":
        missing = [
            exe
            for exe in (
                "bash",
                "flock",
                "jq",
                "git",
                "sha256sum",
                "timeout",
                "node",
                "npm",
                "openclaw",
            )
            if not shutil.which(exe, path=env["PATH"])
        ]
        if missing:
            raise click.ClickException("Missing commands: " + ", ".join(missing))
        if not features.check("webp"):
            raise click.ClickException("WebP support is required")
        if (
            shutil.which("node", path=env["PATH"]) != env["BOSCH_NODE"]
            or subprocess.check_output(
                ["node", "--version"], env=env, text=True, timeout=10
            ).strip()
            != env["BOSCH_NODE_VERSION"]
        ):
            raise click.ClickException("Node path/version mismatch")
        site = Path(env["BOSCH_SITE"])
        if (
            not (site / "src/lib/newsBosch.json").is_file()
            or not (site / "node_modules/.bin/prettier").is_file()
        ):
            raise click.ClickException("Missing site index or formatter")
        for key in ("FRAME_ART_CLI", "BOSCH_TRANSFER", "BOSCH_LOG_HOOK"):
            if env.get(key) and not Path(env[key]).is_file():
                raise click.ClickException(f"Missing integration: {key}")
        os.environ["BOSCH_CREDENTIALS"] = env["BOSCH_CREDENTIALS"]
        try:
            if not secret("CHARTBEAT_API_KEY") or (
                (env["BOSCH_PAID"] == "yes" or env["FRAME_HOST"]) and not secret("OPENAI_API_KEY")
            ):
                raise ValueError
        except (ValueError, OSError):
            raise click.ClickException("Check credentials and their file permissions") from None
        click.echo("Local prerequisites OK. No network or provider requests made.")
        return
    if command == "report":
        os.execve(sys.executable, [sys.executable, str(SCRIPTS / "report.py"), *args], env)
    for directory in ("BOSCH_STATE", "LOGDIR"):
        Path(env[directory]).mkdir(mode=0o700, parents=True, exist_ok=True)
    os.execve("/bin/bash", ["bash", str(SCRIPTS / (command + ".sh")), *args], env)


@main.command()
def doctor() -> None:
    """Check local dependencies and private configuration without live actions."""
    launch("doctor")


@main.command()
@click.option(
    "--publish", is_flag=True, required=True, help="Authorize the configured live workflow."
)
def run(publish: bool) -> None:
    """Generate and publish. Requires explicit opt-in in both CLI and profile."""
    if not publish:
        raise click.UsageError("explicit --publish required")
    launch("run")


@main.command()
@click.option("--dry-run", is_flag=True)
def archive(dry_run: bool) -> None:
    """Verify archive transfers before retiring older local runs."""
    launch("archive", *(["--dry-run"] if dry_run else []))


@main.command()
def pending() -> None:
    """Attempt display of the verified, previously uploaded content ID."""
    launch("pending")


@main.command()
def resume() -> None:
    """Resume the private Frame stage; may incur edit charges."""
    launch("resume")


@main.command()
@click.option("--date")
@click.option("--format", "output_format", type=click.Choice(["json", "text"]), default="json")
def report(date: str | None, output_format: str) -> None:
    """Verify current or archived themes against publication."""
    launch("report", "--format", output_format, *(["--date", date] if date else []))
