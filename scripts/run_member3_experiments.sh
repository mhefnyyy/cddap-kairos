#!/usr/bin/env bash
# Member 3 experiments, one command (Linux only; needs sudo for netem + tcpdump).
#
#   bash scripts/run_member3_experiments.sh
#
# 1. unit tests
# 2. controlled late-arrival test (no impairment)
# 3. high-jitter scenario: netem "delay 40ms 20ms" on lo, 4 clients,
#    5 runs x 50 commands, 500 ms lead, tolerance 25 ms, PCAP per run
# 4. controlled late-arrival test again under high jitter
# 5. aggregate tables, environment record, one .tar.gz to send back
#
# netem is ALWAYS cleared on exit, including Ctrl-C and failures.
# Options (env vars): RUNS=5 COMMANDS=50 SEED=1 IFACE=lo
#   MODE=netem  (default on Linux) kernel netem on IFACE, the graded method
#   MODE=proxy  (default on macOS) no netem: scripts/jitter_proxy.py adds the
#               same 40±20 ms uniform delay to every packet in user space.
#               Label these results "application-level jitter emulation".
#   MODE=none / NO_NETEM=1  dry run without impairment, for testing
#   PCAP=0      skip tcpdump (then no sudo is needed in proxy mode)
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
RUNS=${RUNS:-5}; COMMANDS=${COMMANDS:-50}; SEED=${SEED:-1}; IFACE=${IFACE:-lo}
NO_NETEM=${NO_NETEM:-0}
if [ -z "${MODE:-}" ]; then
  if [ "$NO_NETEM" = 1 ]; then MODE=none
  elif [ "$(uname -s)" = Linux ]; then MODE=netem
  else MODE=proxy; fi
fi
[ "$MODE" != netem ] && NO_NETEM=1
PCAP=${PCAP:-1}
[ "$MODE" = proxy ] && [ "$(uname -s)" = Darwin ] && [ "$IFACE" = lo ] && IFACE=lo0
PROXY_PID=""
PY=${PY:-python3}
STAMP=$(date +%Y%m%d-%H%M%S)
OUT="$ROOT/results/member3_$STAMP"
mkdir -p "$OUT"
LOG="$OUT/run_log.txt"
exec > >(tee -a "$LOG") 2>&1

if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi

clear_netem() {
  if [ -n "$PROXY_PID" ]; then kill "$PROXY_PID" 2>/dev/null; wait "$PROXY_PID" 2>/dev/null; PROXY_PID=""; fi
  [ "$NO_NETEM" = 1 ] && return
  $SUDO tc qdisc del dev "$IFACE" root 2>/dev/null || true
  echo "[cleanup] netem cleared on $IFACE"
}
trap clear_netem EXIT INT TERM

echo "== KAIROS/1 Member 3 experiments, $STAMP =="
# ---- preflight -------------------------------------------------------------
if [ "$NO_NETEM" != 1 ]; then
  [ "$(uname -s)" = Linux ] || { echo "ERROR: netem needs Linux (use a Linux VM)."; exit 1; }
  for t in tc tcpdump; do
    command -v $t >/dev/null || { echo "ERROR: '$t' missing. CentOS/Fedora: sudo dnf install -y iproute-tc tcpdump   Ubuntu: sudo apt install -y iproute2 tcpdump"; exit 1; }
  done
  if [ -n "$SUDO" ]; then $SUDO -v || exit 1; fi
  if ! $SUDO modprobe sch_netem 2>/dev/null; then
    echo "sch_netem kernel module missing, installing the extra kernel modules package"
    if command -v dnf >/dev/null; then
      $SUDO dnf install -y "kernel-modules-extra-$(uname -r)"
    else
      $SUDO apt-get install -y "linux-modules-extra-$(uname -r)"
    fi
    $SUDO modprobe sch_netem || { echo "ERROR: cannot load sch_netem. If dnf said the package"\
" was not found, run: sudo dnf update -y kernel && sudo reboot, then re-run this script."; exit 1; }
  fi
fi

{
  echo "date: $(date "+%Y-%m-%dT%H:%M:%S%z")"
  echo "uname: $(uname -a)"
  echo "python: $($PY --version 2>&1)"
  echo "git: $(git rev-parse HEAD 2>/dev/null) $(git status --porcelain 2>/dev/null | wc -l) dirty files"
  echo "tc: $(tc -V 2>/dev/null)"
  echo "tcpdump: $(tcpdump --version 2>&1 | head -1)"
  echo "mode: $MODE  iface: $IFACE  runs: $RUNS  commands: $COMMANDS  seed: $SEED  pcap: $PCAP"
  if [ "$MODE" = proxy ]; then echo "delay randomness: jitter_proxy.py seeded with --seed $SEED"
  else echo "netem randomness: kernel PRNG (not seeded by --seed; application seed only controls skews/leads)"; fi
} > "$OUT/environment.txt"
cat "$OUT/environment.txt"

