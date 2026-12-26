#!/usr/bin/env bash
set -euo pipefail
umask 077

# Invoked only by the installed CLI with a validated profile.
SCRIPT_START=$(date +%s)
LOGFILE="${LOGDIR}/$BOSCH_LOG_NAME.log"

STATE="$SCRIPTS/state.py"
STAGE=startup
PUBLISHED=false
TELEGRAM_STATUS=not-attempted
RUN_DIR=''
CRON_NOTES=''

log() {
  printf '[%s] stage=%s elapsed=%ss %s\n' "$(date --iso-8601=seconds)" "$STAGE" "$SECONDS" "$*" >> "$LOGFILE"
}

stage() {
  STAGE=$1
  log 'started'
  printf 'Bosch %s: %s (%ss)\n' "$TODAY" "$STAGE" "$SECONDS" >&2
}

notify() {
  [[ -n $TELEGRAM_TARGET ]] || return 0
  timeout -k 5 60 openclaw message send --channel telegram --target "$TELEGRAM_TARGET" "$@" >> "$LOGFILE" 2>&1
}

# The Gateway only sends local files from its own directories, not from run folders.
notify_image() {
  local image=$1 message=$2 media_dir staged rc=0
  [[ -n $TELEGRAM_TARGET ]] || return 0
  media_dir=${OPENCLAW_STATE_DIR:-$HOME/.openclaw}/media
  mkdir -p "$media_dir" || return 1
  staged=$(mktemp "$media_dir/daily-bosch-XXXXXX.png") || return 1
  cp "$image" "$staged" && notify --media "$staged" -m "$message" || rc=$?
  rm -f "$staged"
  return "$rc"
}

on_exit() {
  local rc=$? duration=$(( $(date +%s) - SCRIPT_START ))
  trap - EXIT
  set +e
  if (( rc != 0 )); then
    CRON_NOTES=${CRON_NOTES:-"failed: $STAGE (exit $rc)"}
    if [[ $PUBLISHED == true ]]; then
      CRON_NOTES="published; interrupted at $STAGE (exit $rc); frame=$FRAME_STATUS; telegram=$TELEGRAM_STATUS"
      rc=0
    fi
    notify -m "Daily Bosch $TODAY: $CRON_NOTES. See $LOGFILE." || log 'failure notification unavailable'
  fi
  log "finished exit=$rc $CRON_NOTES"
  jq -cn --arg at "$(date --iso-8601=seconds)" --arg day "$TODAY" --arg run "${RUN_DIR##*/}" \
    --arg stage "$STAGE" --argjson exit "$rc" --argjson seconds "$duration" --argjson published "$PUBLISHED" \
    --arg frame "$FRAME_STATUS" --arg telegram "$TELEGRAM_STATUS" --arg notes "$CRON_NOTES" \
    '{at:$at,date:$day,run:$run,stage:$stage,exit:$exit,seconds:$seconds,published:$published,frame:$frame,telegram:$telegram,notes:$notes}' \
    >> "$LOGDIR/$BOSCH_LOG_NAME.jsonl"
  if [[ -n $BOSCH_LOG_HOOK && ${OPENCLAW_SKIP_CRON_LOG:-0} != 1 ]]; then
    timeout 45 bash "$BOSCH_LOG_HOOK" "$BOSCH_LOG_NAME" "$rc" "$duration" "$CRON_NOTES" || log 'external cron log failed'
  fi
  exit "$rc"
}

RUNS_ROOT="$BOSCH_STATE/bosch-runs"
LOCKFILE="$BOSCH_LOCK"
TODAY="$(date +%F)"
IMAGE_PRIMARY_MODEL="openai/gpt-image-2"
IMAGE_PRIMARY_SIZE="3840x2160"
IMAGE_DIRECT_SIZE="3840x2160"
IMAGE_ATTEMPTS_PER_MODEL=2
IMAGE_TIMEOUT_MS=900000
USED_IMAGE_MODEL=""
FRAME_MATTE="none"
FRAME_ATTEMPTS=2
FRAME_STATUS="not attempted"
FRAME_PENDING_FILE="$BOSCH_STATE/frame-art-pending.json"

