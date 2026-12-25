#!/usr/bin/env bash
# Run the whole Phase 2 test matrix with REAL Linux netem inside Docker
# (macOS, Linux, or Windows with WSL / Git Bash).  The container has its own network
# namespace, so netem on its "lo" never touches your computer's network.
#
#   bash scripts/run_experiments_in_docker.sh                       # full matrix, about 25 min
#   bash scripts/run_experiments_in_docker.sh --runs 1 --commands 5 # quick check, about 1 min
#
# All arguments are passed on to run_experiments.py.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
command -v docker >/dev/null || { echo "Docker not found. Install Docker Desktop and start it."; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker is not running. Open Docker Desktop and wait until it says 'running'."; exit 1; }
IMAGE=${IMAGE:-python:3.12-slim}
[ $# -gt 0 ] || set -- --supplementary
COMMIT="$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || true)"
mkdir -p "$ROOT/results"
# The run happens on the container's own disk: logging through the bind mount is slow
# enough to distort timestamps.  The results are copied back at the end, also on failure.
docker run --rm --cap-add NET_ADMIN --cap-add NET_RAW -e KAIROS_GIT_COMMIT="$COMMIT" \
  -v "$ROOT":/repo "$IMAGE" bash -c '
    apt-get update -qq >/dev/null && apt-get install -y -qq iproute2 tcpdump >/dev/null
    mkdir -p /tmp/work/results
    cp -r /repo/kairos /repo/scripts /repo/tests /repo/*.py /tmp/work/
    cd /tmp/work
    python3 -m unittest discover -s tests > results/unit_tests.txt 2>&1; tail -1 results/unit_tests.txt
    python3 -u run_experiments.py "$@"; s=$?
    for d in results/matrix_*; do cp results/unit_tests.txt "$d"/; done
    cp -r results/matrix_* /repo/results/
    chown -R '"$(id -u):$(id -g)"' /repo/results/matrix_* 2>/dev/null
    exit $s' _ "$@"
