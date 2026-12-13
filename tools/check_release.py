#!/usr/bin/env python3
"""Check the current checkout, Git snapshots and optional release archives offline.

Run from the repository root. Diagnostics deliberately omit paths and values.
This is a conservative text/package policy, not a proof of secret absence.
"""

import argparse
import io
import ipaddress
import re
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

MIB = 1024 * 1024
MAX_FILE = 8 * MIB
MAX_TOTAL = 64 * MIB
MAX_ENTRIES = 4096
TOP = {
    "README.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "LICENSE",
    "LICENSE.md",
    "LICENSE.txt",
    "NOTICE",
    "CODE_OF_CONDUCT.md",
    "MANIFEST.in",
    "pyproject.toml",
    "uv.lock",
    ".gitignore",
    ".pre-commit-config.yaml",
    ".python-version",
    "Makefile",
}
SOURCE = {"src/daily_bosch", "scripts", "tools", "tests", "skill", "docs", "examples"}
DIST = r"daily[-_]bosch-[0-9][A-Za-z0-9.+_-]*"
META = {"METADATA", "WHEEL", "RECORD", "entry_points.txt", "top_level.txt"}
EGG = {
    "PKG-INFO",
    "SOURCES.txt",
    "requires.txt",
    "dependency_links.txt",
    "entry_points.txt",
    "top_level.txt",
    "not-zip-safe",
}
PATTERNS = {
    "credential": r"""(?ix)
        -----BEGIN\s+(?:[A-Z0-9 ]+\s+)?PRIVATE\s+KEY-----
        |\b(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|xox[baprs]-|AIza)[\w-]{16,}
        |\b(?:AKIA|ASIA)[A-Z0-9]{16}\b
        |\b\d{6,12}:[\w-]{25,}
        |\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}
        |\b(?:bearer|basic)\s+[\w+/.-]{16,}
        |\b[a-z][\w+.-]*://[^/\s:@]+:[^/\s@]+@
        |\b(?:hooks\.slack\.com/services|discord(?:app)?\.com/api/webhooks)/[\w/-]{12,}
    """,
    "chat identifier": r"""(?ix)
        (?<!\d)-100\d{8,14}\b
        |\b(?:[\w-]*chat[_-]?id|telegram(?:[_-]?(?:target|recipient))?|channel[_-]?id)
        ["']?\s*(?:[:=]|\s)\s*["']?(?:-?\d{4,}|@[\w]{4,})\b
    """,
    "machine path": r"""(?ix)
        (?:/(?:home|users|volumes|mnt|media|srv|root|private/var|run/user)/
        |[a-z]:[\\/]+users[\\/]+)(?![<$\[{])[^\s/\\"'`]+
        |(?:~|\$HOME|\$\{HOME\})/\.(?:ssh|aws|config|openclaw)/
        |\bfile:///(?!/)
    """,
    "private endpoint": r"""(?ix)
        (?<![\w.-])(?:[\w-]+\.)+(?:local|lan|internal|home\.arpa|ts\.net|localdomain)\b
        |\b(?:ssh|scp|sftp)://[\w.-]+@
        |\b[\w.-]+@[\w.-]+:/
        |\b(?:https?|s?ftp|ssh|smb)://(?!localhost\b)[a-z][\w-]*(?=[:/\s"'`]|$)
    """,
}
RULES = {key: re.compile(expr) for key, expr in PATTERNS.items()}
ASSIGN = re.compile(r"""(?ix)\b([\w-]*(?:api[_-]?key|access[_-]?key|token|password|passwd|secret|chat[_-]?id|hostname|ssh[_-]?(?:host|user)|remote[_-]?(?:host|user)|username)|user|host)
    ["']?[ \t]*[:=][ \t]*(["']?)([\w@.+:/=-]+)\2""")
PLACEHOLDER = re.compile(
    r"(?i)(?:your[-_].*|example(?:[-_.].*)?|placeholder|change[-_]?me|redacted|dummy|x+|none|null|true|false|localhost|.*\.example(?:\.(?:org|net|com))?)"
)
IP = re.compile(
    r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])|(?<![\w:])[0-9a-fA-F:]*:[0-9a-fA-F:]+(?![\w:])"
)
SHARED = ipaddress.ip_network((0x64400000, 10))


class Rejected(ValueError):
    """A safe-to-display reason, never containing input text."""