# The OAuth image lane can return a smaller 16:9 raster even when native 4K is
# requested. Normalize that provider response deterministically before the
# native-4K validation gate; never stretch a non-16:9 image or silently accept
# an arbitrary size. OAuth remains the primary route.
normalize_image_to_4k() {
  local image="$1"
  IMAGE_PATH="$image" "$BOSCH_PYTHON" - <<'PY'
from pathlib import Path
import os, sys
from PIL import Image

path = Path(os.environ["IMAGE_PATH"])
target_w, target_h = 3840, 2160
with Image.open(path) as source:
    source.load()
    width, height = source.size
    if width <= 0 or height <= 0:
        raise SystemExit("image has invalid dimensions")
    source_ratio = width / height
    target_ratio = target_w / target_h
    # Permit the provider's normal rounding, but reject genuinely different
    # compositions instead of cropping them unexpectedly.
    if abs(source_ratio - target_ratio) > 0.01:
        raise SystemExit(f"image aspect ratio {source_ratio:.4f} is not 16:9")
    if (width, height) == (target_w, target_h):
        print(f"image already native 4K: {path}")
        raise SystemExit(0)
    if source_ratio > target_ratio:
        crop_w = round(height * target_ratio)
        left = (width - crop_w) // 2
        source = source.crop((left, 0, left + crop_w, height))
    else:
        crop_h = round(width / target_ratio)
        top = (height - crop_h) // 2
        source = source.crop((0, top, width, top + crop_h))
    normalized = source.resize((target_w, target_h), Image.Resampling.LANCZOS)
    normalized.save(path, format="PNG")
    print(f"normalized provider image {width}x{height} -> {target_w}x{target_h}: {path}")
PY
}

