#!/usr/bin/env bash
# Launch (or reuse) a VISIBLE, persistent Chrome that the user can also interact with
# (solve CAPTCHAs, log in, etc.) and that agents can drive over CDP on port 9222.
#
# Usage: bash <skill_dir>/scripts/browser_start.sh
#        bash <skill_dir>/scripts/browser_start.sh stop
#
# Optional env overrides:
#   JOB_AUTOMATION_ROOT="<workspace root>"  (default: current working directory)
#   CDP_PORT=9222
#   BROWSER_PROFILE="$WORKSPACE_ROOT/.browser-profile"
#   CHROME_BIN="/path/to/chrome-or-edge"   (useful on a new PC with a non-standard install path)
set -euo pipefail

WORKSPACE_ROOT="${JOB_AUTOMATION_ROOT:-$PWD}"
PORT="${CDP_PORT:-9222}"
PROFILE="${BROWSER_PROFILE:-$WORKSPACE_ROOT/.browser-profile}"
URL="http://127.0.0.1:$PORT/json/version"

if [ "${1:-}" = "stop" ]; then
  # Ask the browser to close over CDP
  curl -s "http://127.0.0.1:$PORT/json/close/$(curl -s http://127.0.0.1:$PORT/json/list | python -c 'import sys,json;print(json.load(sys.stdin)[0]["id"])' 2>/dev/null || true)" > /dev/null 2>&1 || true
  taskkill //IM chrome.exe //F > /dev/null 2>&1 || true
  echo "Chrome stopped"
  exit 0
fi

if curl -s "$URL" > /dev/null 2>&1; then
  echo "Chrome already running on CDP port $PORT"
  exit 0
fi

# 1) Explicit CHROME_BIN override
CHROME="${CHROME_BIN:-}"
if [ -n "$CHROME" ]; then
  if [ ! -x "$CHROME" ] && command -v cygpath > /dev/null 2>&1; then
    CHROME="$(cygpath -u "$CHROME" 2>/dev/null || printf '%s' "$CHROME")"
  fi
  if [ ! -x "$CHROME" ]; then
    echo "CHROME_BIN is not executable: $CHROME" >&2
    exit 1
  fi
fi

# 2) Auto-detect common Chrome/Edge locations
if [ -z "$CHROME" ]; then
  if command -v cygpath > /dev/null 2>&1 && [ -n "${LOCALAPPDATA:-}" ]; then
    LOCAL_CHROME="$(cygpath -u "$LOCALAPPDATA" 2>/dev/null || printf '%s' "$LOCALAPPDATA")/Google/Chrome/Application/chrome.exe"
  else
    LOCAL_CHROME="$HOME/AppData/Local/Google/Chrome/Application/chrome.exe"
  fi
  for cand in \
    "/c/Program Files/Google/Chrome/Application/chrome.exe" \
    "/c/Program Files (x86)/Google/Chrome/Application/chrome.exe" \
    "$LOCAL_CHROME" \
    "/c/Program Files/Microsoft/Edge/Application/msedge.exe" \
    "/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe" \
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"; do
    if [ -x "$cand" ]; then
      CHROME="$cand"
      break
    fi
  done
  if [ -z "$CHROME" ]; then
    for cmd in google-chrome google-chrome-stable chromium chromium-browser microsoft-edge; do
      if command -v "$cmd" > /dev/null 2>&1; then
        CHROME="$(command -v "$cmd")"
        break
      fi
    done
  fi
fi
if [ -z "$CHROME" ] || [ ! -x "$CHROME" ]; then
  echo "No Chrome/Edge found. Install Google Chrome or Microsoft Edge, or set CHROME_BIN=/path/to/browser" >&2
  exit 1
fi

mkdir -p "$PROFILE"
if command -v cygpath > /dev/null 2>&1; then
  WIN_PROFILE="$(cygpath -w "$PROFILE")"
else
  WIN_PROFILE="$PROFILE"
fi
LOG_FILE="${TMPDIR:-/tmp}/chrome-cdp.log"
(nohup "$CHROME" \
  --remote-debugging-port="$PORT" \
  --user-data-dir="$WIN_PROFILE" \
  --no-first-run \
  --no-default-browser-check \
  --start-maximized \
  --disable-features=Translate \
  about:blank > "$LOG_FILE" 2>&1 &)

for i in $(seq 1 30); do
  if curl -s "$URL" > /dev/null 2>&1; then
    echo "Chrome ready on CDP port $PORT (profile: $WIN_PROFILE)"
    exit 0
  fi
  sleep 1
done
echo "Chrome failed to start; see $LOG_FILE" >&2
exit 1
