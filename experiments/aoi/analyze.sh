#!/usr/bin/env bash
# Runs the whole analysis: per-run table, divergence, and everything the paper shows
# (figures, tables, numbers.tex) into paper/.
#   analyze.sh [data dir]      (SKIP_COLLECT=1 reuses the existing runs.csv)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
data=${1:-${PXEXP:-$HOME/pxexp}}
py=${PYTHON:-$HOME/pxenv/bin/python}
paper="$here/../../paper"
cd "$here/analysis"
[ "${SKIP_COLLECT:-0}" = 1 ] || taskset -c 0 "$py" collect.py "$data" "$data/tables"
taskset -c 0 "$py" divergence.py "$data" "$data/tables/runs.csv" "$data/tables"
taskset -c 0 "$py" report.py "$data" "$data/tables" "$paper"
mkdir -p "$paper/data"
cp "$data/tables/"*.csv "$paper/data/"  # every derived table (the 30 MB divergence series stays out)