# Direct OpenAI Images API fallback (pay-as-you-go key). Writes <out> on success.
generate_image_direct_api() {
  local out="$1"
  if [[ $BOSCH_PAID != yes ]]; then
    echo "[$(date --iso-8601=seconds)] direct fallback disabled" >> "$LOGFILE"
    return 1
  fi
  rm -f "$RUN_DIR/image-result.json"
  IMG_OUT="$out" IMG_PROMPT_FILE="$RUN_DIR/prompt.txt" \
    IMG_SIZE="$IMAGE_DIRECT_SIZE" timeout -k 5 620 "$BOSCH_PYTHON" - >> "$LOGFILE" 2>&1 <<'PY'
import os, sys, json, base64, urllib.request
from daily_bosch.config import secret
out = os.environ["IMG_OUT"]
prompt = open(os.environ["IMG_PROMPT_FILE"], encoding="utf-8").read()
body = json.dumps({"model": "gpt-image-2", "prompt": prompt,
                   "size": os.environ["IMG_SIZE"], "n": 1}).encode()
req = urllib.request.Request(
    "https://api.openai.com/v1/images/generations", data=body,
    headers={"Authorization": "Bearer " + secret("OPENAI_API_KEY"),
             "Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=600) as r:
        d = json.load(r)
except (OSError,ValueError) as e:
    print("direct-api request error:", type(e).__name__); sys.exit(1)
if "error" in d:
    print("direct-api: provider error"); sys.exit(1)
b64 = (d.get("data") or [{}])[0].get("b64_json")
if not b64:
    print("direct-api: no image in response"); sys.exit(1)
with open(out, "wb") as f:
    f.write(base64.b64decode(b64))
print("direct-api: wrote", out)
PY
}

mkdir -p "$LOGDIR"

trap on_exit EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
exec 9>"$LOCKFILE"
if ! flock -n 9; then
  CRON_NOTES='skipped: already running'
  exit 0
fi
if (( $(stat -c%s "$LOGFILE" 2>/dev/null || echo 0) > 5242880 )); then
  mv "$LOGFILE" "${LOGFILE}.$(date +%Y%m%d-%H%M%S)"
fi
SITE_REPO="$BOSCH_SITE"
stage preflight
if ! NEXT=$(flock -w 150 "$SITE_LOCK" "$BOSCH_PYTHON" "$STATE" preflight "$TODAY" 2>> "$LOGFILE"); then
  CRON_NOTES='failed: site preflight; check Git, index and any unfinished publication'
  exit 1
fi
if [[ $NEXT == published ]]; then
  PUBLISHED=true
  CRON_NOTES="skipped: verified on origin/main $TODAY"
  exit 0
fi
if [[ $(command -v node) != "$BOSCH_NODE" || $(node --version) != "$BOSCH_NODE_VERSION" ]] ||
   ! timeout 30 openclaw --version >> "$LOGFILE" 2>&1; then
  CRON_NOTES='failed: check scheduled Node and OpenClaw versions'
  exit 1
fi

prepare_edition() {
  # 1. Immutable Chartbeat source snapshot.
  stage snapshot
  if ! "$BOSCH_PYTHON" "${SCRIPTS}/chartbeat_snapshot.py" --limit 10 \
      --output "$RUN_DIR/chartbeat.json" >> "$LOGFILE" 2>&1; then
    CRON_NOTES="failed: chartbeat snapshot"
    exit 1
  fi

  # 2. Deterministic, date-seeded creative direction.
  stage direction
  if ! "$BOSCH_PYTHON" "${SCRIPTS}/direction_card.py" --date "$TODAY" \
      --runs-root "$RUNS_ROOT" --output "$RUN_DIR/direction.json" >> "$LOGFILE" 2>&1; then
    CRON_NOTES="failed: direction card"
    exit 1
  fi

  # 3. Themes from the configured model. This is mandatory: an unavailable or
  # invalid model result aborts the edition before image generation/publishing.
  stage themes
  if ! "$BOSCH_PYTHON" "${SCRIPTS}/derive_themes.py" \
      --chartbeat "$RUN_DIR/chartbeat.json" \
      --direction "$RUN_DIR/direction.json" \
      --output "$RUN_DIR/themes.json" \
      --model "$BOSCH_THEME_MODEL" >> "$LOGFILE" 2>&1; then
    CRON_NOTES="failed: theme derivation"
    exit 1
  fi
  THEME_SOURCE=$(jq -er '.themeSource | select(. == "model")' "$RUN_DIR/themes-meta.json")

  # 4. Deterministic prompt / alt / caption assembly.
  stage composition
  if ! "$BOSCH_PYTHON" "${SCRIPTS}/compose_edition.py" --run-dir "$RUN_DIR" >> "$LOGFILE" 2>&1; then
    CRON_NOTES="failed: edition composition"
    exit 1
  fi

  # 5. Image generation with retry + fallback, then path normalization. Tries the
  #    OpenAI subscription lane (gpt-image-2 via OAuth) first; on failure (e.g. the
  #    weekly quota is exhausted) it falls through to the direct OpenAI Images API
  #    on the pay-as-you-go key, which keeps the ~16:9 aspect.
  stage color
  IMAGE_OK=0
  # 5a. Primary: OpenAI gpt-image-2 via OpenClaw (OAuth subscription lane).
  attempt=0
  while [[ "$attempt" -lt "$IMAGE_ATTEMPTS_PER_MODEL" ]]; do
    attempt=$(( attempt + 1 ))
    log "OAuth image attempt $attempt/$IMAGE_ATTEMPTS_PER_MODEL"
    # Reserve time for direct fallback and a checked site push before the scheduler limit.
    remaining=$(( 2700 - SECONDS - 1050 ))
    (( remaining > 90 )) || break
    if (( remaining * 1000 < IMAGE_TIMEOUT_MS )); then IMAGE_TIMEOUT_MS=$(( remaining * 1000 )); fi
    if [[ -f $RUN_DIR/image.png ]]; then mv "$RUN_DIR/image.png" "$RUN_DIR/rejected-$attempt.png"; fi
    if timeout -k 10 "$(( IMAGE_TIMEOUT_MS / 1000 + 20 ))" openclaw infer image generate \
        --model "$IMAGE_PRIMARY_MODEL" \
        --size "$IMAGE_PRIMARY_SIZE" \
        --output-format png \
        --timeout-ms "$IMAGE_TIMEOUT_MS" \
        --output "$RUN_DIR/image.png" \
        --prompt "$(cat "$RUN_DIR/prompt.txt")" \
        --json > "$RUN_DIR/image-result.json" 2>> "$LOGFILE" \
      && "$BOSCH_PYTHON" "${SCRIPTS}/select_image.py" --run-dir "$RUN_DIR" >> "$LOGFILE" 2>&1 \
      && normalize_image_to_4k "$RUN_DIR/image.png" >> "$LOGFILE" 2>&1 \
      && "$BOSCH_PYTHON" "${SCRIPTS}/validate_image.py" --run-dir "$RUN_DIR" >> "$LOGFILE" 2>&1; then
      IMAGE_OK=1
      USED_IMAGE_MODEL="${IMAGE_PRIMARY_MODEL} (oauth)"
      break
    fi
    echo "[$(date --iso-8601=seconds)] Image gen via ${IMAGE_PRIMARY_MODEL} (OAuth) attempt ${attempt} failed" >> "$LOGFILE"
    if (( attempt < IMAGE_ATTEMPTS_PER_MODEL )); then sleep 10; fi
  done
  # 5b. Fallback: direct OpenAI Images API (funded pay-as-you-go key, ~16:9).
  if [[ "$IMAGE_OK" -ne 1 ]]; then
    echo "[$(date --iso-8601=seconds)] Falling back to direct OpenAI Images API (gpt-image-2 ${IMAGE_DIRECT_SIZE})" >> "$LOGFILE"
    if generate_image_direct_api "$RUN_DIR/image.png" \
      && "$BOSCH_PYTHON" "${SCRIPTS}/select_image.py" --run-dir "$RUN_DIR" >> "$LOGFILE" 2>&1 \
      && normalize_image_to_4k "$RUN_DIR/image.png" >> "$LOGFILE" 2>&1 \
      && "$BOSCH_PYTHON" "${SCRIPTS}/validate_image.py" --run-dir "$RUN_DIR" >> "$LOGFILE" 2>&1; then
      IMAGE_OK=1
      USED_IMAGE_MODEL="gpt-image-2 (direct API, ${IMAGE_DIRECT_SIZE})"
    fi
  fi

  if [[ "$IMAGE_OK" -ne 1 ]]; then
    CRON_NOTES="failed: image generation (OAuth + direct API)"
    exit 1
  fi

  # 6. Provenance + review artifacts (re-enables motif repetition control).
  stage manifest
  if ! "$BOSCH_PYTHON" "${SCRIPTS}/build_manifest.py" \
      --run-dir "$RUN_DIR" \
      --prompt-file "$RUN_DIR/prompt.txt" \
      --themes-file "$RUN_DIR/themes.json" \
      --direction-file "$RUN_DIR/direction.json" \
      --alt-file "$RUN_DIR/alt.txt" \
      --caption-file "$RUN_DIR/caption.md" \
      --meta-file "$RUN_DIR/themes-meta.json" \
      --provider "openclaw infer image generate ($USED_IMAGE_MODEL)" >> "$LOGFILE" 2>&1; then
    CRON_NOTES="failed: manifest build"
    exit 1
  fi

}

if [[ $NEXT == generate ]]; then
  RUN_DIR="$RUNS_ROOT/$(date +%F-%H%M%S)"
  mkdir -p "$RUNS_ROOT"
  mkdir "$RUN_DIR"
  log "starting $RUN_DIR"
  prepare_edition
else
  [[ $NEXT =~ ^${TODAY}-[0-9]{6}$ ]] || exit 1
  RUN_DIR="$RUNS_ROOT/$NEXT"
  stage resume-publication
  log "reusing $RUN_DIR"
  (cd "$RUN_DIR" && sha256sum -c publish-ready.sha256) >> "$LOGFILE" 2>&1
  USED_IMAGE_MODEL=$(jq -er '.model | select(type == "string" and length > 0)' "$RUN_DIR/publish-ready.json")
  THEME_SOURCE=$(jq -er '.themeSource | select(. == "model")' "$RUN_DIR/themes-meta.json")
  "$BOSCH_PYTHON" "$SCRIPTS/validate_image.py" --run-dir "$RUN_DIR" >> "$LOGFILE" 2>&1
fi
stage verify-themes
if ! "$BOSCH_PYTHON" "${SCRIPTS}/format_themes_message.py" \
    --run-dir "$RUN_DIR" \
    --date "$TODAY" \
    --output "$RUN_DIR/themes-message.txt" >> "$LOGFILE" 2>&1; then
  CRON_NOTES="failed: theme message formatting"
  exit 1
fi

if [[ $NEXT == generate ]]; then
  (cd "$RUN_DIR" && sha256sum image.png themes.json themes-meta.json chartbeat.json manifest.json alt.txt caption.md direction.json > publish-ready.sha256)
  jq -n --arg model "$USED_IMAGE_MODEL" '{model:$model}' > "$RUN_DIR/publish-ready.json.tmp"
  mv "$RUN_DIR/publish-ready.json.tmp" "$RUN_DIR/publish-ready.json"
fi
stage publish
if ! flock -w 150 "$SITE_LOCK" "$BOSCH_PYTHON" "$SCRIPTS/publish_to_site.py" \
    --run-dir "$RUN_DIR" --repo "$SITE_REPO" --date "$TODAY" --model "$USED_IMAGE_MODEL" \
    --publish >> "$LOGFILE" 2>&1; then
  CRON_NOTES="failed: site publish; preserve $RUN_DIR and check Git before retry"
  exit 1
fi
PUBLISHED=true
LIVE_URL="$BOSCH_URL/${TODAY//-//}/"
log "pushed $LIVE_URL"

stage frame
FRAME_VELLUM_OK=0
if [[ -z "$FRAME_HOST" ]]; then
  echo "[$(date --iso-8601=seconds)] Frame disabled" >> "$LOGFILE"
  FRAME_STATUS="disabled"
else
  frame_attempt=0
  while [[ "$frame_attempt" -lt "$FRAME_ATTEMPTS" ]]; do
    frame_attempt=$(( frame_attempt + 1 ))
    echo "[$(date --iso-8601=seconds)] Frame vellum edit attempt ${frame_attempt}/${FRAME_ATTEMPTS}" >> "$LOGFILE"
    if (( SECONDS > 2700 - 1250 )); then FRAME_STATUS='vellum deferred: time limit'; log "$FRAME_STATUS"; break; fi
    if timeout -k 5 620 "$BOSCH_PYTHON" "${SCRIPTS}/generate_frame_vellum.py" \
        --source "$RUN_DIR/image.png" \
        --output "$RUN_DIR/frame-vellum.png" \
        --response "$RUN_DIR/frame-vellum-result.json" \
        --metadata "$RUN_DIR/frame-vellum.json" > "$RUN_DIR/vellum-attempt.log" 2>&1 \
      && "$BOSCH_PYTHON" "${SCRIPTS}/validate_image.py" --image "$RUN_DIR/frame-vellum.png" >> "$LOGFILE" 2>&1; then
      FRAME_VELLUM_OK=1
      break
    fi
    echo "[$(date --iso-8601=seconds)] Frame vellum edit attempt ${frame_attempt} failed" >> "$LOGFILE"
    tail -c 400 "$RUN_DIR/vellum-attempt.log" >> "$LOGFILE"
    if grep -q 'HTTP 429' "$RUN_DIR/vellum-attempt.log"; then
      FRAME_STATUS='vellum HTTP 429'
      notify -m 'Daily Bosch Frame edit returned HTTP 429: possible quota, billing, or rate limit. Preserving the color edition.' || log 'quota alert unavailable'
      break
    fi
    if (( frame_attempt < FRAME_ATTEMPTS )); then sleep 10; fi
  done
  if (( FRAME_VELLUM_OK == 0 )) && [[ $FRAME_STATUS == 'not attempted' ]]; then FRAME_STATUS='vellum generation failed'; fi
fi

show_art() {
  local source=$1 receipt=$2 label=$3 result content_id
  "$BOSCH_PYTHON" "$SCRIPTS/display_frame_art.py" --frame-cli "$FRAME_ART_CLI" --image "$source" \
    --host "$FRAME_HOST" --token-file "$FRAME_TOKEN_FILE" --matte "$FRAME_MATTE" --output "$receipt" \
    --attempts "$FRAME_ATTEMPTS" >> "$LOGFILE" 2>&1 || return 1
  result=$(jq -er .status "$receipt") || return 1
  content_id=$(jq -er '.contentId | select(type=="string" and length>0)' "$receipt") || return 1
  case $result in
    displayed) FRAME_STATUS="displayed $label ($content_id)" ;;
    uploaded-pending-display)
      FRAME_STATUS="$label uploaded; display pending TV availability"
      if ! mkdir -p "$(dirname "$FRAME_PENDING_FILE")" || ! cp "$receipt" "$FRAME_PENDING_FILE.tmp" ||
        ! mv "$FRAME_PENDING_FILE.tmp" "$FRAME_PENDING_FILE"; then
        FRAME_STATUS="$label uploaded; queue write failed ($content_id)"
      fi
      ;;
    *) return 1 ;;
  esac
}

