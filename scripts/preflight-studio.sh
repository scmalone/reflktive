#!/bin/zsh
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
repo="$(git -C "$root" rev-parse --show-toplevel)"
cd "$root"
test "$(git -C "$repo" branch --show-current)" = main
test -z "$(git -C "$repo" status --porcelain)"
test "$(git -C "$repo" rev-parse HEAD)" = "$(git -C "$repo" rev-parse '@{upstream}')"
python="${THERMALRIGHT_STUDIO_PYTHON:-$root/.venv/studio/bin/python}"
test -x "$python"
"$python" -m pytest studio/tests -q
echo "preflight passed: canonical pushed main, clean project tree, pinned runtime, tests"
