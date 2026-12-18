#!/usr/bin/env bash
# Run the Member 3 experiments with REAL Linux netem inside a Docker container.
# Works on macOS / Windows via Docker Desktop (its Linux kernel has sch_netem).
# The container gets its own network namespace, so netem on its "lo" only
# affects this experiment, never the host.  Results land in ./results/ on
# the host (the repo is bind-mounted).
#
#   bash scripts/run_in_docker.sh                # 5 runs x 50 commands
#   RUNS=1 COMMANDS=5 bash scripts/run_in_docker.sh   # quick check
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
command -v docker >/dev/null || { echo "Docker not found. Install Docker Desktop and start it."; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker is not running. Open Docker Desktop and wait until it says 'running'."; exit 1; }
IMAGE=${IMAGE:-python:3.12-slim}
echo "Starting $IMAGE with NET_ADMIN (netem) ..."
docker run --rm --cap-add NET_ADMIN --cap-add NET_RAW \
  -e RUNS="${RUNS:-5}" -e COMMANDS="${COMMANDS:-50}" -e SEED="${SEED:-1}" -e MODE=netem \
  -v "$ROOT":/work -w /work "$IMAGE" bash -c '
    set -e
    echo "installing iproute2 + tcpdump in the container ..."
    apt-get update -qq >/dev/null && apt-get install -y -qq iproute2 tcpdump git procps >/dev/null
    git config --global --add safe.directory /work
    echo "container kernel: $(uname -r)"
    bash scripts/run_member3_experiments.sh
    chown -R '"$(id -u):$(id -g)"' results'
