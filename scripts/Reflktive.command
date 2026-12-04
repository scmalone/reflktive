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

open_log() {
  if [[ -f "$log_path" ]]; then
    open -a TextEdit "$log_path"
  else
    open -R "${log_path:h}"
  fi
}

show_start_failure() {
  local details="$1" choice
  if [[ "$details" == *STARTUP_TIMEOUT* || "$details" == *STARTUP_EXITED* ]]; then
    choice="$(osascript - "$details" "$log_path" <<'APPLESCRIPT'
on run argv
  set messageText to (item 1 of argv) & return & return & "Local log: " & (item 2 of argv)
  set result to display dialog messageText with title "Reflktive did not start" buttons {"Start Preview Only", "Open Log", "OK"} default button "OK" with icon stop
  return button returned of result
end run
APPLESCRIPT
)"
    case "$choice" in
      "Start Preview Only")
        if THERMALRIGHT_STUDIO_NO_PANEL=1 "$studioctl" restart; then
          open "$url"
          notice "Reflktive preview is running without panel output."
          return 0
        else
          alert "Preview-only start failed. Local log: $log_path"
          return 1
        fi
        ;;
      "Open Log") open_log ;;
    esac
  else
    choice="$(osascript - "$details" "$log_path" <<'APPLESCRIPT'
on run argv
  set messageText to (item 1 of argv) & return & return & "Local log: " & (item 2 of argv)
  set result to display dialog messageText with title "Reflktive did not start" buttons {"Open Log", "OK"} default button "OK" with icon stop
  return button returned of result
end run
APPLESCRIPT
)"
    [[ "$choice" == "Open Log" ]] && open_log
  fi
  return 1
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
    if start_output="$("$studioctl" restart 2>&1)"; then
      open "$url"
      notice "Reflktive is running."
    else
      if studio_is_healthy; then
        open "$url"
        notice "Reflktive is running."
        exit 0
      fi
      show_start_failure "$start_output"
      exit $?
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
    if studio_is_healthy; then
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
