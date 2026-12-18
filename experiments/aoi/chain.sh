#!/usr/bin/env bash
# Waits for any running runner.mjs to finish, then runs the next batch.
#   chain.sh <batch name> <stacks> <experiment>...
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
while pgrep -f "runner.mjs" >/dev/null; do sleep 20; done
exec bash "$here/run-batch.sh" "$@"
