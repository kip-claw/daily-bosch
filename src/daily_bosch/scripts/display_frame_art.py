#!/usr/bin/env python3
"""Upload one validated artwork with bounded retries and queue display if asleep."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path


def _text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    return value.decode(errors="replace") if isinstance(value, bytes) else value


def run(command: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, text=True, capture_output=True, check=False, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        stderr = _text(exc.stderr)
        message = f"command timed out after {timeout} seconds"
        if stderr:
            message = f"{stderr.rstrip()}\n{message}"
        return subprocess.CompletedProcess(command, 124, _text(exc.stdout), message)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frame-cli", required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--token-file", required=True)
    parser.add_argument("--matte", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--attempts", type=int, default=2)
    parser.add_argument("--upload-timeout", type=int, default=180)
    parser.add_argument("--display-timeout", type=int, default=45)
    args = parser.parse_args()
    if args.attempts < 1 or args.upload_timeout < 1 or args.display_timeout < 1:
        parser.error("--attempts, --upload-timeout, and --display-timeout must be positive")

    result: dict[str, object] = {
        "status": "failed",
        "host": args.host,
        "matte": args.matte,
    }
    for attempt in range(1, args.attempts + 1):
        upload = run(
            [
                args.frame_cli,
                "upload",
                str(args.image),
                "--host",
                args.host,
                "--token-file",
                args.token_file,
                "--matte",
                args.matte,
                "--confirm-upload",
            ],
            timeout=args.upload_timeout,
        )
        match = re.search(r"content_id:\s*([^\s]+)", upload.stdout)

        # A returned content ID proves the upload completed far enough to be
        # addressable. Never repeat it just because the client then timed out.
        if match:
            content_id = match.group(1)
            upload_timed_out = upload.returncode == 124
            # Persist the upload before trying display, even if the client exited late.
            result.update(status="uploaded-pending-display", contentId=content_id, attempt=attempt)
            result.pop("error", None)
            if upload.returncode:
                result["uploadWarning"] = (
                    f"client exited {upload.returncode} after upload; not repeated"
                )
            args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            display = run(
                [
                    args.frame_cli,
                    "display",
                    content_id,
                    "--host",
                    args.host,
                    "--token-file",
                    args.token_file,
                    "--confirm-display",
                ],
                timeout=args.display_timeout,
            )
            if display.returncode == 0:
                result.update({"status": "displayed", "contentId": content_id, "attempt": attempt})
                if upload_timed_out:
                    result["uploadWarning"] = (
                        f"upload client timed out after returning content ID; "
                        f"not re-uploaded (limit {args.upload_timeout}s)"
                    )
                args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
                print(json.dumps(result))
                return 0

            error = display.stderr.strip() or display.stdout.strip()
            result.update(
                {
                    "status": "uploaded-pending-display",
                    "contentId": content_id,
                    "attempt": attempt,
                    "error": error or f"display timed out or failed after {args.display_timeout}s",
                }
            )
            if upload_timed_out:
                result["uploadWarning"] = (
                    f"upload client timed out after returning content ID; "
                    f"not re-uploaded (limit {args.upload_timeout}s)"
                )
            args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            print(json.dumps(result))
            return 0

        error = upload.stderr.strip() or upload.stdout.strip() or "upload returned no content ID"
        result.update({"attempt": attempt, "error": error})
        if attempt < args.attempts:
            time.sleep(attempt * 5)

    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
