#!/usr/bin/env bash
# Run the Member 2 (clock sync) experiments with REAL Linux netem inside Docker.
# Works on macOS / Linux / Windows-with-WSL via Docker (its Linux kernel has
# sch_netem).  The container has its own network namespace, so netem on its
# "lo" never touches the host.  Results land in ./results/ (repo bind-mounted).
#
#   bash scripts/run_member2_in_docker.sh                  # 5 runs x 50 commands
#   RUNS=1 COMMANDS=5 bash scripts/run_member2_in_docker.sh  # quick check
# Windows PowerShell: scripts\run_member2_in_docker.ps1
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
command -v docker >/dev/null || { echo "Docker not found. Install Docker Desktop and start it."; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker is not running. Open Docker Desktop and wait until it says 'running'."; exit 1; }
IMAGE=${IMAGE:-python:3.12-slim}
echo "Starting $IMAGE with NET_ADMIN (netem) ..."
# The run happens on the container's own disk (/tmp/work): logging through the
# bind mount is slow enough to distort timestamps.  Results are copied back.
docker run --rm --cap-add NET_ADMIN --cap-add NET_RAW \
  -e RUNS="${RUNS:-5}" -e COMMANDS="${COMMANDS:-50}" -e SEED="${SEED:-1}" \
  -e ASYM_RUNS="${ASYM_RUNS:-2}" \
  -v "$ROOT":/work -w /work "$IMAGE" bash -c '
    echo "installing iproute2 + tcpdump in the container ..."
    apt-get update -qq >/dev/null && apt-get install -y -qq iproute2 tcpdump procps iputils-ping >/dev/null
    echo "container kernel: $(uname -r)"
    mkdir -p /tmp/work/results
    cp -r /work/kairos /work/scripts /work/tests /work/run_baseline.py /tmp/work/
    tr -d "\r" < /tmp/work/scripts/run_member2_experiments.sh > /tmp/run_member2.sh
    KAIROS_ROOT=/tmp/work bash /tmp/run_member2.sh; s=$?
    mkdir -p /work/results && cp -r /tmp/work/results/member2_* /work/results/
    chown -R '"$(id -u):$(id -g)"' /work/results
    echo "results copied to $(basename /work)/results"; exit $s'