def inspect_text(text):
    if any(ord(c) < 32 and c not in "\t\r\n" for c in text):
        raise Rejected("binary or control character")
    for reason, pattern in RULES.items():
        if pattern.search(text):
            raise Rejected(reason)
    for match in ASSIGN.finditer(text):
        key, quote, value = match.groups()
        # GitHub Actions OIDC permission, not a credential assignment.
        if key == "id-token" and value == "write":
            start = text.rfind("\n", 0, match.start()) + 1
            if text[start:].split("\n", 1)[0].strip() == f"{key}: {value}":
                continue
        if PLACEHOLDER.fullmatch(value) or value.replace("_", "") == key.replace("_", ""):
            continue
        # Avoid treating Python expressions and type annotations as literal values.
        if not quote and (
            value
            in {
                "str",
                "int",
                "bytes",
                "Optional",
                "os.environ",
                "os.getenv",
                "field",
                "getenv",
                "self",
                "args",
            }
            or text[match.end() : match.end() + 1] in ("(", "[")
            or value.startswith(("self.", "args.", "config.", "settings."))
        ):
            continue
        if not quote and (
            "=" in match.group()
            and key.islower()
            and value.isidentifier()
            and not key.startswith(("ssh_", "remote_"))
            and value.islower()
        ):
            continue
        raise Rejected("literal credential or machine binding")
    for match in IP.finditer(text):
        raw = match.group()
        if raw == "::":  # Trove classifier delimiter, not an address.
            continue
        if raw.startswith("0.") and text[max(0, match.start() - 20) : match.start()].endswith(
            ('version = "', "shellcheck_py-", "shellcheck-py-")
        ):
            continue
        if "." not in raw and raw.count(":") < 2:
            continue
        try:
            addr = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if addr.is_private or addr.is_link_local or addr in SHARED:
            raise Rejected("nonpublic IP")


def parts_for(name):
    if not name or len(name) > 512 or not re.fullmatch(r"[A-Za-z0-9_./+@-]+", name):
        raise Rejected("unsafe path")
    parts = name.split("/")
    if any(
        p in ("", ".", "..")
        or p.endswith(".")
        or re.fullmatch(r"(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", p)
        for p in parts
    ):
        raise Rejected("unsafe path")
    inspect_text(name)
    return parts


def allowed(name, kind, directory=False):
    parts = parts_for(name)
    if kind in ("sdist", "zip") and re.fullmatch(DIST, parts[0]):
        parts = parts[1:]
        if not parts:
            return directory
    elif kind == "sdist":
        return False
    path = "/".join(parts)
    leaf = parts[-1]
    parent = "/".join(parts[:-1])
    if kind == "wheel":
        if re.fullmatch(DIST + r"\.dist-info", parts[0]):
            if directory:
                return len(parts) == 1 or parts[1:] == ["licenses"]
            return (len(parts) == 2 and leaf in META) or (
                parts[1:-1] == ["licenses"] and leaf in TOP and leaf.startswith("LICENSE")
            )
        roots = {"daily_bosch"}
    else:
        if not directory and path in TOP:
            return True
        if kind in ("sdist", "zip"):
            if path in ("PKG-INFO", "setup.cfg", "pyproject.toml.orig") and not directory:
                return True
            for egg in ("daily_bosch.egg-info", "src/daily_bosch.egg-info"):
                if path == egg and directory or parent == egg and leaf in EGG and not directory:
                    return True
        if directory and path in ("src", ".github", ".github/workflows"):
            return True
        if parent == ".github/workflows" and not directory:
            return leaf.endswith((".yaml", ".yml"))
        roots = SOURCE
    if not any(path.startswith(root + "/") or directory and path == root for root in roots):
        return False
    if any(
        p.startswith(".")
        or p.lower()
        in {
            "data",
            "private",
            "secrets",
            "artifacts",
            "output",
            "runs",
            "backups",
            "cache",
            "__pycache__",
            "node_modules",
            "dist",
            "build",
            "logs",
            "snapshots",
        }
        for p in parts
    ):
        return False
    if directory:
        return True
    if leaf.endswith((".py", ".sh", ".md", ".pyi")) or leaf == "py.typed":
        return True
    return parts[0] == "examples" and leaf.endswith(
        (".toml", ".yaml", ".yml", ".env.example", ".json.example")
    )


def check_file(name, data, kind):
    if not allowed(name, kind):
        raise Rejected("unexpected file")
    if len(data) > MAX_FILE:
        raise Rejected("oversized file")
    inspect_text(data.decode("utf-8-sig"))


