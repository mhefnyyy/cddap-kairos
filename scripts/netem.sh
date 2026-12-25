#!/usr/bin/env bash
# Apply / remove netem impairments on an interface (Linux only, needs root).
#
#   sudo ./scripts/netem.sh apply lo <profile> [netem-seed]
#   sudo ./scripts/netem.sh clear lo
#
# Graded profiles : baseline | symmetric_delay | high_jitter | bursty_loss
# Supplementary   : late_loss  (bursty loss + 50..350 ms one-way delay, so that some
#                   commands with a 300 ms lead really do arrive after their deadline)
#
# netem-seed is optional.  It needs iproute2 and a kernel >= 6.6; if the system does
# not support it, the profile is applied without a seed and a note is printed.
set -euo pipefail
ACTION=${1:-}; IF=${2:-lo}; PROFILE=${3:-baseline}; SEED=${4:-}

run_tc() { echo "+ tc $*"; tc "$@"; }

apply_netem() {
  if [ -n "$SEED" ]; then
    if tc qdisc add dev "$IF" root netem "$@" seed "$SEED" 2>/dev/null; then
      echo "+ tc qdisc add dev $IF root netem $* seed $SEED"
      return
    fi
    echo "note: this system does not support a netem seed, applying without it"
  fi
  run_tc qdisc add dev "$IF" root netem "$@"
}

case "$ACTION" in
  apply)
    tc qdisc del dev "$IF" root 2>/dev/null || true
    case "$PROFILE" in
      baseline)        echo "no impairment on $IF" ;;
      symmetric_delay) apply_netem delay 50ms ;;
      high_jitter)     apply_netem delay 40ms 20ms ;;
      bursty_loss)     apply_netem loss 5% 10% ;;
      late_loss)       apply_netem delay 200ms 150ms loss 5% 10% ;;
      *) echo "unknown profile $PROFILE"; exit 1 ;;
    esac
    tc qdisc show dev "$IF" ;;
  clear)
    tc qdisc del dev "$IF" root 2>/dev/null || true
    echo "cleared qdisc on $IF" ;;
  *) echo "usage: $0 apply|clear <iface> [profile] [netem-seed]"; exit 1 ;;
esac
