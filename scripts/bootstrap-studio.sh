#!/bin/zsh
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
"${PYTHON:-python3.12}" -m venv .venv/studio
.venv/studio/bin/python -m pip install --constraint constraints-release.txt ".[test]"
.venv/studio/bin/python -m playwright install chromium
echo "Native Studio bootstrap complete. Start Studio with: zsh scripts/studioctl restart"