def archive(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_TOTAL:
        raise Rejected("invalid archive file")
    kind = (
        "wheel"
        if path.name.endswith(".whl")
        else "zip"
        if path.name.endswith(".zip")
        else "sdist"
        if path.name.endswith((".tar.gz", ".tgz", ".tar"))
        else None
    )
    if not kind:
        raise Rejected("unknown archive format")
    seen = set()
    total = files = 0
    roots = set()

    def entry(name, directory, size, opener):
        nonlocal total, files
        if directory and name.endswith("/"):
            name = name[:-1]
        if name.lower() in seen or len(seen) >= MAX_ENTRIES:
            raise Rejected("duplicate or excessive entries")
        seen.add(name.lower())
        if not allowed(name, kind, directory):
            raise Rejected("unexpected archive path")
        roots.add(name.split("/")[0])
        total += size
        if size < 0 or size > MAX_FILE or total > MAX_TOTAL:
            raise Rejected("archive size limit")
        if directory:
            if size:
                raise Rejected("directory with payload")
            return
        files += 1
        with opener() as stream:
            data = stream.read(size + 1)
        if len(data) != size:
            raise Rejected("archive length mismatch")
        check_file(name, data, kind)

    payload = io.BytesIO(path.read_bytes())
    if kind == "sdist":
        with tarfile.open(fileobj=payload, mode="r:*") as tf:
            for info in tf:
                if (
                    info.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE)
                    or info.sparse is not None
                ):
                    raise Rejected("nonregular tar entry")
                entry(info.name, info.isdir(), info.size, lambda item=info: tf.extractfile(item))
        if len(roots) != 1:
            raise Rejected("invalid sdist root")
    else:
        with zipfile.ZipFile(payload) as zf:
            inspect_text(zf.comment.decode())
            for member in zf.infolist():
                mode = stat.S_IFMT(member.external_attr >> 16)
                expected = stat.S_IFDIR if member.is_dir() else stat.S_IFREG
                if (
                    mode not in (0, expected)
                    or member.flag_bits & 1
                    or member.orig_filename != member.filename
                ):
                    raise Rejected("unsafe zip entry")
                inspect_text(member.comment.decode())
                entry(
                    member.filename,
                    member.is_dir(),
                    member.file_size,
                    lambda item=member: zf.open(item),
                )
    if not files:
        raise Rejected("empty archive")
    return files


def git(*args):
    return subprocess.run(
        ["git", "--no-replace-objects", *args],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ).stdout


def checkout(history=True):
    if git("rev-parse", "--show-prefix").strip():
        raise Rejected("run at repository root")
    scanned = set()

    def snapshot(records, index=False):
        count = 0
        for record in records.split(b"\0"):
            if not record:
                continue
            header, raw = record.split(b"\t", 1)
            mode, second, third = header.split()
            if mode not in (b"100644", b"100755") or (index and third != b"0"):
                raise Rejected("nonregular or conflicted Git entry")
            oid = (second if index else third).decode("ascii")
            name = raw.decode()
            if not allowed(name, "git"):
                raise Rejected("unexpected tracked path")
            if oid not in scanned:
                if int(git("cat-file", "-s", oid)) > MAX_FILE:
                    raise Rejected("oversized Git blob")
                check_file(name, git("cat-file", "blob", oid), "git")
                scanned.add(oid)
            if index:
                path = Path(name)
                if (
                    any(p.is_symlink() for p in (path, *path.parents))
                    or not path.is_file()
                    or path.stat().st_size > MAX_FILE
                ):
                    raise Rejected("invalid working file")
                check_file(name, path.read_bytes(), "git")
            count += 1
        return count

    count = snapshot(git("ls-files", "--stage", "-z"), True)
    if not count:
        raise Rejected("empty Git index")
    if history:
        if git("rev-parse", "--is-shallow-repository").strip() != b"false":
            raise Rejected("shallow Git history")
        trees = set()
        for commit in git("rev-list", "--all").splitlines():
            body = git("cat-file", "commit", commit.decode("ascii"))
            head, _, message = body.partition(b"\n\n")
            inspect_text(message.decode())
            tree = head.splitlines()[0].split()[1].decode("ascii")
            if tree not in trees:
                snapshot(git("ls-tree", "-rz", tree))
                trees.add(tree)
    return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-history", action="store_true", help="skip historical snapshots")
    parser.add_argument("--archives-only", action="store_true", help="skip checkout and history")
    parser.add_argument("archives", nargs="*", type=Path)
    args = parser.parse_args(argv)
    if args.archives_only and not args.archives:
        parser.error("--archives-only requires an archive")
    stage = "Git checkout/history"
    try:
        tracked = 0 if args.archives_only else checkout(not args.no_history)
        for number, path in enumerate(args.archives, 1):
            stage = f"archive #{number}"
            archive(path)
    except Rejected as exc:
        print(f"FAIL {stage}: {exc}", file=sys.stderr)
        return 1
    except Exception:
        print(f"FAIL {stage}: unreadable or malformed input", file=sys.stderr)
        return 1
    print(f"PASS: {tracked} tracked files, {len(args.archives)} archives")
    return 0


if __name__ == "__main__":
    sys.exit(main())
