#!/usr/bin/env bash
# Member 2 (clock synchronization) experiments, one command.
# Linux only for the netem part (needs root/sudo); inside Docker see
# scripts/run_member2_in_docker.sh (Mac/Linux) or .ps1 (Windows).
#
#   bash scripts/run_member2_experiments.sh
#
# 1. unit tests
# 2. Symmetric Delay (graded): netem "delay 50ms" on lo, 4 clients,
#    RUNS x COMMANDS, 500 ms lead, tolerance 15 ms, PCAP per run
# 3. ground-truth sync accuracy of those runs (sync_truth.py, summarize_runs.py)
# 4. supplementary Asymmetric Delay (80 ms there, 50 ms back) through
#    scripts/delay_proxy.py - netem on loopback cannot do per-direction delay
# 5. offline filter / window comparison (sync_eval.py)
# 6. environment record, SUMMARY.md, one .tar.gz to send back
#
# netem is ALWAYS cleared on exit, including Ctrl-C and failures.
# Options (env vars): RUNS=5 COMMANDS=50 SEED=1 IFACE=lo ASYM_RUNS=2
#                     NO_NETEM=1  (dry run without impairment, for testing)
set -uo pipefail

ROOT="${KAIROS_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$ROOT"
RUNS=${RUNS:-5}; COMMANDS=${COMMANDS:-50}; SEED=${SEED:-1}; IFACE=${IFACE:-lo}
ASYM_RUNS=${ASYM_RUNS:-2}
NO_NETEM=${NO_NETEM:-0}
PY=${PY:-python3}
STAMP=$(date +%Y%m%d-%H%M%S)
OUT="$ROOT/results/member2_$STAMP"
mkdir -p "$OUT"
LOG="$OUT/run_log.txt"
exec > >(tee -a "$LOG") 2>&1

if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi

clear_netem() {
  [ "$NO_NETEM" = 1 ] && return
  $SUDO tc qdisc del dev "$IFACE" root 2>/dev/null || true
  echo "[cleanup] netem cleared on $IFACE"
}
trap clear_netem EXIT INT TERM

echo "== KAIROS/1 Member 2 (clock sync) experiments, $STAMP =="
# ---- preflight -------------------------------------------------------------
if [ "$NO_NETEM" != 1 ]; then
  [ "$(uname -s)" = Linux ] || { echo "ERROR: netem needs Linux. Use scripts/run_member2_in_docker.sh (or .ps1 on Windows)"; exit 1; }
  for t in tc tcpdump; do
    command -v $t >/dev/null || { echo "ERROR: '$t' missing. Ubuntu/Debian: sudo apt install -y iproute2 tcpdump   CentOS/Fedora: sudo dnf install -y iproute-tc tcpdump"; exit 1; }
  done
  if [ -n "$SUDO" ]; then $SUDO -v || exit 1; fi
  netem_ok() {
    $SUDO tc qdisc replace dev "$IFACE" root netem delay 0ms 2>/dev/null \
      && $SUDO tc qdisc del dev "$IFACE" root 2>/dev/null
  }
  if ! netem_ok; then
    $SUDO modprobe sch_netem 2>/dev/null
    netem_ok || { echo "ERROR: netem not available on $IFACE. In Docker, start the container with --cap-add NET_ADMIN;"\
" on Ubuntu: sudo apt install -y linux-modules-extra-\$(uname -r)"; exit 1; }
  fi
  echo "netem available on $IFACE"
fi

{
  echo "date: $(date "+%Y-%m-%dT%H:%M:%S%z")"
  echo "uname: $(uname -a)"
  echo "python: $($PY --version 2>&1)"
  echo "git: $(git rev-parse HEAD 2>/dev/null) $(git status --porcelain 2>/dev/null | wc -l) dirty files"
  echo "tc: $(tc -V 2>/dev/null)"
  echo "tcpdump: $(tcpdump --version 2>&1 | head -1)"
  echo "iface: $IFACE  runs: $RUNS  commands: $COMMANDS  seed: $SEED  asym_runs: $ASYM_RUNS  no_netem: $NO_NETEM"
  echo "sync: window 8, min samples 8 (full window), stale after 1000 ms, sync interval 100 ms (client defaults)"
  echo "run directory: $ROOT (results copied to the repo afterwards when run in Docker)"
  echo "netem randomness: kernel PRNG (not seeded by --seed; the seed controls skews and leads)"
} > "$OUT/environment.txt"
cat "$OUT/environment.txt"

STATUS=0
# ---- 1. unit tests ---------------------------------------------------------
echo; echo "== 1/5 unit tests =="
$PY -m unittest discover -s tests > "$OUT/unit_tests.txt" 2>&1 \
  && echo "unit tests: OK" || { echo "unit tests: FAILED (see unit_tests.txt)"; STATUS=1; }
tail -3 "$OUT/unit_tests.txt"

