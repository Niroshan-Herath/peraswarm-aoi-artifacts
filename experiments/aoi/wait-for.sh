#!/usr/bin/env bash
# Waits until no process matches the pattern, e.g. wait-for.sh apt-get
while pgrep -f "$1" >/dev/null; do sleep 15; done
echo "no more $1"
