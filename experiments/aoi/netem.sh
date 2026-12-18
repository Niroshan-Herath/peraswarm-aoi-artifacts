#!/usr/bin/env bash
# Emulates the virtual robots' access link of stack k (stack.sh) with Linux netem: on the
# broker's interface for traffic from the robot listener (broker -> robots, source port
# 1884) and on the backend's interface for traffic to it (robots -> broker, destination port
# 1884). The backend's own connection to the broker (port 1883) and everything else pass
# unimpaired. The same netem arguments apply in each direction.
#
#   netem.sh <k> set "<netem arguments>"    e.g. "delay 100ms", "delay 5ms loss 5%"
#   netem.sh <k> clear
#   netem.sh <k> stats                       queue statistics of both directions (JSON)
set -euo pipefail

k=$1
action=$2
args=${3:-}
ROBOT_PORT=1884

nsexec() { sudo nsenter -t "$(docker inspect -f '{{.State.Pid}}' "$1")" -n "${@:2}"; }

configure() { # container, u32 match field (sport|dport)
  local c=$1 field=$2
  nsexec "$c" tc qdisc del dev eth0 root 2>/dev/null || true
  [ "$action" = clear ] && return 0
  # Band 4 (1:4) only receives the robot-link packets matched by the filter
  nsexec "$c" tc qdisc add dev eth0 root handle 1: prio bands 4 priomap 1 2 2 2 1 2 0 0 1 1 1 1 1 1 1 1
  # shellcheck disable=SC2086
  nsexec "$c" tc qdisc add dev eth0 parent 1:4 handle 40: netem $args
  nsexec "$c" tc filter add dev eth0 protocol ip parent 1: prio 1 u32 match ip "$field" $ROBOT_PORT 0xffff flowid 1:4
}

case $action in
  set)
    [ -n "$args" ] || { echo "netem arguments needed" >&2; exit 2; }
    configure "px$k-mq" sport
    configure "px$k-api" dport
    ;;
  clear)
    configure "px$k-mq" sport
    configure "px$k-api" dport
    ;;
  stats)
    printf '{"down":'
    nsexec "px$k-mq" tc -j -s qdisc show dev eth0
    printf ',"up":'
    nsexec "px$k-api" tc -j -s qdisc show dev eth0
    printf '}\n'
    ;;
  *) echo "usage: $0 <k> set \"<netem args>\" | clear | stats" >&2; exit 2 ;;
esac
