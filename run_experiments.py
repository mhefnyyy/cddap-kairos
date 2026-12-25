#!/usr/bin/env python3
"""
Run the Phase 2 test matrix (Member 4): one command, every scenario.

For each scenario: apply the netem profile, run 1 server + 4 clients for the
requested number of commands, capture a PCAP, save everything needed to
reproduce the run, and ALWAYS clear netem afterwards (also after Ctrl-C, SIGTERM or
an error).  Failed runs are kept: nothing is deleted or re-run automatically.

    sudo python3 run_experiments.py                      # 4 scenarios x 5 runs x 50 commands
    sudo python3 run_experiments.py --supplementary      # + late_loss and the late-arrival test
    sudo python3 run_experiments.py --profile bursty_loss --runs 1 --commands 10
    python3 run_experiments.py --no-netem --runs 1 --commands 5     # dry run, any OS

netem needs Linux and root.  On macOS / Windows: scripts/run_experiments_in_docker.sh
Output: results/matrix_<stamp>/<profile>/<profile>_<stamp>_seed<N>/ ; then
        python3 analyze.py --matrix results/matrix_<stamp>
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import shutil
import signal
import subprocess
import sys

import run_baseline

HERE = os.path.dirname(os.path.abspath(__file__))
NETEM = os.path.join(HERE, "scripts", "netem.sh")

# tolerance_ms and criterion are what analyze.py judges the run against.
#   divergence   : all clients within tolerance of each other
#   target_error : every execution within tolerance of the server deadline
#   late_drop    : expired commands dropped, never executed; no timing tolerance
PROFILES = {
    "baseline": dict(netem="", tolerance_ms=5.0, criterion="divergence", lead_ms=500,
                     title="Baseline"),
    "symmetric_delay": dict(netem="delay 50ms", tolerance_ms=15.0, criterion="target_error",
                            lead_ms=500, title="Symmetric delay"),
    "high_jitter": dict(netem="delay 40ms 20ms", tolerance_ms=25.0, criterion="target_error",
                        lead_ms=500, title="High jitter"),
    # The project text sets no number for this one; +/-15 ms is its general target.
    "bursty_loss": dict(netem="loss 5% 10%", tolerance_ms=15.0, criterion="target_error",
                        lead_ms=500, title="Bursty loss", allow_loss=True),
    "late_loss": dict(netem="delay 200ms 150ms loss 5% 10%", tolerance_ms=None,
                      criterion="late_drop", lead_ms=300, title="Late arrivals + loss",
                      allow_loss=True, supplementary=True),
}
GRADED = [k for k, v in PROFILES.items() if not v.get("supplementary")]


def sh_out(cmd) -> str:
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return r.stdout.strip()
    except OSError as e:
        return f"unavailable ({e})"


def first_line(cmd) -> str:
    return (sh_out(cmd).splitlines() or [""])[0]


class Netem:
    """Context manager: the impairment is removed however the block ends."""

    def __init__(self, iface: str, profile: str, seed: int, enabled: bool):
        self.iface, self.profile, self.seed, self.enabled = iface, profile, seed, enabled
        self.applied = "(netem disabled: dry run)"

    def __enter__(self):
        if self.enabled:
            try:
                r = subprocess.run(["bash", NETEM, "apply", self.iface, self.profile, str(self.seed)],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                self.applied = r.stdout.strip()
                if r.returncode:
                    raise RuntimeError(f"netem could not be applied: {self.applied}")
            except BaseException:
                self.clear()
                raise
        return self

    def clear(self):
        if self.enabled:
            subprocess.run(["bash", NETEM, "clear", self.iface], stdout=subprocess.DEVNULL)

    def __exit__(self, *exc):
        self.clear()
        return False


def preflight(a):
    if a.no_netem:
        return
    if not sys.platform.startswith("linux"):
        sys.exit("netem needs Linux. Use scripts/run_experiments_in_docker.sh, or --no-netem for a dry run.")
    missing = [t for t in ("tc", "tcpdump") if not shutil.which(t)]
    if missing:
        sys.exit(f"missing tools: {', '.join(missing)}  (Ubuntu: sudo apt install -y iproute2 tcpdump)")
    if os.geteuid() != 0:
        sys.exit("netem and tcpdump need root: run with sudo.")
    with Netem(a.iface, "symmetric_delay", 1, True):
        pass        # fails here, before any run, if the kernel has no netem


def environment(a) -> dict:
    return {
        "date": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "command_line": " ".join([os.path.basename(sys.executable)] + sys.argv),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "git_commit": os.environ.get("KAIROS_GIT_COMMIT") or first_line(["git", "-C", HERE, "rev-parse", "HEAD"]),
        "tc": first_line(["tc", "-V"]),
        "tcpdump": first_line(["tcpdump", "--version"]),
        "cpus": os.cpu_count(),
        "interface": a.iface,
        "netem_enabled": not a.no_netem,
        "runs": a.runs, "commands": a.commands, "clients": a.clients, "first_seed": a.seed,
        "seed_note": "seed controls the client skews; netem gets the same seed where supported, "
                     "but packet timing still varies, so runs are repeatable in setup, not bit-identical",
    }


def run_profile(a, name: str, root: str) -> list:
    prof = PROFILES[name]
    out = []
    for i in range(a.runs):
        seed = a.seed + i
        args = argparse.Namespace(
            clients=a.clients, commands=a.commands, lead_ms=prof["lead_ms"],
            interval_ms=1000, tolerance_ms=prof["tolerance_ms"] or 1e9, repeat=1, seed=seed,
            port=a.port, pcap=not a.no_netem and not a.no_pcap, capture_if=a.iface,
            results_root=os.path.join(root, name), label=name)
        with Netem(a.iface, name, seed, not a.no_netem) as nm:
            summary = run_baseline.one_run(args, 0)
        d = summary["outdir"]
        pcap = os.path.join(d, "capture.pcap")
        meta = {
            "profile": name, "title": prof["title"], "netem": "none (dry run)" if a.no_netem else prof["netem"] or "none",
            "netem_applied": nm.applied.splitlines(), "tolerance_ms": prof["tolerance_ms"],
            "criterion": prof["criterion"], "allow_loss": prof.get("allow_loss", False),
            "supplementary": prof.get("supplementary", False),
            "seed": seed, "skews_ms": summary["skews_ms"], "clients": a.clients,
            "commands": a.commands, "lead_ms": prof["lead_ms"], "interval_ms": 1000,
            "interface": a.iface, "server_exit_code": summary["server_rc"],
            "pcap_bytes": os.path.getsize(pcap) if os.path.exists(pcap) else 0,
        }
        with open(os.path.join(d, "profile.json"), "w") as f:
            json.dump(meta, f, indent=2)
        out.append(d)
    return out


def late_arrival(a, root: str) -> bool:
    """Controlled expired / duplicate / stale-session commands, clean and under jitter."""
    ok = True
    for name, prof in (("late_arrival_clean", "baseline"), ("late_arrival_high_jitter", "high_jitter")):
        with Netem(a.iface, prof, a.seed, not a.no_netem):
            r = subprocess.run([sys.executable, os.path.join(HERE, "scripts", "late_arrival_test.py"),
                                "--strict-session", "--outdir", os.path.join(root, name)],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(f"{name}: {(r.stdout.strip().splitlines() or ['no output'])[-1]}")
        ok &= r.returncode == 0
    return ok


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--profile", action="append", choices=list(PROFILES),
                   help="run only this scenario (repeatable); default: the four graded ones")
    p.add_argument("--runs", type=int, default=5, help="repetitions per scenario")
    p.add_argument("--commands", type=int, default=50)
    p.add_argument("--clients", type=int, default=4)
    p.add_argument("--seed", type=int, default=1, help="seed of the first run; +1 per repetition")
    p.add_argument("--iface", default="lo")
    p.add_argument("--port", type=int, default=5600)
    p.add_argument("--supplementary", action="store_true",
                   help="also run late_loss (at most 2 runs) and the controlled late-arrival test")
    p.add_argument("--no-netem", action="store_true", help="dry run without impairment or PCAP")
    p.add_argument("--no-pcap", action="store_true")
    p.add_argument("--outdir", default=None)
    a = p.parse_args(argv)
    preflight(a)

    # SIGTERM must unwind the stack too, or netem would stay on the interface
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))

    names = list(a.profile or GRADED)
    root = os.path.abspath(a.outdir or os.path.join(
        HERE, "results", "matrix_" + dt.datetime.now().strftime("%Y%m%d-%H%M%S")))
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "environment.json"), "w") as f:
        json.dump(environment(a), f, indent=2)

    ok = True
    for name in names:
        print(f"\n######## {PROFILES[name]['title']}  [netem: {PROFILES[name]['netem'] or 'none'}] ########",
              flush=True)
        run_profile(a, name, root)
    if a.supplementary:
        if "late_loss" not in names:
            extra = argparse.Namespace(**{**vars(a), "runs": min(a.runs, 2)})
            print("\n######## Supplementary: late arrivals + loss ########", flush=True)
            run_profile(extra, "late_loss", root)
        ok &= late_arrival(a, root)

    print()
    import analyze
    ok &= analyze.matrix(root)
    print(f"\nresults: {root}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
