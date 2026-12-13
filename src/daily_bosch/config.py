"""Read a private deployment profile without evaluating shell code."""

import os
import re
import stat
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

SCRIPTS = Path(__file__).parent / "scripts"
REQUIRED = {"state", "site", "url", "host", "credentials", "node", "node_version", "theme_model"}
OPTIONAL = {
    "source",
    "skill_name",
    "owner",
    "zone",
    "search_path",
    "log_dir",
    "log_name",
    "log_hook",
    "archive_log",
    "lock",
    "site_lock",
    "frame_host",
    "frame_cli",
    "frame_token_file",
    "telegram_target",
    "transfer",
    "archive",
    "mount",
    "paid_fallback",
    "publish",
}


def private_text(path: Path) -> str:
    """Read an owner-only regular file, e.g. private_text(profile_path)."""
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("expected an absolute path to a private regular file")
    info = path.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("profile and credentials must be owner-only (chmod 600)")
    return path.read_text(encoding="utf-8")


def secret(name: str) -> str:
    """Read only a requested API value as plain text, e.g. secret('CHARTBEAT_API_KEY')."""
    if name not in {"CHARTBEAT_API_KEY", "OPENAI_API_KEY"}:
        raise ValueError("unsupported credential")
    for line in private_text(Path(os.environ["BOSCH_CREDENTIALS"])).splitlines():
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and key.strip() == name:
            return value.strip().strip("\"'")
    return ""


def environment(profile: Path, command: str) -> dict[str, str]:
    """Validate profile and build a limited child environment, e.g. environment(path, 'report')."""
    try:
        p = tomllib.loads(private_text(profile))
    except tomllib.TOMLDecodeError:
        raise ValueError("invalid TOML; check profile syntax") from None
    if not REQUIRED <= p.keys() or p.keys() - REQUIRED - OPTIONAL:
        raise ValueError("missing or unrecognized profile fields; compare examples/profile.toml")
    for key, value in p.items():
        if key in ("publish", "paid_fallback"):
            if not isinstance(value, bool):
                raise ValueError("expected a Boolean opt-in")
        elif not isinstance(value, str) or not value or not value.isprintable():
            raise ValueError("expected nonempty single-line settings")
    for key in (
        "state",
        "site",
        "credentials",
        "node",
        "log_dir",
        "log_hook",
        "archive_log",
        "lock",
        "site_lock",
        "frame_cli",
        "frame_token_file",
        "transfer",
        "mount",
    ):
        if key in p and not Path(p[key]).is_absolute():
            raise ValueError(f"{key} requires an absolute path")
    for group in (
        {"frame_host", "frame_cli", "frame_token_file"},
        {"transfer", "archive", "mount"},
    ):
        if group.intersection(p) and not group.issubset(p):
            raise ValueError("incomplete integration: " + ", ".join(sorted(group)))
    if command == "run" and not p.get("publish"):
        raise ValueError("live run requires publish = true in profile")
    if command in ("pending", "resume") and "frame_cli" not in p:
        raise ValueError("Frame integration is disabled")
    if command == "archive" and "transfer" not in p:
        raise ValueError("archive integration is disabled")
    if "archive" in p and not re.fullmatch(r"[\w-]+(?:/[\w-]+)*", p["archive"]):
        raise ValueError("archive must be a safe relative directory")
    url = urlsplit(p["url"])
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        raise ValueError("expected an HTTPS edition base URL without credentials")
    if not re.fullmatch(r"[\w.-]+", p.get("log_name", "daily-bosch")):
        raise ValueError("invalid log name")
    zone = p.get("zone", "UTC")
    ZoneInfo(zone)
    state = Path(p["state"])
    logs = Path(p.get("log_dir", state / "logs"))
    if state.resolve().is_relative_to(Path(p["site"]).resolve()):
        raise ValueError("state must be outside the publishing checkout")
    env = {
        k: os.environ[k]
        for k in (
            "HOME",
            "USER",
            "LANG",
            "SSH_AUTH_SOCK",
            "XDG_CONFIG_HOME",
            "OPENCLAW_SKIP_CRON_LOG",
            "BOSCH_FORCE_REPUBLISH",
        )
        if k in os.environ
    }
    env.update(
        PATH=p.get("search_path", str(Path(p["node"]).parent) + ":/usr/local/bin:/usr/bin:/bin"),
        TZ=zone,
        GIT_TERMINAL_PROMPT="0",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONNOUSERSITE="1",
        SCRIPTS=str(SCRIPTS),
        BOSCH_PYTHON=sys.executable,
        BOSCH_ZONE=zone,
        BOSCH_STATE=str(state),
        BOSCH_SITE=p["site"],
        BOSCH_URL=p["url"].rstrip("/"),
        BOSCH_HOST=p["host"],
        BOSCH_CREDENTIALS=p["credentials"],
        BOSCH_NODE=p["node"],
        BOSCH_NODE_VERSION=p["node_version"],
        BOSCH_THEME_MODEL=p["theme_model"],
        BOSCH_PAID="yes" if p.get("paid_fallback") else "no",
        BOSCH_LOCK=p.get("lock", str(state / "run.lock")),
        SITE_LOCK=p.get("site_lock", str(state / "site.lock")),
        LOGDIR=str(logs),
        BOSCH_LOG_NAME=p.get("log_name", "daily-bosch"),
        BOSCH_LOG_HOOK=p.get("log_hook", ""),
        BOSCH_ARCHIVE_LOG=p.get("archive_log", str(logs / "archive.log")),
        TELEGRAM_TARGET=p.get("telegram_target", ""),
        FRAME_HOST=p.get("frame_host", ""),
        FRAME_ART_CLI=p.get("frame_cli", ""),
        FRAME_TOKEN_FILE=p.get("frame_token_file", ""),
    )
    for key in ("source", "owner", "skill_name", "transfer", "archive", "mount"):
        if key in p:
            env["BOSCH_" + key.upper()] = p[key]
    return env
