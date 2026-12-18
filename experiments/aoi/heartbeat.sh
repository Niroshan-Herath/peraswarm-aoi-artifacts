#!/usr/bin/env bash
# Writes the wall-clock time every 5 s to <data>/heartbeat.log, so host pauses (sleep,
# suspended VM) show up as gaps; analysis/collect.py excludes runs that overlap one.
data=${PXEXP:-$HOME/pxexp}
while true; do
  date -u +%s.%N >> "$data/heartbeat.log"
  sleep 5
done
