#!/usr/bin/env bash
# Isolated PeraSwarm stacks for the communication experiments (experiments/aoi/README.md).
#
# Stack k = its own EMQX broker (px<k>-mq) and backend (px<k>-api) on fixed CPUs, plus one
# shared PostgreSQL (px-db, a database per stack; it is only used between runs). The
# backend's own MQTT connection uses the broker's default listener (1883); the virtual
# robots' connections use a second listener (1884), so netem.sh can emulate the robots'
# access link alone, on a real broker and a real TCP stack.
#
#   stack.sh up <K>     start (or restart) stacks 1..K
#   stack.sh down <K>   remove stacks 1..K and the database
#   stack.sh status
#
# ROBOT_PORT=1883 also publishes stack k's robot listener on all of the host's addresses, at
# port ROBOT_PORT + k - 1, so that real devices on the LAN can connect like the virtual
# robots do (the link measurements, experiments/hw/e7.py).
set -euo pipefail

NET=pxnet
API_IMAGE=${API_IMAGE:-peraswarm/backend:paper}
MQ_IMAGE=${MQ_IMAGE:-emqx:5.8.8}  # the paper's runs; a first version of the study used emqx:5.0 (5.0.26)
DATA=${PXEXP:-$HOME/pxexp}
cmd=${1:-status}
K=${2:-1}

# CPU 0: database, runner and the rest of the system; then three CPUs per stack
cpus_api() { echo "$((3 * $1 - 2)),$((3 * $1 - 1))"; }
cpu_mq() { echo "$((3 * $1))"; }

up() {
  mkdir -p "$DATA"
  docker network inspect $NET >/dev/null 2>&1 || docker network create $NET >/dev/null
  if ! docker container inspect px-db >/dev/null 2>&1; then
    docker run -d --name px-db --network $NET --cpuset-cpus 0 \
      -e POSTGRES_USER=px -e POSTGRES_PASSWORD=px -e POSTGRES_DB=px postgres:16-alpine >/dev/null
  fi
  until docker exec px-db pg_isready -U px >/dev/null 2>&1; do sleep 1; done
  sleep 2
  for k in $(seq 1 "$K"); do
    docker exec px-db psql -U px -tAc "SELECT 1 FROM pg_database WHERE datname='px$k'" | grep -q 1 \
      || docker exec px-db psql -U px -qc "CREATE DATABASE px$k"
    docker rm -f "px$k-mq" "px$k-api" >/dev/null 2>&1 || true
    robot_port=()
    if [ -n "${ROBOT_PORT:-}" ]; then robot_port=(-p "0.0.0.0:$((ROBOT_PORT + k - 1)):1884"); fi
    docker run -d --name "px$k-mq" --network $NET --cpuset-cpus "$(cpu_mq "$k")" \
      "${robot_port[@]}" \
      -e EMQX_LISTENERS__TCP__ROBOTS__BIND=0.0.0.0:1884 \
      "$MQ_IMAGE" >/dev/null
    mkdir -p "$DATA/stack$k/uploads/traces"
    chmod 777 "$DATA/stack$k/uploads" "$DATA/stack$k/uploads/traces"
    docker run -d --init --name "px$k-api" --network $NET --cpuset-cpus "$(cpus_api "$k")" \
      -p "127.0.0.1:$((3100 + k)):3000" \
      -v "$DATA/stack$k/uploads:/app/uploads" \
      -e DATABASE_URL="postgresql://px:px@px-db:5432/px$k" \
      -e MQTT_BROKER_URL="mqtt://px$k-mq:1883" \
      -e VIRTUAL_ROBOT_MQTT_URL="mqtt://px$k-mq:1884" \
      -e JWT_SECRET="$(head -c 24 /dev/urandom | base64)" \
      -e FRONTEND_URL=http://localhost -e PORT=3000 \
      "$API_IMAGE" >/dev/null
  done
  for k in $(seq 1 "$K"); do
    printf 'stack %s: ' "$k"
    for _ in $(seq 1 120); do
      if curl -fsS "http://127.0.0.1:$((3100 + k))/health" >/dev/null 2>&1; then break; fi
      sleep 1
    done
    curl -fsS "http://127.0.0.1:$((3100 + k))/api/health/services" 2>/dev/null || curl -fsS "http://127.0.0.1:$((3100 + k))/health"
    echo
  done
}

down() {
  for k in $(seq 1 "$K"); do docker rm -f "px$k-mq" "px$k-api" >/dev/null 2>&1 || true; done
  docker rm -f px-db >/dev/null 2>&1 || true
}

status() {
  docker ps --filter name=px --format '{{.Names}}\t{{.Status}}\t{{.Ports}}'
  docker stats --no-stream --format '{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}' $(docker ps -q --filter name=px) 2>/dev/null || true
}

case $cmd in
  up) up ;;
  down) down ;;
  status) status ;;
  *) echo "usage: $0 up|down|status [K]" >&2; exit 2 ;;
esac
