#!/usr/bin/env bash
# Display only the newest published edition's already-uploaded content ID.
set -euo pipefail
STATE="$SCRIPTS/state.py"
PENDING_FILE="$BOSCH_STATE/frame-art-pending.json"
LOGFILE="$LOGDIR/frame-art-pending-display.log"

[[ -s $PENDING_FILE ]] || exit 0
exec 9>"$BOSCH_LOCK"
flock -n 9 || exit 0
exec 8>"$BOSCH_STATE/pending.lock"
flock -n 8 || exit 0
mkdir -p "$(dirname "$LOGFILE")"

log_once() {
  local line
  line="$(date +%Y-%m-%dT%H) $1"
  if [[ $(tail -n 1 "$LOGFILE" 2>/dev/null || true) != "$line" ]]; then
    printf '%s\n' "$line" >> "$LOGFILE"
  fi
}

if ! content_id=$("$BOSCH_PYTHON" "$STATE" pending); then
  log_once 'Skipped: queue verification failed; inspect scheduler error'
  exit 1
fi
[[ -n $content_id ]] || exit 0
if result=$(timeout -k 3 45 "$FRAME_ART_CLI" display "$content_id" --host "$FRAME_HOST" \
    --token-file "$FRAME_TOKEN_FILE" --confirm-display 2>&1); then
  "$BOSCH_PYTHON" "$STATE" confirm "$content_id"
  printf '[%s] Displayed %s\n' "$(date --iso-8601=seconds)" "$content_id" >> "$LOGFILE"
else
  rc=$?
  case ${result,,} in
    *'no route'*|*'unreachable'*) reason='network unreachable' ;;
    *'handshake'*|*'websocket'*) reason='Art service handshake failed' ;;
    *'timeout'*|*'timed out'*) reason='display timeout' ;;
    *) if (( rc == 124 )); then reason='display timeout'; else reason="client exit $rc"; fi ;;
  esac
  log_once "$reason; retained pending $content_id"
fi
