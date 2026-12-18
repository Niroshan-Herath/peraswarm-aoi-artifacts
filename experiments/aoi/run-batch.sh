#!/usr/bin/env bash
# Plans and runs a batch of experiments on the stacks, resumably.
#   run-batch.sh <batch name> <stacks> <experiment>...
# Writes ~/pxexp/plan-<batch>.jsonl and logs to ~/pxexp/runner-<batch>.log.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
data=${PXEXP:-$HOME/pxexp}
name=$1
stacks=$2
shift 2
mkdir -p "$data"
node "$here/plan.mjs" "$@" > "$data/plan-$name.jsonl"
echo "$(date -u +%T) batch $name: $(wc -l < "$data/plan-$name.jsonl") jobs ($*)" >> "$data/runner-$name.log"
node "$here/runner.mjs" --plan "$data/plan-$name.jsonl" --stacks "$stacks" --data "$data" >> "$data/runner-$name.log" 2>&1
