#!/usr/bin/env python3
"""
Offline evaluation of the offset estimators and window sizes (Phase 2, Member 2).

No sockets: each sync exchange is simulated with random one-way delays drawn
like netem draws them, so thousands of samples take a second and every number
is reproducible from the seed.  Uses the real RWOFilter from clock_sync.py.

    python scripts/sync_eval.py                 # prints tables, writes results/sync_eval.csv

Estimators compared on the same samples:
    last    newest sample only (no filtering)
    mean    plain rolling average of the window          (what the spec calls a "rolling average")
    median  median of the window offsets
    minrtt  offset of the smallest-RTT sample in the window (NTP-style)
    rwo     our RTT-weighted rolling offset (outlier rejection + 1/RTT weights)

Scenarios (per direction):
    baseline     0.2 ms + up to 0.1 ms OS noise
    symmetric    50 ms + noise                      (netem delay 50ms on lo)
    jitter       uniform 20..60 ms, independent     (netem delay 40ms 20ms on lo)
    asymmetric   80 ms there, 50 ms back            (bias (80-50)/2 = 15 ms expected)
    spikes       baseline, but 5% of probes get +100 ms in one direction
"""
from __future__ import annotations

import csv
import os
import random
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from kairos.clock_sync import RWOFilter, four_timestamp  # noqa: E402

MS = 1000


def delays(scenario, rng):
    """Return (forward_us, return_us) for one exchange."""
    noise = lambda: rng.uniform(0, 100)          # noqa: E731  OS/scheduling noise, us
    if scenario == "baseline":
        return 200 + noise(), 200 + noise()
    if scenario == "symmetric":
        return 50 * MS + noise(), 50 * MS + noise()
    if scenario == "jitter":
        return rng.uniform(20 * MS, 60 * MS), rng.uniform(20 * MS, 60 * MS)
    if scenario == "asymmetric":
        return 80 * MS + noise(), 50 * MS + noise()
    if scenario == "spikes":
        f, r = 200 + noise(), 200 + noise()
        if rng.random() < 0.05:
            if rng.random() < 0.5:
                f += 100 * MS
            else:
                r += 100 * MS
        return f, r
    raise ValueError(scenario)


def estimators(window):
    rwo = RWOFilter(window=window)
    return {
        "last": lambda w: w[-1][1],
        "mean": lambda w: statistics.fmean(o for _, o in w),
        "median": lambda w: statistics.median(o for _, o in w),
        "minrtt": lambda w: min(w)[1],
        "rwo": lambda w: (setattr(rwo, "samples", list(w)), rwo.estimate())[1],
    }


def run(scenario, window, seeds=20, probes=400, true_offset=-100 * MS):
    errs = {k: [] for k in estimators(window)}
    for seed in range(seeds):
        rng = random.Random(1000 * seed + window)
        est = estimators(window)
        win = []
        t = 0
        for _ in range(probes):
            f, r = delays(scenario, rng)
            t1 = t
            t2 = t1 + true_offset + f
            t3 = t2 + 20
            t4 = t3 - true_offset + r
            rtt, off = four_timestamp(int(t1), int(t2), int(t3), int(t4))
            win.append((rtt, off))
            if len(win) > window:
                win.pop(0)
            if len(win) == window:                  # steady state only
                for k, fn in est.items():
                    errs[k].append(abs(fn(win) - true_offset) / MS)
            t += 100 * MS
    out = {}
    for k, e in errs.items():
        e.sort()
        out[k] = (statistics.median(e), e[int(0.95 * (len(e) - 1))], e[-1])
    return out


def main():
    scenarios = ["baseline", "symmetric", "jitter", "asymmetric", "spikes"]
    windows = [4, 8, 16, 32]
    rows = []
    for sc in scenarios:
        print(f"\n== {sc}: |offset error| in ms  (median / p95 / max) ==")
        print("window  " + "  ".join(f"{k:>20}" for k in ["last", "mean", "median", "minrtt", "rwo"]))
        for w in windows:
            res = run(sc, w)
            print(f"{w:>6}  " + "  ".join(f"{res[k][0]:6.2f}/{res[k][1]:6.2f}/{res[k][2]:6.2f}"
                                         for k in ["last", "mean", "median", "minrtt", "rwo"]))
            for k, (med, p95, mx) in res.items():
                rows.append(dict(scenario=sc, window=w, estimator=k, median_ms=round(med, 3),
                                 p95_ms=round(p95, 3), max_ms=round(mx, 3)))
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    out = os.path.join(ROOT, "results", "sync_eval.csv")
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
