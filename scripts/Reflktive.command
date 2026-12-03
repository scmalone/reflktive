#!/bin/zsh
# Double-click from Finder (or run with start, stop, open, or status) to
# control the canonical local Reflktive runtime.
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
studioctl="$root/scripts/studioctl"
url="http://127.0.0.1:${THERMALRIGHT_STUDIO_PORT:-8910}/"
log_path="${THERMALRIGHT_STUDIO_LOG:-/private/tmp/thermalright-studio.log}"

alert() {
  osascript - "$1" <<'APPLESCRIPT'
on run argv
  display alert "Reflktive" message (item 1 of argv) as critical
end run
APPLESCRIPT
}

notice() {
  osascript - "$1" <<'APPLESCRIPT'
on run argv
  display notification (item 1 of argv) with title "Reflktive"
end run
APPLESCRIPT
}

choose_action() {
  osascript <<'APPLESCRIPT'
set choice to choose from list {"Start Reflktive", "Stop Reflktive", "Open Reflktive", "Check Status"} with title "Reflktive" with prompt "What would you like to do?"
if choice is false then return "cancel"
return item 1 of choice
APPLESCRIPT
}

studio_is_healthy() {
  "$studioctl" status 2>&1 | grep -qx 'HTTP: healthy'
}

action="${1:-}"
if [[ -z "$action" ]]; then
  action="$(choose_action)"
fi

case "$action" in
  start|"Start Reflktive")
    "$studioctl" restart || true
    if studio_is_healthy; then
      open "$url"
      notice "Reflktive is running."
    else
      alert "Reflktive did not start. Its local log is at $log_path."
      exit 1
    fi
    ;;
  stop|"Stop Reflktive")
    if "$studioctl" stop; then
      notice "Reflktive is stopped."
    else
      alert "Reflktive did not stop. Run scripts/studioctl status from the project folder before retrying."
      exit 1
    fi
    ;;
  open|"Open Reflktive")
    if "$studioctl" status; then
      open "$url"
    else
      alert "Reflktive is not running. Choose Start Reflktive first."
      exit 1
    fi
    ;;
  status|"Check Status")
    if status_output="$("$studioctl" status 2>&1)"; then
      osascript - "$status_output" <<'APPLESCRIPT'
on run argv
  display dialog (item 1 of argv) with title "Reflktive" buttons {"OK"} default button "OK"
end run
APPLESCRIPT
    else
      alert "$status_output"
      exit 1
    fi
    ;;
  cancel) ;;
  *)
    print -u2 -- "Usage: ${0:t} [start|stop|open|status]"
    exit 64
    ;;
esac
