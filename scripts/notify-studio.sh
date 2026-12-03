#!/bin/zsh
# notify-studio.sh — push one agent-session event to Studio's loopback /events.
#
# Usage: notify-studio.sh <harness> <session-id> <kind> [model] [session-name]
#
# kind is one of: session_start | waiting | resumed | done | session_stop.
# The target port comes from THERMALRIGHT_STUDIO_PORT (default 8910, Studio's
# canonical port). Exits non-zero if the POST fails. Fields are owner-supplied
# and quoted naively; no jq dependency.
set -euo pipefail

if [[ $# -lt 3 || $# -gt 5 ]]; then
  echo "usage: notify-studio.sh <harness> <session-id> <kind> [model] [session-name]" >&2
  exit 2
fi

harness="$1"
session_id="$2"
kind="$3"
model="${4:-}"
session_name="${5:-}"
port="${THERMALRIGHT_STUDIO_PORT:-8910}"

payload="\"harness\": \"${harness}\""
if [[ -n "$model" ]]; then
  payload+=", \"model\": \"${model}\""
fi
if [[ -n "$session_name" ]]; then
  payload+=", \"session_name\": \"${session_name}\""
fi

body="{\"source_id\": \"agent:${harness}:${session_id}\", \"kind\": \"${kind}\", \"payload\": {${payload}}}"

curl -fsS -X POST -H "Content-Type: application/json" \
  -d "$body" "http://127.0.0.1:${port}/events" >/dev/null
