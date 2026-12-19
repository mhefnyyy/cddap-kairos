#!/usr/bin/env python3
"""
Ground-truth check of clock synchronization for one or more result folders.
(Phase 2, Member 2.)  Standard library only.

On one PC every client shares the same real clock, and run_baseline injects a
known skew per client:  client_clock = real_clock + skew.  So:

    true offset            = -skew                (server_clock - client_clock)
    offset error           = filtered_offset + skew
    true execution time    = local_exec - skew    (on the real/server clock)
    true target error      = true execution time - target
    true divergence        = latest - earliest true execution time, per command

This is independent of the estimated offset, unlike the server's
"corrected_exec = local_exec + offset", which always lands near the target by
construction (see the Member 2 doc).

    python scripts/sync_truth.py results/baseline_<stamp>_seed1 [more dirs...]
"""
from __future__ import annotations

import csv
import glob
import os
import statistics
import sys


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def pct(values, q):
    s = sorted(values)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


def analyse(run_dir: str) -> dict:
    skews, off_err, rtts = {}, [], []
    for path in sorted(glob.glob(os.path.join(run_dir, "c*_sync.csv"))):
        name = os.path.basename(path).split("_")[0]
        rows = read(path)
        if not rows or "sim_skew_us" not in rows[0]:
            raise SystemExit(f"{path}: no sim_skew_us column (run with the Phase 2 client)")
        skew = int(rows[0]["sim_skew_us"])
        skews[name] = skew
        # ignore warm-up samples: only READY samples are used by the scheduler
        for r in rows:
            rtts.append(int(r["rtt_us"]) / 1000)
            if r["sync_state"] == "READY":
                off_err.append((int(r["filtered_offset_us"]) + skew) / 1000)

    per_cmd = {}          # cmd_id -> list of (client, true_exec_us, target_us, reported_corrected_us)
    late = 0
    for name, skew in skews.items():
        for r in read(os.path.join(run_dir, f"{name}_exec.csv")):
            if r["status"] != "EXECUTED":
                late += r["status"] == "LATE_DROPPED"
                continue
            true_exec = int(r["local_exec_us"]) - skew
            per_cmd.setdefault(int(r["cmd_id"]), []).append(
                (name, true_exec, int(r["target_server_us"]), int(r["corrected_exec_us"])))

    true_div, rep_div, target_err, incomplete = [], [], [], 0
    for cmd, rows in sorted(per_cmd.items()):
        if len(rows) < len(skews):
            incomplete += 1          # never counted as zero divergence
            continue
        t = [x[1] for x in rows]
        c = [x[3] for x in rows]
        true_div.append((max(t) - min(t)) / 1000)
        rep_div.append((max(c) - min(c)) / 1000)
        target_err += [(x[1] - x[2]) / 1000 for x in rows]

    return {
        "run": os.path.basename(run_dir.rstrip("/")),
        "commands": len(true_div), "incomplete": incomplete, "late_dropped": late,
        "true_div_max": max(true_div) if true_div else None,
        "true_div_med": statistics.median(true_div) if true_div else None,
        "reported_div_max": max(rep_div) if rep_div else None,
        "abs_target_err_max": max(abs(e) for e in target_err) if target_err else None,
        "offset_err_med_abs": statistics.median(abs(e) for e in off_err) if off_err else None,
        "offset_err_p95_abs": pct([abs(e) for e in off_err], 0.95) if off_err else None,
        "rtt_mean": statistics.fmean(rtts) if rtts else None,
        "rtt_var_ms2": statistics.pvariance(rtts) if len(rtts) > 1 else None,
        "rtt_std_ms": statistics.pstdev(rtts) if len(rtts) > 1 else None,
    }


def main(dirs):
    cols = ["run", "commands", "incomplete", "late_dropped", "true_div_max", "true_div_med",
            "reported_div_max", "abs_target_err_max", "offset_err_med_abs", "offset_err_p95_abs",
            "rtt_mean", "rtt_var_ms2", "rtt_std_ms"]
    print(",".join(cols))
    for d in dirs:
        r = analyse(d)
        print(",".join("" if r[c] is None else (f"{r[c]:.3f}" if isinstance(r[c], float) else str(r[c]))
                       for c in cols))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
