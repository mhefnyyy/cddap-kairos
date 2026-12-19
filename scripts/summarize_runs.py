#!/usr/bin/env python3
"""
Aggregate repeated scenario runs (one run_baseline.py results dir per run).

For every run: commands, complete/incomplete commands, late drops, missing
outcomes (no confirmation and no late-drop report), execution divergence
(latest - earliest corrected execution) and absolute target error
(|corrected execution - server deadline|), plus whether a PCAP exists.
Across runs: min / median / max of each run's worst values.  Failed runs are
kept and listed, never dropped.

    python scripts/summarize_runs.py <scenario_dir> --tolerance-ms 25 --name "High jitter"
Writes <scenario_dir>/scenario_summary.json and .md and prints the markdown.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import re
import statistics


def mmm(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return None
    return {"min": round(min(xs), 3), "median": round(statistics.median(xs), 3),
            "max": round(max(xs), 3)}


def fnum(s):
    return float(s) if s not in ("", None) else None


def one_run(d, clients):
    with open(os.path.join(d, "commands.csv"), newline="") as f:
        cmds = list(csv.DictReader(f))
    summ = {}
    if os.path.exists(os.path.join(d, "summary.json")):
        summ = json.load(open(os.path.join(d, "summary.json")))
    divs = [fnum(r["execution_divergence_ms"]) for r in cmds]
    errs = [fnum(r["max_abs_error_ms"]) for r in cmds]
    late = sum(int(r["n_late_drops"]) for r in cmds)
    confirmed = sum(int(r["n_confirms"]) for r in cmds)
    expected = len(cmds) * clients
    # client-side view of outcomes (explicit late drops, overshoot)
    # ground truth on localhost: every node shares one real clock and client
    # clocks are shifted by a known injected skew, so the true server time of
    # an execution is local_exec - skew.  This does NOT depend on the offset
    # estimate (which the confirmation-based target error does).
    statuses, overshoot, true_err, true_exec = {}, [], [], {}
    for p in glob.glob(os.path.join(d, "c*_exec.csv")):
        name = os.path.basename(p).split("_")[0]
        skew_us = None
        logp = os.path.join(d, name + ".log")
        if os.path.exists(logp):
            m = re.search(r"simulated skew=([-+0-9.]+) ms", open(logp).read())
            skew_us = float(m.group(1)) * 1000 if m else None
        with open(p, newline="") as f:
            for r in csv.DictReader(f):
                statuses[r["status"]] = statuses.get(r["status"], 0) + 1
                if r.get("overshoot_us"):
                    overshoot.append(int(r["overshoot_us"]) / 1000)
                if r["status"] == "EXECUTED" and skew_us is not None:
                    t = int(r["local_exec_us"]) - skew_us
                    true_err.append(abs(t - int(r["target_server_us"])) / 1000)
                    true_exec.setdefault(r["cmd_id"], []).append(t)
    pcap = os.path.join(d, "capture.pcap")
    return {
        "dir": os.path.basename(d),
        "seed": summ.get("seed"),
        "server_pass": summ.get("pass"),
        "commands": len(cmds),
        "complete_commands": sum(int(r["n_confirms"]) == clients for r in cmds),
        "executions_confirmed": confirmed,
        "late_drops": late,
        "missing_outcomes": expected - confirmed - late,
        "divergence_ms": mmm(divs),
        "abs_target_error_ms": mmm(errs),
        "overshoot_ms": mmm(overshoot),
        "true_abs_error_ms": mmm(true_err),
        "true_divergence_ms": mmm([(max(v) - min(v)) / 1000 for v in true_exec.values()
                                   if len(v) >= 2]),
        "client_status_counts": statuses,
        "pcap_bytes": os.path.getsize(pcap) if os.path.exists(pcap) else 0,
    }


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("scenario_dir")
    p.add_argument("--tolerance-ms", type=float, required=True)
    p.add_argument("--clients", type=int, default=4)
    p.add_argument("--name", default="scenario")
    a = p.parse_args(argv)

    runs = sorted(d for d in glob.glob(os.path.join(a.scenario_dir, "*"))
                  if os.path.exists(os.path.join(d, "commands.csv")))
    rs = [one_run(d, a.clients) for d in runs]
    for r in rs:
        worst_err = (r["true_abs_error_ms"] or r["abs_target_error_ms"] or {}).get("max")
        worst_div = (r["true_divergence_ms"] or r["divergence_ms"] or {}).get("max")
        r["within_tolerance"] = (worst_err is not None and worst_err <= a.tolerance_ms
                                 and worst_div is not None and worst_div <= a.tolerance_ms
                                 and r["missing_outcomes"] == 0)
    agg = {
        "scenario": a.name, "tolerance_ms": a.tolerance_ms, "runs": len(rs),
        "total_commands": sum(r["commands"] for r in rs),
        "runs_within_tolerance": sum(r["within_tolerance"] for r in rs),
        "worst_divergence_ms_across_runs": mmm([(r["divergence_ms"] or {}).get("max") for r in rs]),
        "worst_abs_target_error_ms_across_runs":
            mmm([(r["abs_target_error_ms"] or {}).get("max") for r in rs]),
        "worst_true_divergence_ms_across_runs":
            mmm([(r["true_divergence_ms"] or {}).get("max") for r in rs]),
        "worst_true_abs_error_ms_across_runs":
            mmm([(r["true_abs_error_ms"] or {}).get("max") for r in rs]),
        "late_drops_total": sum(r["late_drops"] for r in rs),
        "missing_outcomes_total": sum(r["missing_outcomes"] for r in rs),
        "pcaps": sum(r["pcap_bytes"] > 0 for r in rs),
        "per_run": rs,
    }
    with open(os.path.join(a.scenario_dir, "scenario_summary.json"), "w") as f:
        json.dump(agg, f, indent=2)

    L = [f"## {a.name} (tolerance ±{a.tolerance_ms:g} ms)", "",
         "| Run | Seed | Cmds | Complete | Late drops | Missing | Divergence (confirm) min/med/max (ms) "
         "| True divergence min/med/max (ms) "
         "| \\|Error vs confirm\\| min/med/max (ms) | \\|True error\\| min/med/max (ms) "
         "| PCAP | Within tol. |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    fmt = lambda m: "—" if not m else f"{m['min']} / {m['median']} / {m['max']}"
    for i, r in enumerate(rs, 1):
        L.append(f"| {i} | {r['seed']} | {r['commands']} | {r['complete_commands']} | "
                 f"{r['late_drops']} | {r['missing_outcomes']} | {fmt(r['divergence_ms'])} | "
                 f"{fmt(r['true_divergence_ms'])} | "
                 f"{fmt(r['abs_target_error_ms'])} | {fmt(r['true_abs_error_ms'])} | {'yes' if r['pcap_bytes'] else 'no'} | "
                 f"{'yes' if r['within_tolerance'] else 'NO'} |")
    L += ["",
          "*Error vs confirm* = |corrected_exec - deadline| using each client's own offset "
          "estimate (shows scheduling precision). *True error* = |local_exec - injected skew - "
          "deadline| (independent ground truth; skew logged to 0.1 ms).", "",
          f"Across {len(rs)} runs ({agg['total_commands']} commands): worst divergence per run "
          f"min/median/max = {fmt(agg['worst_divergence_ms_across_runs'])} ms (confirm), "
          f"{fmt(agg['worst_true_divergence_ms_across_runs'])} ms (true); worst |target error| "
          f"per run = {fmt(agg['worst_abs_target_error_ms_across_runs'])} ms (from confirmations), "
          f"{fmt(agg['worst_true_abs_error_ms_across_runs'])} ms (true, from injected skew); late drops "
          f"{agg['late_drops_total']}; missing outcomes {agg['missing_outcomes_total']}; "
          f"PCAPs {agg['pcaps']}; runs within tolerance {agg['runs_within_tolerance']}/{len(rs)}."]
    md = "\n".join(L) + "\n"
    with open(os.path.join(a.scenario_dir, "scenario_summary.md"), "w") as f:
        f.write(md)
    print(md)


if __name__ == "__main__":
    main()
