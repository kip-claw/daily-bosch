#!/usr/bin/env bash
# Resume only the Vellum-to-Frame stage for today's already-published Bosch art.
set -euo pipefail


umask 077
exec 9>"$BOSCH_LOCK"
flock -n 9 || exit 1
TODAY="$(date +%F)"
RUNS_ROOT="$BOSCH_STATE/bosch-runs"
FRAME_MATTE="none"
LOGFILE="$LOGDIR/$BOSCH_LOG_NAME.log"
RUN_DIR=$("$BOSCH_PYTHON" "$SCRIPTS/state.py" current)
[[ $RUN_DIR == "$RUNS_ROOT/$TODAY-"* ]] || { echo 'No matching published edition today' >&2; exit 1; }
queue=$BOSCH_STATE/frame-art-pending.json

finish() {
  local receipt=$1 label=$2 status
  status=$(jq -er 'select(.contentId | strings | test("^[A-Za-z0-9_-]+$")) | .status' "$receipt")
  case $status in
    displayed) ;;
    uploaded-pending-display)
      mkdir -p "$(dirname "$queue")"
      cp "$receipt" "$queue.tmp"
      mv "$queue.tmp" "$queue" ;;
    *) echo 'Unknown receipt; refusing repeat upload' >&2; exit 1 ;;
  esac
  "$BOSCH_PYTHON" "$SCRIPTS/record_frame_artifact.py" --run-dir "$RUN_DIR" --status "$label: $status"
  echo "Daily Bosch $label: $status"
}

for file in frame-art-fallback.json frame-art.json; do
  receipt=$RUN_DIR/$file
  [[ -f $receipt ]] || continue
  id=$(jq -r '.contentId // empty' "$receipt")
  if [[ -n $id ]]; then
    label=vellum
    if [[ $file == frame-art-fallback.json ]]; then label='color fallback'; fi
    finish "$receipt" "$label"
    exit 0
  fi
done
[[ $(jq -r '.frameArt.display.contentId // empty' "$RUN_DIR/manifest.json") == '' ]] || { echo 'Manifest already has an upload; inspect receipt' >&2; exit 1; }
if [[ -z "$RUN_DIR" || ! -f "$RUN_DIR/image.png" ]]; then
  echo "No published Bosch source image found for ${TODAY}." >&2
  exit 1
fi

send_alert() {
  [[ -n $TELEGRAM_TARGET ]] || return 0
  timeout -k 5 60 openclaw message send --channel telegram --target "$TELEGRAM_TARGET" -m "$1" >/dev/null 2>&1 || true
}

if [[ ! -f "$RUN_DIR/frame-vellum.png" ]]; then
  if ! timeout -k 5 620 "$BOSCH_PYTHON" "$SCRIPTS/generate_frame_vellum.py" \
      --source "$RUN_DIR/image.png" --output "$RUN_DIR/frame-vellum.png" \
      --response "$RUN_DIR/frame-vellum-result.json" --metadata "$RUN_DIR/frame-vellum.json" \
      > "$RUN_DIR/resume-edit.log" 2>&1; then
    if grep -q 'HTTP 429' "$RUN_DIR/resume-edit.log"; then
      send_alert "Daily Bosch Frame resume hit OpenAI HTTP 429. This may be an API-credit, billing/quota, or temporary rate-limit problem."
    else
      send_alert "Daily Bosch Frame resume failed while generating the Vellum edition."
    fi
    exit 1
  fi
fi

"$BOSCH_PYTHON" "$SCRIPTS/validate_image.py" --image "$RUN_DIR/frame-vellum.png" >> "$LOGFILE" 2>&1
if ! "$BOSCH_PYTHON" "$SCRIPTS/display_frame_art.py" --frame-cli "$FRAME_ART_CLI" \
  --image "$RUN_DIR/frame-vellum.png" --host "$FRAME_HOST" --token-file "$FRAME_TOKEN_FILE" \
  --matte "$FRAME_MATTE" --output "$RUN_DIR/frame-art.json" --attempts 2 >> "$LOGFILE" 2>&1; then
  "$BOSCH_PYTHON" "$SCRIPTS/record_frame_artifact.py" --run-dir "$RUN_DIR" --status 'vellum transfer failed'
  send_alert 'Daily Bosch Frame transfer failed; public edition unchanged.'
  exit 1
fi
finish "$RUN_DIR/frame-art.json" vellum
send_alert "Daily Bosch Frame vellum: $(jq -r .status "$RUN_DIR/frame-art.json")"
