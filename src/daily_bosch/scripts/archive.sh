#!/usr/bin/env bash
# Existing 08:00 Eastern scheduler entry point. No site or model dependency.
set -euo pipefail
umask 077
exec 9>"$BOSCH_LOCK"
flock -w 30 9 || { echo 'Bosch busy; retaining runs until next sync' >&2; exit 1; }
{
  date --iso-8601=seconds
  "$BOSCH_PYTHON" "$SCRIPTS/archive.py" "$@"
} 2>&1 | tee -a "$BOSCH_ARCHIVE_LOG"
