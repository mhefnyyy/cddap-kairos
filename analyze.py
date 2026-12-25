#!/usr/bin/env python3
"""
Analysis of KAIROS/1 result folders (Member 4).

    python3 analyze.py results/<run_dir>            one run: metrics + plots.png
    python3 analyze.py                              the same for the newest run
    python3 analyze.py --matrix results/matrix_X    a whole test matrix: tables + comparison plots

How things are measured
-----------------------
* Ground truth.  On one machine every client shares the real clock and gets a known
  injected skew, so true execution time = local_exec - skew.  This does not use the
  client's own offset estimate, which would hide synchronization error.
* Divergence = latest - earliest true execution of one command.  It exists only when at
  least two clients executed.  An incomplete command is counted as incomplete, never as 0.
* Target error = true execution time - server deadline.
* Every (command, client) pair ends in exactly one outcome.  They are reconciled from the
  server's packet log, the client's packet log, the client's exec CSV and the server's
  confirmations, so a lost command is never mistaken for a late one.

Only the standard library is needed; matplotlib is optional (plots).
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import re
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Outcomes of one (command, client) pair, in the order they are plotted.
OUTCOMES = ["executed", "confirm_lost", "late_dropped", "command_lost", "rejected", "unexplained"]
OUTCOME_LABEL = {
    "executed": "Executed and confirmed",
    "confirm_lost": "Executed, confirmation lost",
    "late_dropped": "Late, dropped",
    "command_lost": "Command lost in network",
    "rejected": "Rejected by client",
    "unexplained": "Unexplained",
}


# ---------------------------------------------------------------- reading a run
def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def read_json(path):
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def client_names(run_dir):
    paths = glob.glob(os.path.join(run_dir, "c*_exec.csv"))
    return sorted((os.path.basename(p)[:-len("_exec.csv")] for p in paths),
                  key=lambda n: (len(n), n))


def client_info(run_dir, name, sync_rows):
    """(node_id, injected skew in us) of one client; None where unknown."""
    node = skew = None
    path = os.path.join(run_dir, f"{name}.log")
    if os.path.exists(path):
        with open(path) as f:
            m = re.search(r"WELCOME: node_id=(\d+).*simulated skew=([-+0-9.]+) ms", f.read())
        if m:
            node, skew = int(m.group(1)), round(float(m.group(2)) * 1000)
    if sync_rows and sync_rows[0].get("sim_skew_us"):
        skew = int(sync_rows[0]["sim_skew_us"])        # exact, the log is rounded to 0.1 ms
    return node, skew


def cmd_of(row):
    m = re.search(r"\bcmd=(\d+)", row["summary"])
    return int(m.group(1)) if m else None


def percentile(values, q):
    s = sorted(values)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))] if s else None


def mmm(values):
    """min / median / max, or None when there is nothing to summarise."""
    values = [v for v in values if v is not None]
    if not values:
        return None
    return {"min": min(values), "median": statistics.median(values), "max": max(values)}


def reconcile(exec_status, received, confirmed):
    """One terminal outcome for one (command, client) pair."""
    if "EXECUTED" in exec_status:
        return "executed" if confirmed else "confirm_lost"
    if "LATE_DROPPED" in exec_status:
        return "late_dropped"
    if any(s.startswith("REJECTED") or s == "CANCELLED" for s in exec_status):
        return "rejected"
    if not received:
        return "command_lost"
    return "unexplained"


def network_loss(server_pkts, client_pkts):
    """Datagrams sent vs received, both directions, matched one by one from the endpoint
    logs.  Registration and the last second are left out: a peer that has not started or
    has already stopped cannot receive, and that is not network loss."""
    kinds = {"SYNC_REQ", "SYNC_RESP", "EXECUTE_AT", "ACTION_CONFIRM"}
    byes = [int(r["ts_us"]) for r in server_pkts if r["msg_type"] == "BYE"]
    end = (min(byes) if byes else max((int(r["ts_us"]) for r in server_pkts), default=0)) - 1_000_000
    key = lambda r: (r["msg_type"], r["seq"], r["send_time_us"])
    clients = [r for rows in client_pkts.values() for r in rows]
    sent = got = 0
    for tx, rx in ((server_pkts, clients), (clients, server_pkts)):
        arrived = {key(r) for r in rx if r["direction"] == "RX"}
        for r in tx:
            if r["direction"] == "TX" and r["msg_type"] in kinds and int(r["ts_us"]) < end:
                sent += 1
                got += key(r) in arrived
    return {"sent": sent, "received": got,
            "loss_pct": 100.0 * (sent - got) / sent if sent else None}


def analyse_run(run_dir):
    """All metrics of one run folder as a plain dict (times in ms)."""
    run_dir = run_dir.rstrip("/\\")
    meta = read_json(os.path.join(run_dir, "profile.json"))
    summ = read_json(os.path.join(run_dir, "summary.json"))
    commands = {int(r["cmd_id"]): r for r in read_csv(os.path.join(run_dir, "commands.csv"))}
    confirms = {(int(r["cmd_id"]), int(r["node_id"]))
                for r in read_csv(os.path.join(run_dir, "confirms.csv"))}
    server_pkts = read_csv(os.path.join(run_dir, "packets_server.csv"))
    names = client_names(run_dir)

    true_exec, reported, target_err, overshoot = {}, {}, [], []
    offset_err, rtts, late_by, client_pkts = [], [], [], {}
    counts = {k: 0 for k in OUTCOMES}
    duplicates = executed_late = executed_twice = 0
    convergence, rtt_series, offset_series = {}, {}, {}

    for name in names:
        sync = read_csv(os.path.join(run_dir, f"{name}_sync.csv"))
        node, skew = client_info(run_dir, name, sync)
        pkts = client_pkts[name] = read_csv(os.path.join(run_dir, f"packets_{name}.csv"))
        received = {cmd_of(r) for r in pkts
                    if r["direction"] == "RX" and r["msg_type"] == "EXECUTE_AT"}

        if sync:
            t0 = int(sync[0]["ts_local_us"])
            t = [(int(r["ts_local_us"]) - t0) / 1e6 for r in sync]
            rtt = [int(r["rtt_us"]) / 1000 for r in sync]
            rtts += rtt
            rtt_series[name] = (t, rtt)
            offset_series[name] = (t, [int(r["filtered_offset_us"]) / 1000 for r in sync])
            if skew is not None:
                err = [(int(r["filtered_offset_us"]) + skew) / 1000 for r in sync]
                convergence[name] = (t, err)
                offset_err += [abs(e) for e, r in zip(err, sync)
                               if r.get("sync_state", "READY") == "READY"]

        by_cmd = {}
        for r in read_csv(os.path.join(run_dir, f"{name}_exec.csv")):
            cid = int(r["cmd_id"])
            by_cmd.setdefault(cid, []).append(r["status"])
            if r["status"] == "DUPLICATE":
                duplicates += 1
            elif r["status"] == "LATE_DROPPED":
                late_by.append(-float(r["margin_ms"]))
            elif r["status"] == "EXECUTED":
                executed_late += float(r["margin_ms"]) <= 0
                if r.get("overshoot_us"):
                    overshoot.append(int(r["overshoot_us"]) / 1000)
                reported.setdefault(cid, []).append(int(r["corrected_exec_us"]))
                if skew is not None:
                    t_true = int(r["local_exec_us"]) - skew
                    true_exec.setdefault(cid, []).append(t_true)
                    target_err.append((t_true - int(r["target_server_us"])) / 1000)
        executed_twice += sum(s.count("EXECUTED") > 1 for s in by_cmd.values())
        for cid in commands:
            counts[reconcile(by_cmd.get(cid, []), cid in received, (cid, node) in confirms)] += 1

    # cmd ids and values stay together, so a plot can never pair them wrongly
    spread = lambda d: {c: (max(v) - min(v)) / 1000 for c, v in sorted(d.items()) if len(v) >= 2}
    divergence, rep_div = spread(true_exec), spread(reported)
    complete = sum(len(reported.get(c, [])) == len(names) for c in commands)
    abs_err = [abs(e) for e in target_err]
    pcap = os.path.join(run_dir, "capture.pcap")
    clients = summ.get("clients") or len(names)
    planned = summ.get("commands") or len(commands)

    r = {
        "run": os.path.basename(run_dir), "dir": run_dir,
        "profile": meta.get("profile"), "title": meta.get("title"),
        "netem": meta.get("netem"), "seed": meta.get("seed", summ.get("seed")),
        "tolerance_ms": meta["tolerance_ms"] if "tolerance_ms" in meta else summ.get("tolerance_ms"),
        "criterion": meta.get("criterion", "divergence"),
        "allow_loss": meta.get("allow_loss", False),
        "supplementary": meta.get("supplementary", False),
        "clients": clients, "commands_planned": planned, "commands_issued": len(commands),
        "commands_complete": complete, "opportunities": len(commands) * len(names),
        "outcomes": counts, "duplicates": duplicates,
        "executed_after_deadline": executed_late, "executed_twice": executed_twice,
        "deadline_miss_count": counts["late_dropped"],
        "late_drops_confirmed_to_server": sum(int(c["n_late_drops"]) for c in commands.values()),
        "late_by_ms": mmm(late_by),
        "divergence_ms": mmm(divergence.values()),
        "reported_divergence_ms": mmm(rep_div.values()),
        "abs_target_error_ms": mmm(abs_err), "abs_target_error_p95_ms": percentile(abs_err, 0.95),
        "overshoot_max_ms": max(overshoot) if overshoot else None,
        "offset_error_median_ms": statistics.median(offset_err) if offset_err else None,
        "offset_error_p95_ms": percentile(offset_err, 0.95),
        "rtt_mean_ms": statistics.fmean(rtts) if rtts else None,
        "rtt_variance_ms2": statistics.pvariance(rtts) if rtts else None,
        "rtt_stdev_ms": statistics.pstdev(rtts) if rtts else None,
        "network": network_loss(server_pkts, client_pkts),
        "pcap_bytes": os.path.getsize(pcap) if os.path.exists(pcap) else 0,
        "_late_by": late_by, "_divergence": divergence, "_abs_err": abs_err, "_rtts": rtts,
        "_convergence": convergence, "_rtt_series": rtt_series, "_offset_series": offset_series,
    }
    r["failures"] = judge(r)
    r["pass"] = not r["failures"]
    return r


def judge(r):
    """Reasons why a run misses its acceptance criterion; empty list = pass."""
    bad, o, tol = [], r["outcomes"], r["tolerance_ms"]
    if not r["commands_issued"]:
        return ["no commands were issued"]
    if r["commands_issued"] < r["commands_planned"]:
        bad.append(f"only {r['commands_issued']} of {r['commands_planned']} commands issued")
    if len(r["_convergence"]) < r["clients"]:
        bad.append(f"sync data for only {len(r['_convergence'])} of {r['clients']} clients")
    if r["executed_after_deadline"]:
        bad.append(f"{r['executed_after_deadline']} expired command(s) executed")
    if r["executed_twice"]:
        bad.append(f"{r['executed_twice']} command(s) executed twice")
    if o["unexplained"]:
        bad.append(f"{o['unexplained']} unexplained outcome(s)")
    if not r["allow_loss"]:
        missing = r["opportunities"] - o["executed"]
        if missing:
            bad.append(f"{missing} execution(s) not confirmed")
    if r["criterion"] == "late_drop":
        if not o["late_dropped"]:
            bad.append("no late arrival occurred, so nothing was tested")
        return bad
    key, what = (("divergence_ms", "divergence") if r["criterion"] == "divergence"
                 else ("abs_target_error_ms", "target error"))
    worst = (r[key] or {}).get("max")
    if worst is None:
        bad.append(f"no {what} could be measured")
    elif tol is not None and worst > tol:
        bad.append(f"worst {what} {worst:.2f} ms is over the {tol:g} ms limit")
    return bad


# ---------------------------------------------------------------- text output
def f3(m, digits=2):
    return "n/a" if not m else " / ".join(f"{m[k]:.{digits}f}" for k in ("min", "median", "max"))


def f1(v, digits=2):
    return "n/a" if v is None else f"{v:.{digits}f}"


def print_run(r):
    o = r["outcomes"]
    print(f"results: {r['dir']}")
    print(f"commands                : {r['commands_issued']} issued, {r['commands_complete']} executed by all clients")
    print(f"execution_divergence_ms : min / median / max = {f3(r['divergence_ms'], 3)}  (ground truth)")
    print(f"abs target error (ms)   : min / median / max = {f3(r['abs_target_error_ms'], 3)}")
    print(f"calculated_clock_offset : error median {f1(r['offset_error_median_ms'], 3)} ms, "
          f"p95 {f1(r['offset_error_p95_ms'], 3)} ms")
    print(f"deadline_miss_count     : {r['deadline_miss_count']}")
    print(f"rtt_variance            : {f1(r['rtt_variance_ms2'], 4)} ms^2 "
          f"(mean {f1(r['rtt_mean_ms'], 3)} ms, stdev {f1(r['rtt_stdev_ms'], 3)} ms)")
    print("outcomes                : " + ", ".join(f"{k}={v}" for k, v in o.items() if v))
    print(f"network                 : {f1(r['network']['loss_pct'])}% of {r['network']['sent']} datagrams lost")
    print("verdict                 : " + ("PASS" if r["pass"] else "FAIL: " + "; ".join(r["failures"])))


def aggregate(runs):
    """One scenario over its repeated runs.  Failed runs stay in every number."""
    out = {k: sum(r["outcomes"][k] for r in runs) for k in OUTCOMES}
    sent = sum(r["network"]["sent"] for r in runs)
    got = sum(r["network"]["received"] for r in runs)
    alld = [d for r in runs for d in r["_divergence"].values()]
    alle = [e for r in runs for e in r["_abs_err"]]
    worst = lambda key: mmm([(r[key] or {}).get("max") for r in runs])
    return {
        "profile": runs[0]["profile"], "title": runs[0]["title"], "netem": runs[0]["netem"],
        "tolerance_ms": runs[0]["tolerance_ms"], "criterion": runs[0]["criterion"],
        "supplementary": runs[0]["supplementary"],
        "runs": len(runs), "runs_passed": sum(r["pass"] for r in runs),
        "commands": sum(r["commands_issued"] for r in runs),
        "opportunities": sum(r["opportunities"] for r in runs), "outcomes": out,
        "duplicates": sum(r["duplicates"] for r in runs),
        "divergence_ms": mmm(alld), "divergence_p95_ms": percentile(alld, 0.95),
        "abs_target_error_ms": mmm(alle), "abs_target_error_p95_ms": percentile(alle, 0.95),
        "worst_divergence_per_run_ms": worst("divergence_ms"),
        "worst_target_error_per_run_ms": worst("abs_target_error_ms"),
        "late_by_ms": mmm([v for r in runs for v in r["_late_by"]]),
        "offset_error_median_ms": mmm([r["offset_error_median_ms"] for r in runs]),
        "rtt_mean_ms": mmm([r["rtt_mean_ms"] for r in runs]),
        "rtt_variance_ms2": mmm([r["rtt_variance_ms2"] for r in runs]),
        "loss_pct": 100.0 * (sent - got) / sent if sent else None,
        "pcaps": sum(r["pcap_bytes"] > 0 for r in runs),
        "failures": [f"{r['run']}: {x}" for r in runs for x in r["failures"]],
    }


def limit(x):
    if x["criterion"] == "late_drop":
        return "late = dropped"
    return f"{'divergence' if x['criterion'] == 'divergence' else 'target error'} ≤ {x['tolerance_ms']:g} ms"


def matrix_markdown(scen):
    aggs = [a for a, _ in scen]
    L = ["# KAIROS/1 test matrix", "",
         "Times are ground truth (injected skew removed), in ms. \"min / median / max\" is over all "
         "commands or executions of all runs; failed runs are included.", "",
         "## Scenarios", "",
         "| Scenario | netem | Runs passed | Limit | Divergence min / median / max | "
         "\\|Target error\\| min / median / max | RTT mean | RTT variance (ms²) | PCAPs |",
         "|---|---|---|---|---|---|---|---|---|"]
    for a in aggs:
        L.append(f"| {a['title']} | `{a['netem']}` | {a['runs_passed']} / {a['runs']} | {limit(a)} | "
                 f"{f3(a['divergence_ms'])} | {f3(a['abs_target_error_ms'])} | "
                 f"{f1((a['rtt_mean_ms'] or {}).get('median'))} | "
                 f"{f1((a['rtt_variance_ms2'] or {}).get('median'))} | {a['pcaps']} |")
    L += ["", "## What happened to every command", "",
          "One row per scenario; each command counts once per client.", "",
          "| Scenario | Sent to clients | " + " | ".join(OUTCOME_LABEL[k] for k in OUTCOMES)
          + " | Datagrams lost |",
          "|---|---|" + "---|" * (len(OUTCOMES) + 1)]
    for a in aggs:
        L.append(f"| {a['title']} | {a['opportunities']} | "
                 + " | ".join(str(a["outcomes"][k]) for k in OUTCOMES) + f" | {f1(a['loss_pct'])}% |")
    L += ["", "## Every run", "",
          "| Scenario | Seed | Complete cmds | Worst divergence | Worst \\|target error\\| | "
          "Median offset error | Late drops | Commands lost | Confirmations lost | Result |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for a, runs in scen:
        for r in runs:
            o = r["outcomes"]
            L.append(f"| {a['title']} | {r['seed']} | {r['commands_complete']} / {r['commands_issued']} | "
                     f"{f1((r['divergence_ms'] or {}).get('max'))} | "
                     f"{f1((r['abs_target_error_ms'] or {}).get('max'))} | "
                     f"{f1(r['offset_error_median_ms'], 3)} | {o['late_dropped']} | {o['command_lost']} | "
                     f"{o['confirm_lost']} | {'pass' if r['pass'] else 'FAIL: ' + '; '.join(r['failures'])} |")
    return "\n".join(L) + "\n"


def load_matrix(root):
    """[(aggregate, runs)] per scenario, graded ones in the order of the test plan."""
    order = ["baseline", "symmetric_delay", "high_jitter", "bursty_loss", "late_loss"]
    by = {}
    for p in sorted(glob.glob(os.path.join(root, "*", "*", "profile.json"))):
        r = analyse_run(os.path.dirname(p))
        by.setdefault(r["profile"], []).append(r)
    rank = lambda n: (order.index(n) if n in order else len(order), n)
    return [(aggregate(by[n]), by[n]) for n in sorted(by, key=rank)]


def matrix(root) -> bool:
    scen = load_matrix(root)
    if not scen:
        print(f"no runs with a profile.json under {root}")
        return False
    public = lambda d: {k: v for k, v in d.items() if not k.startswith("_") and k != "dir"}
    with open(os.path.join(root, "matrix_summary.json"), "w") as f:
        json.dump([{**a, "per_run": [public(r) for r in runs]} for a, runs in scen], f, indent=2)
    with open(os.path.join(root, "matrix_runs.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["profile", "seed", "pass", "commands", "complete", "divergence_min_ms",
                    "divergence_median_ms", "divergence_max_ms", "target_error_median_ms",
                    "target_error_p95_ms", "target_error_max_ms", "offset_error_median_ms",
                    "rtt_mean_ms", "rtt_variance_ms2", *OUTCOMES, "loss_pct", "pcap_bytes", "run"])
        n = lambda v: "" if v is None else f"{v:.3f}"
        for _, runs in scen:
            for r in runs:
                d, e = r["divergence_ms"] or {}, r["abs_target_error_ms"] or {}
                w.writerow([r["profile"], r["seed"], r["pass"], r["commands_issued"], r["commands_complete"],
                            n(d.get("min")), n(d.get("median")), n(d.get("max")), n(e.get("median")),
                            n(r["abs_target_error_p95_ms"]), n(e.get("max")), n(r["offset_error_median_ms"]),
                            n(r["rtt_mean_ms"]), n(r["rtt_variance_ms2"]),
                            *[r["outcomes"][k] for k in OUTCOMES], n(r["network"]["loss_pct"]),
                            r["pcap_bytes"], r["run"]])
    md = matrix_markdown(scen)
    with open(os.path.join(root, "MATRIX.md"), "w", encoding="utf-8") as f:
        f.write(md)
    print(md)
    plt = get_plt()
    if plt:
        plot_matrix(plt, scen, os.path.join(root, "plots"))
        for _, runs in scen:
            for r in runs:
                plot_run(plt, r, os.path.join(r["dir"], "plots.png"))
    return all(r["pass"] for _, runs in scen for r in runs)


# ---------------------------------------------------------------- plots
INK, MUTED, GRID = "#191919", "#666666", "#e4e4e4"
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600"]
LIMIT = "#ec4647"
OUTCOME_COLOR = {"executed": "#257de0", "confirm_lost": "#f47230", "late_dropped": "#00b894",
                 "command_lost": "#f2a600", "rejected": "#ee7fac", "unexplained": "#6a4ce2"}


def get_plt():
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib not installed -> skipping plots (pip install matplotlib)")
        return None
    plt.rcParams.update({
        "font.size": 10, "text.color": INK, "axes.labelcolor": MUTED, "axes.edgecolor": GRID,
        "xtick.color": MUTED, "ytick.color": MUTED, "axes.titlesize": 11, "axes.titlelocation": "left",
        "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "axes.axisbelow": True,
        "grid.color": GRID, "grid.linewidth": 0.8, "legend.frameon": False, "figure.facecolor": "white"})
    return plt


def plot_run(plt, r, out):
    fig, axes = plt.subplots(1, 3, figsize=(15, 4))
    ax, d = axes[0], r["_divergence"]
    ax.bar(list(d), list(d.values()), color=SERIES[0], width=0.8)
    if r["tolerance_ms"] and r["tolerance_ms"] < 1e6:
        ax.axhline(r["tolerance_ms"], color=LIMIT, ls="--", lw=1.2, label=f"{r['tolerance_ms']:g} ms limit")
        ax.legend()
    ax.grid(axis="x", visible=False)
    ax.set(xlabel="command id", ylabel="ms", title="True execution divergence per command")
    for ax, key, title in ((axes[1], "_offset_series", "Calculated clock offset (RWO filter)"),
                           (axes[2], "_rtt_series", "Sync round-trip time")):
        for i, (name, (t, v)) in enumerate(r[key].items()):
            ax.plot(t, v, lw=1.2, label=name, color=SERIES[i % len(SERIES)])
        ax.set(xlabel="seconds since first sync sample", ylabel="ms", title=title)
        ax.legend(ncol=2)
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    plt.close(fig)


def plot_matrix(plt, scen, outdir):
    os.makedirs(outdir, exist_ok=True)
    graded = [(a, r) for a, r in scen if not a["supplementary"]]

    def save(fig, name):
        fig.savefig(os.path.join(outdir, name), dpi=170, bbox_inches="tight")
        plt.close(fig)

    # 1+2: spread of every command / execution against that scenario's own limit
    def spread(key, crit, fname, xlabel, title):
        fig, ax = plt.subplots(figsize=(8.6, 0.85 * len(graded) + 1.3))
        for i, (a, runs) in enumerate(graded):
            y = len(graded) - 1 - i
            vals = [v for r in runs for v in (r[key].values() if isinstance(r[key], dict) else r[key])]
            if not vals:
                continue
            floor = 0.01                              # log axis: 0 has no position
            jit = [y + 0.26 * (((k * 0.618034) % 1) * 2 - 1) for k in range(len(vals))]
            ax.scatter([max(v, floor) for v in vals], jit, s=9, alpha=0.35, color=SERIES[0], lw=0)
            med = statistics.median(vals)
            ax.plot([max(med, floor)] * 2, [y - 0.36, y + 0.36], color=INK, lw=2)
            ax.annotate(f"median {med:.2f}, worst {max(vals):.2f}", (floor, y + 0.38),
                        fontsize=8.5, color=INK, va="bottom")
            if a["tolerance_ms"] and a["criterion"] == crit:
                ax.plot([a["tolerance_ms"]] * 2, [y - 0.36, y + 0.36], color=LIMIT, lw=2, ls=(0, (3, 1.5)))
                ax.annotate(f" limit {a['tolerance_ms']:g}", (a["tolerance_ms"], y), fontsize=8.5,
                            color=INK, va="center")
        ax.set_xscale("log")
        ax.set_xlim(0.009, 100)
        ax.set_xticks([0.01, 0.1, 1, 10, 100], ["≤0.01", "0.1", "1", "10", "100"])
        ax.set_yticks(range(len(graded)), [a["title"] for a, _ in reversed(graded)], color=INK)
        ax.set_ylim(-0.55, len(graded) - 0.2)
        ax.grid(axis="y", visible=False)
        ax.set(xlabel=xlabel, title=title)
        save(fig, fname)

    spread("_divergence", "divergence", "divergence.png", "milliseconds (log scale); black bar = median",
           "How far apart the four clients fired, one dot per command")
    spread("_abs_err", "target_error", "target_error.png", "milliseconds (log scale); black bar = median",
           "How far each execution was from the server deadline")

    # 3: offset convergence, first run of each scenario
    fig, axes = plt.subplots(1, len(graded), figsize=(3.1 * len(graded), 2.9), squeeze=False)
    for ax, (a, runs) in zip(axes[0], graded):
        for i, (name, (t, e)) in enumerate(runs[0]["_convergence"].items()):
            pts = [(x, y) for x, y in zip(t, e) if x <= 10]
            ax.plot([p[0] for p in pts], [p[1] for p in pts], color=SERIES[i % len(SERIES)], lw=1.3, label=name)
        lim = max([1.0] + [abs(v) * 1.1 for _, e in runs[0]["_convergence"].values() for v in e[:100]])
        ax.axhline(0, color=MUTED, lw=0.8)
        ax.set_ylim(-lim, lim)
        ax.set(title=a["title"], xlabel="seconds")
    axes[0][0].set_ylabel("offset error (ms)")
    h, l = axes[0][0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=4, bbox_to_anchor=(0.5, 1.1))
    fig.tight_layout()
    save(fig, "offset_convergence.png")

    # 4: RTT distribution
    fig, axes = plt.subplots(1, len(graded), figsize=(3.1 * len(graded), 2.7), squeeze=False)
    for ax, (a, runs) in zip(axes[0], graded):
        v = [x for r in runs for x in r["_rtts"]]
        lo, hi = percentile(v, 0.001), percentile(v, 0.999)
        ax.hist(v, bins=40, range=(lo, max(hi, lo + 0.1)), color=SERIES[0])
        ax.set_title(f"{a['title']}\nmean {statistics.fmean(v):.2f} ms, st. dev. {statistics.pstdev(v):.2f} ms",
                     fontsize=9.5)
        ax.set_xlabel("RTT (ms)")
        ax.grid(axis="x", visible=False)
    axes[0][0].set_ylabel("sync samples")
    fig.tight_layout()
    save(fig, "rtt.png")

    # 5: outcomes of every (command, client) pair
    fig, ax = plt.subplots(figsize=(8.6, 0.55 * len(scen) + 1.5))
    used = [k for k in OUTCOMES if any(a["outcomes"][k] for a, _ in scen)]
    for i, (a, _) in enumerate(scen):
        y, left, total = len(scen) - 1 - i, 0.0, max(1, a["opportunities"])
        for k in used:
            w = 100.0 * a["outcomes"][k] / total
            if w:
                ax.barh(y, w, left=left, height=0.55, color=OUTCOME_COLOR[k], edgecolor="white", lw=1.5)
                if w > 6 and k != "executed":
                    ax.annotate(f"{w:.0f}%", (left + w / 2, y), ha="center", va="center", fontsize=8.5, color=INK)
            left += w
        ax.annotate(f"{100 * a['outcomes']['executed'] / total:.1f}% executed and confirmed", (1, y),
                    va="center", fontsize=8.5, color="white")
    ax.set_yticks(range(len(scen)), [a["title"] for a, _ in reversed(scen)], color=INK)
    ax.set(xlim=(0, 100), xlabel="% of commands sent to clients")
    ax.grid(axis="y", visible=False)
    ax.legend([plt.Rectangle((0, 0), 1, 1, color=OUTCOME_COLOR[k]) for k in used],
              [OUTCOME_LABEL[k] for k in used], loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, fontsize=9)
    save(fig, "outcomes.png")
    print(f"comparison plots saved to {outdir}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run_dir", nargs="?", help="one run folder (default: the newest)")
    p.add_argument("--matrix", metavar="DIR", help="folder written by run_experiments.py")
    a = p.parse_args(argv)
    if a.matrix:
        return 0 if matrix(a.matrix) else 1
    run_dir = a.run_dir
    if not run_dir:
        runs = glob.glob(os.path.join(HERE, "results", "baseline_*"))
        if not runs:
            p.error("no results found; give a run folder")
        run_dir = max(runs, key=os.path.getmtime)
    if not os.path.exists(os.path.join(run_dir, "commands.csv")):
        p.error(f"{run_dir}: no commands.csv (did the run finish?)")
    r = analyse_run(run_dir)
    print_run(r)
    plt = get_plt()
    if plt:
        out = os.path.join(run_dir, "plots.png")
        plot_run(plt, r, out)
        print(f"plots saved to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
