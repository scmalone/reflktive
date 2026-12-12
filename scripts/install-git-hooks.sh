#!/bin/sh
# Point this checkout at the tracked hooks. Run once per clone.
set -eu
cd "$(git rev-parse --show-toplevel)"
git config core.hooksPath .githooks
echo "Git hooks installed: core.hooksPath=.githooks"