STATUS=0
# ---- 1. unit tests ---------------------------------------------------------
echo; echo "== 1/4 unit tests =="
$PY -m unittest discover -s tests > "$OUT/unit_tests.txt" 2>&1 \
  && echo "unit tests: OK" || { echo "unit tests: FAILED (see unit_tests.txt)"; STATUS=1; }
tail -3 "$OUT/unit_tests.txt"

# ---- 2. late arrival, no impairment ----------------------------------------
echo; echo "== 2/4 controlled late-arrival test (no impairment) =="
$PY scripts/late_arrival_test.py --outdir "$OUT/late_arrival" | tail -2 || STATUS=1

# ---- 3. high jitter --------------------------------------------------------
echo; echo "== 3/4 high jitter: $RUNS runs x $COMMANDS commands =="
mkdir -p "$OUT/high_jitter"
PCAP_ARGS=(); RUNNER=("$PY"); PORT_ARGS=(); LATE_JITTER=()
if [ "$MODE" = netem ]; then
  echo "+ tc qdisc add dev $IFACE root netem delay 40ms 20ms" | tee "$OUT/high_jitter/netem_commands.txt"
  $SUDO bash scripts/netem.sh apply "$IFACE" high_jitter | tee -a "$OUT/high_jitter/netem_commands.txt"
elif [ "$MODE" = proxy ]; then
  PXCMD=("$PY" scripts/jitter_proxy.py --listen 5600 --upstream 127.0.0.1:5700
         --delay-ms 40 --jitter-ms 20 --seed "$SEED" --log "$OUT/high_jitter/proxy_delays.csv")
  echo "+ ${PXCMD[*]}   (application-level emulation of netem delay 40ms 20ms)" \
    | tee "$OUT/high_jitter/netem_commands.txt"
  "${PXCMD[@]}" > "$OUT/high_jitter/proxy.log" 2>&1 &
  PROXY_PID=$!
  sleep 1
  PORT_ARGS=(--port 5600 --server-port 5700)
  LATE_JITTER=(--jitter-delay-ms 40 --jitter-ms 20)
else
  echo "(dry run: no impairment)" | tee "$OUT/high_jitter/netem_commands.txt"
fi
if [ "$MODE" != none ] && [ "$PCAP" = 1 ]; then
  PCAP_ARGS=(--pcap --capture-if "$IFACE")
  RUNNER=($SUDO env "PATH=$PATH" "$PY")
  if [ -n "$SUDO" ]; then $SUDO -v || exit 1; fi
fi
CMD=(run_baseline.py --clients 4 --commands "$COMMANDS" --repeat "$RUNS" --seed "$SEED"
     --lead-ms 500 --tolerance-ms 25 ${PORT_ARGS[@]+"${PORT_ARGS[@]}"}
     ${PCAP_ARGS[@]+"${PCAP_ARGS[@]}"} --results-root "$OUT/high_jitter")
echo "+ ${CMD[*]}" | tee "$OUT/high_jitter/command_line.txt"
"${RUNNER[@]}" "${CMD[@]}" | grep -E "^=== run|RESULT|SUMMARY|seed=|worst-case|SCENARIO" \
  || STATUS=1

# ---- 4. late arrival under high jitter ---------------------------------------
echo; echo "== 4/4 controlled late-arrival test under high jitter =="
$PY scripts/late_arrival_test.py ${LATE_JITTER[@]+"${LATE_JITTER[@]}"} \
  --outdir "$OUT/late_arrival_high_jitter" | tail -2 || STATUS=1
clear_netem

# ---- aggregate + bundle ------------------------------------------------------
[ -n "$SUDO" ] && [ "$MODE" != none ] && [ "$PCAP" = 1 ] && $SUDO chown -R "$(id -u):$(id -g)" "$OUT"
echo; echo "== summary =="
$PY scripts/summarize_runs.py "$OUT/high_jitter" --tolerance-ms 25 --name "High jitter (delay 40ms 20ms, mode=$MODE)" \
  | tee "$OUT/SUMMARY.md"
for d in late_arrival late_arrival_high_jitter; do
  echo "### $d" >> "$OUT/SUMMARY.md"
  echo '```json' >> "$OUT/SUMMARY.md"; cat "$OUT/$d/summary.json" >> "$OUT/SUMMARY.md"
  echo '```' >> "$OUT/SUMMARY.md"
done
tar -czf "$OUT.tar.gz" -C "$ROOT/results" "member3_$STAMP"
echo
echo "DONE. Send this file back:  $OUT.tar.gz  ($(du -h "$OUT.tar.gz" | cut -f1))"
exit $STATUS
