#!/usr/bin/env bash
# Waits until a line matching the pattern appears in the log, then prints it.
#   wait-log.sh <log file> <pattern>
until grep -q -E "$2" "$1" 2>/dev/null; do sleep 20; done
grep -E "$2" "$1" | tail -n 1