# ---- 2. symmetric delay (graded) --------------------------------------------
echo; echo "== 2/5 symmetric delay: $RUNS runs x $COMMANDS commands =="
SYM="$OUT/symmetric_delay"
mkdir -p "$SYM"
if [ "$NO_NETEM" != 1 ]; then
  echo "+ tc qdisc replace dev $IFACE root netem delay 50ms" | tee "$SYM/netem_commands.txt"
  $SUDO tc qdisc replace dev "$IFACE" root netem delay 50ms
  $SUDO tc qdisc show dev "$IFACE" | tee -a "$SYM/netem_commands.txt"
  # sanity check: loopback RTT should now be ~100 ms (50 ms each way)
  ping -c 3 -i 0.2 127.0.0.1 2>/dev/null | tail -1 | tee -a "$SYM/netem_commands.txt" || true
  PCAP_ARGS=(--pcap --capture-if "$IFACE")
  RUNNER=($SUDO env "PATH=$PATH" "$PY")
else
  echo "(dry run: no netem, no pcap)" | tee "$SYM/netem_commands.txt"
  PCAP_ARGS=(); RUNNER=("$PY")
fi
CMD=(run_baseline.py --clients 4 --commands "$COMMANDS" --repeat "$RUNS" --seed "$SEED"
     --lead-ms 500 --tolerance-ms 15 ${PCAP_ARGS[@]+"${PCAP_ARGS[@]}"} --results-root "$SYM")
echo "+ ${CMD[*]}" | tee "$SYM/command_line.txt"
"${RUNNER[@]}" "${CMD[@]}" | grep -E "^=== run|RESULT|SUMMARY|seed=|worst-case|SCENARIO" \
  || STATUS=1
clear_netem
[ -n "$SUDO" ] && [ "$NO_NETEM" != 1 ] && $SUDO chown -R "$(id -u):$(id -g)" "$OUT"

# ---- 3. ground truth for the symmetric-delay runs -----------------------------
echo; echo "== 3/5 sync accuracy against ground truth =="
$PY scripts/summarize_runs.py "$SYM" --tolerance-ms 15 --name "Symmetric delay (delay 50ms)" \
  > "$OUT/symmetric_delay_summary.md" 2>&1 || STATUS=1
tail -4 "$OUT/symmetric_delay_summary.md"
$PY scripts/sync_truth.py "$SYM"/baseline_* > "$OUT/symmetric_delay_sync_truth.csv" || STATUS=1
cat "$OUT/symmetric_delay_sync_truth.csv"
# rejected sync replies per run (should be 0 on a clean path)
for d in "$SYM"/baseline_*; do
  echo "$(basename "$d"): sync replies rejected = $(cat "$d"/packets_c*.csv | grep DROP | grep -c sync_)"
done | tee "$OUT/symmetric_delay_sync_rejections.txt"

# ---- 4. supplementary asymmetric delay (proxy) --------------------------------
echo; echo "== 4/5 supplementary asymmetric delay (80 ms up, 50 ms down, proxy): $ASYM_RUNS runs =="
$PY scripts/sync_scenarios.py --profile asymmetric_delay --commands "$COMMANDS" \
    --repeat "$ASYM_RUNS" --seed "$SEED" --results-root "$OUT/asymmetric_delay_proxy" \
  | tee "$OUT/asymmetric_delay_proxy.txt"
echo "(expected: offset bias = (80 - 50) / 2 = 15 ms, clients still agree with each other)"

# ---- 5. offline filter / window comparison ------------------------------------
echo; echo "== 5/5 offline filter and window comparison =="
$PY scripts/sync_eval.py > "$OUT/sync_eval.txt" 2>&1 || STATUS=1
cp results/sync_eval.csv "$OUT/" 2>/dev/null || true
grep -A6 "== jitter" "$OUT/sync_eval.txt"

# ---- summary + bundle ----------------------------------------------------------
{
  echo "# Member 2 experiments, $STAMP"
  echo
  echo "## Environment"; echo '```'; cat "$OUT/environment.txt"; echo '```'
  echo
  echo "## Symmetric delay (netem delay 50ms, tolerance 15 ms)"
  cat "$OUT/symmetric_delay_summary.md"
  echo
  echo "### Sync accuracy against ground truth (ms)"; echo '```'
  cat "$OUT/symmetric_delay_sync_truth.csv"; cat "$OUT/symmetric_delay_sync_rejections.txt"; echo '```'
  echo
  echo "## Supplementary: asymmetric delay through the proxy (80 / 50 ms)"; echo '```'
  cat "$OUT/asymmetric_delay_proxy.txt"; echo '```'
  echo
  echo "## Offline filter and window comparison"; echo '```'; cat "$OUT/sync_eval.txt"; echo '```'
} > "$OUT/SUMMARY.md"
tar -czf "$OUT.tar.gz" -C "$ROOT/results" "member2_$STAMP"
echo
echo "DONE. Results: results/member2_$STAMP/  and  results/member2_$STAMP.tar.gz  ($(du -h "$OUT.tar.gz" | cut -f1))"
exit $STATUS
