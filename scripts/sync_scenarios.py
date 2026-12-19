#!/usr/bin/env python3
"""
Member 2 development runner: real server + 4 real clients through delay_proxy.py,
then the ground-truth check from sync_truth.py.  Works on Windows and Linux,
no root needed.  (The graded runs still use netem on Linux; see run_experiments.)

    python scripts/sync_scenarios.py --profile symmetric_delay --commands 50 --repeat 5
    python scripts/sync_scenarios.py --profile all --commands 30 --repeat 3

Profiles (per-direction delay, so 'symmetric_delay' = 50 ms each way, the same
as netem "delay 50ms" on loopback):
    baseline          no impairment (still through the proxy)
    symmetric_delay   50 ms up, 50 ms down
    asymmetric_delay  80 ms up, 50 ms down   (expected offset bias: 15 ms)
    high_jitter       40 +- 20 ms each way
    bursty_loss       5% loss, 10% correlation, each way
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from sync_truth import analyse  # noqa: E402

PROFILES = {
    "baseline":         dict(up=0, upj=0, down=0, downj=0, loss=0.0, corr=0.0, tol=5.0),
    "symmetric_delay":  dict(up=50, upj=0, down=50, downj=0, loss=0.0, corr=0.0, tol=15.0),
    "asymmetric_delay": dict(up=80, upj=0, down=50, downj=0, loss=0.0, corr=0.0, tol=15.0),
    "high_jitter":      dict(up=40, upj=20, down=40, downj=20, loss=0.0, corr=0.0, tol=25.0),
    "bursty_loss":      dict(up=0, upj=0, down=0, downj=0, loss=0.05, corr=0.10, tol=5.0),
}


def run_once(profile: str, seed: int, a) -> dict:
    pr = PROFILES[profile]
    rng = random.Random(seed)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = os.path.join(a.results_root, profile, f"{stamp}_seed{seed}")
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ, PYTHONPATH=ROOT, PYTHONUNBUFFERED="1")
    py = sys.executable
    logs, procs = [], []

    def start(cmd, logname):
        f = open(os.path.join(out, logname), "w")
        logs.append(f)
        pr_ = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT)
        procs.append(pr_)
        return pr_

    duration = a.commands * a.interval_ms / 1000 + 20
    server = start([py, "-m", "kairos.server", "--port", str(a.port), "--clients", "4",
                    "--commands", str(a.commands), "--lead-ms", str(a.lead_ms),
                    "--interval-ms", str(a.interval_ms), "--seed", str(seed),
                    "--tolerance-ms", str(pr["tol"]), "--outdir", out], "server.log")
    start([py, os.path.join(HERE, "delay_proxy.py"), "--listen-port", str(a.proxy_port),
           "--server", f"127.0.0.1:{a.port}", "--up-delay-ms", str(pr["up"]),
           "--up-jitter-ms", str(pr["upj"]), "--down-delay-ms", str(pr["down"]),
           "--down-jitter-ms", str(pr["downj"]), "--loss", str(pr["loss"]),
           "--loss-corr", str(pr["corr"]), "--seed", str(seed),
           "--duration-s", str(duration + 10)], "proxy.log")
    time.sleep(0.5)
    skews = [0.0] + [round(rng.uniform(-200.0, 200.0), 1) for _ in range(3)]
    for i, sk in enumerate(skews):
        start([py, "-m", "kairos.client", "--server", "127.0.0.1", "--port", str(a.proxy_port),
               "--name", f"c{i + 1}", "--clock-skew-ms", str(sk), "--duration-s", str(duration),
               "--outdir", out], f"c{i + 1}.log")
        time.sleep(0.1)
    try:
        server.wait(timeout=duration + 30)
    finally:
        time.sleep(1.0)
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        for f in logs:
            f.close()
    meta = dict(profile=profile, seed=seed, skews_ms=skews, commands=a.commands,
                lead_ms=a.lead_ms, proxy=pr, python=sys.version.split()[0], platform=sys.platform)
    with open(os.path.join(out, "profile.json"), "w") as f:
        json.dump(meta, f, indent=2)
    res = analyse(out)
    res["profile"], res["tol"] = profile, pr["tol"]
    res["true_pass"] = (res["incomplete"] == 0 and res["abs_target_err_max"] is not None
                        and (res["true_div_max"] <= pr["tol"] if profile in ("baseline", "bursty_loss")
                             else res["abs_target_err_max"] <= pr["tol"]))
    return res


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--profile", default="symmetric_delay", choices=list(PROFILES) + ["all"])
    p.add_argument("--commands", type=int, default=50)
    p.add_argument("--repeat", type=int, default=5)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--lead-ms", type=int, default=500)
    p.add_argument("--interval-ms", type=int, default=1000)
    p.add_argument("--port", type=int, default=5600)
    p.add_argument("--proxy-port", type=int, default=5700)
    p.add_argument("--results-root", default=os.path.join(ROOT, "results", "dev_proxy"))
    a = p.parse_args()
    profiles = list(PROFILES) if a.profile == "all" else [a.profile]
    cols = ["profile", "run", "commands", "incomplete", "true_div_max", "abs_target_err_max",
            "offset_err_med_abs", "offset_err_p95_abs", "rtt_mean", "rtt_std_ms", "true_pass"]
    rows = []
    for prof in profiles:
        for i in range(a.repeat):
            r = run_once(prof, a.seed + i, a)
            rows.append(r)
            print(",".join(str(round(r[c], 3)) if isinstance(r[c], float) else str(r[c]) for c in cols),
                  flush=True)
    out = os.path.join(a.results_root, "summary.csv")
    write_header = not os.path.exists(out)
    with open(out, "a") as f:
        if write_header:
            f.write(",".join(cols) + "\n")
        for r in rows:
            f.write(",".join(str(round(r[c], 3)) if isinstance(r[c], float) else str(r[c])
                             for c in cols) + "\n")
    print(f"summary appended to {out}")


if __name__ == "__main__":
    main()