if (( SECONDS > 2700 - 600 )); then
  FRAME_STATUS="${FRAME_STATUS}; Frame transfer deferred: time limit"
elif (( FRAME_VELLUM_OK )); then
  show_art "$RUN_DIR/frame-vellum.png" "$RUN_DIR/frame-art.json" vellum || FRAME_STATUS='vellum upload/display failed'
elif [[ $FRAME_STATUS == 'vellum generation failed' || $FRAME_STATUS == 'vellum HTTP 429' ]]; then
  reason=$FRAME_STATUS
  show_art "$RUN_DIR/image.png" "$RUN_DIR/frame-art-fallback.json" 'color fallback' || FRAME_STATUS='color fallback upload failed'
  FRAME_STATUS="$reason; $FRAME_STATUS"
fi
"$BOSCH_PYTHON" "$SCRIPTS/record_frame_artifact.py" --run-dir "$RUN_DIR" --status "$FRAME_STATUS" >> "$LOGFILE" 2>&1 || log 'Frame manifest update failed'
log "$FRAME_STATUS"

stage telegram
THEMES_MESSAGE=$(<"$RUN_DIR/themes-message.txt")
PUBLISHED_MSG="Daily Bosch for $TODAY published (themes: $THEME_SOURCE).
$LIVE_URL
Frame: $FRAME_STATUS.

$THEMES_MESSAGE"
if [[ -z $TELEGRAM_TARGET ]]; then
  TELEGRAM_STATUS=disabled
elif notify_image "$RUN_DIR/image.png" "$PUBLISHED_MSG"; then
  TELEGRAM_STATUS=delivered
else
  TELEGRAM_STATUS=failed
  log 'Telegram send failed or timed out; verify before resending'
fi
# Pixel retention is handled by the dedicated archive job. Never remove whole runs here.
STAGE=complete
CRON_NOTES="published ${RUN_DIR##*/}; themes=$THEME_SOURCE; frame=$FRAME_STATUS; telegram=$TELEGRAM_STATUS"
jq -cn --arg run "$RUN_DIR" --arg themes "$THEME_SOURCE" --arg url "$LIVE_URL" --arg frame "$FRAME_STATUS" --arg telegram "$TELEGRAM_STATUS" \
  '{ok:true,run_dir:$run,themeSource:$themes,published:true,liveUrl:$url,frame:$frame,telegram:$telegram}'
