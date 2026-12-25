"""Member 4: analysis pipeline and experiment runner, on hand-made result folders."""
import csv
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import analyze            # noqa: E402
import run_experiments    # noqa: E402

T = 1_000_000_000         # an arbitrary server time, us


class FakeRun:
    """Writes a result folder.  execs: {(client, cmd): true error in us, or a status}."""

    def __init__(self, root, execs, commands=(1, 2), skews=(0, 50_000), unconfirmed=(),
                 not_received=(), offset_error=0, meta=None, name="run"):
        self.dir = os.path.join(root, name)
        os.makedirs(self.dir)
        target = {c: T + c * 1_000_000 for c in commands}
        names = [f"c{i + 1}" for i in range(len(skews))]
        self.write("commands.csv", ["cmd_id", "n_late_drops"], [[c, 0] for c in commands])
        confirms, server = [], []
        for i, (n, skew) in enumerate(zip(names, skews)):
            with open(os.path.join(self.dir, f"{n}.log"), "w") as f:
                f.write(f"[{n}] WELCOME: node_id={i + 1}, sync every 100 ms, simulated skew={skew / 1000:+.1f} ms\n")
            self.write(f"{n}_sync.csv", ["ts_local_us", "rtt_us", "filtered_offset_us", "sync_state", "sim_skew_us"],
                       [[T + skew, 1000, -skew + offset_error, "READY", skew],
                        [T + skew + 100_000, 3000, -skew + offset_error, "READY", skew]])
            rows, pkts = [], []
            for c in commands:
                pk = ["EXECUTE_AT", c * 10 + i, target[c] - 500_000]
                server.append([target[c] - 500_000, "TX", *pk, f"cmd={c} action=BREACH"])
                if (n, c) not in not_received:
                    pkts.append([target[c] - 499_000, "RX", *pk, f"cmd={c} action=BREACH"])
                what = execs.get((n, c))
                if isinstance(what, int):
                    local = target[c] + skew + what
                    rows.append([c, "EXECUTED", target[c], 499.0, local, local - skew + offset_error, 5])
                    if (n, c) not in unconfirmed:
                        confirms.append([c, i + 1])
                elif what:
                    rows.append([c, what, target[c], -20.0, "", "", ""])
            self.write(f"{n}_exec.csv", ["cmd_id", "status", "target_server_us", "margin_ms", "local_exec_us",
                                         "corrected_exec_us", "overshoot_us"], rows)
            self.write(f"packets_{n}.csv", self.PK, pkts)
        self.write("confirms.csv", ["cmd_id", "node_id"], confirms)
        self.write("packets_server.csv", self.PK, server + [[T + 10**8, "TX", "BYE", 999, 0, "reason=0"]])
        with open(os.path.join(self.dir, "profile.json"), "w") as f:
            json.dump({"profile": "baseline", "title": "Baseline", "netem": "none", "tolerance_ms": 5.0,
                       "criterion": "divergence", "seed": 1, **(meta or {})}, f)
        with open(os.path.join(self.dir, "summary.json"), "w") as f:
            json.dump({"clients": len(skews), "commands": len(commands)}, f)

    PK = ["ts_us", "direction", "msg_type", "seq", "send_time_us", "summary"]

    def write(self, name, header, rows):
        with open(os.path.join(self.dir, name), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)


class AnalyseRunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def run_of(self, execs, **kw):
        return analyze.analyse_run(FakeRun(self.root, execs, **kw).dir)

    ALL_OK = {("c1", 1): 0, ("c2", 1): 2000, ("c1", 2): 100, ("c2", 2): 400}

    def test_true_divergence_and_error_remove_the_skew(self):
        r = self.run_of(self.ALL_OK)
        self.assertEqual(r["_divergence"], {1: 2.0, 2: 0.3})
        self.assertEqual(r["abs_target_error_ms"]["max"], 2.0)
        self.assertEqual(r["outcomes"]["executed"], 4)
        self.assertTrue(r["pass"], r["failures"])

    def test_offset_error_is_seen_by_ground_truth(self):
        r = self.run_of(self.ALL_OK, offset_error=7000)
        self.assertEqual(r["offset_error_median_ms"], 7.0)

    def test_incomplete_command_has_no_divergence_and_keeps_ids_aligned(self):
        r = self.run_of({("c1", 1): 0, ("c1", 2): 0, ("c2", 2): 1000}, not_received=[("c2", 1)])
        self.assertEqual(r["_divergence"], {2: 1.0})      # not {1: ...} and no zero for cmd 1
        self.assertEqual(r["commands_complete"], 1)
        self.assertEqual(r["outcomes"]["command_lost"], 1)
        self.assertFalse(r["pass"])

    def test_each_outcome_is_told_apart(self):
        r = self.run_of({("c1", 1): 0, ("c2", 1): "LATE_DROPPED", ("c1", 2): 0, ("c2", 2): "REJECTED_NOT_READY"},
                        unconfirmed=[("c1", 2)])
        self.assertEqual({k: v for k, v in r["outcomes"].items() if v},
                         {"executed": 1, "confirm_lost": 1, "late_dropped": 1, "rejected": 1})
        self.assertEqual(r["deadline_miss_count"], 1)
        self.assertEqual(r["late_by_ms"]["max"], 20.0)

    def test_received_command_without_a_record_is_unexplained(self):
        r = self.run_of({("c1", 1): 0, ("c1", 2): 0, ("c2", 2): 0}, meta={"allow_loss": True})
        self.assertEqual(r["outcomes"]["unexplained"], 1)
        self.assertFalse(r["pass"])

    def test_loss_is_accepted_only_where_the_scenario_injects_it(self):
        ex = {("c1", 1): 0, ("c1", 2): 0, ("c2", 2): 0}
        self.assertFalse(self.run_of(ex, not_received=[("c2", 1)], name="a")["pass"])
        self.assertTrue(self.run_of(ex, not_received=[("c2", 1)], name="b", meta={"allow_loss": True})["pass"])

    def test_over_tolerance_fails(self):
        r = self.run_of({**self.ALL_OK, ("c2", 1): 6000})
        self.assertIn("over the 5 ms limit", r["failures"][0])

    def test_loss_rate_counts_matched_datagrams(self):
        r = self.run_of(self.ALL_OK, not_received=[("c2", 1)])
        self.assertEqual(r["network"], {"sent": 4, "received": 3, "loss_pct": 25.0})

    def test_no_executions_is_a_failure_not_zero_divergence(self):
        r = self.run_of({}, not_received=[(c, i) for c in ("c1", "c2") for i in (1, 2)], meta={"allow_loss": True})
        self.assertIsNone(r["divergence_ms"])
        self.assertFalse(r["pass"])

    def test_matrix_keeps_failed_runs(self):
        os.makedirs(os.path.join(self.root, "m"))
        FakeRun(os.path.join(self.root, "m", "baseline"), self.ALL_OK, name="good")
        FakeRun(os.path.join(self.root, "m", "baseline"), {**self.ALL_OK, ("c2", 1): 9000}, name="bad")
        with mock.patch.object(analyze, "get_plt", return_value=None), mock.patch("builtins.print"):
            self.assertFalse(analyze.matrix(os.path.join(self.root, "m")))
        with open(os.path.join(self.root, "m", "matrix_summary.json")) as f:
            a = json.load(f)[0]
        self.assertEqual((a["runs"], a["runs_passed"], a["divergence_ms"]["max"]), (2, 1, 9.0))


class NetemCleanupTest(unittest.TestCase):
    def calls(self, body, apply_rc=0):
        seen = []

        def fake(cmd, **kw):
            seen.append(cmd[2])
            return mock.Mock(returncode=apply_rc if cmd[2] == "apply" else 0, stdout="ok")
        with mock.patch.object(run_experiments.subprocess, "run", side_effect=fake):
            try:
                with run_experiments.Netem("lo", "bursty_loss", 1, True):
                    body()
            except (RuntimeError, KeyboardInterrupt):
                pass
        return seen

    def test_cleared_after_success_error_interrupt_and_failed_apply(self):
        def boom(e):
            raise e
        for body in (lambda: None, lambda: boom(RuntimeError()), lambda: boom(KeyboardInterrupt())):
            self.assertEqual(self.calls(body), ["apply", "clear"])
        self.assertEqual(self.calls(lambda: None, apply_rc=1), ["apply", "clear"])

    def test_profiles_match_the_netem_script(self):
        with open(run_experiments.NETEM) as f:
            script = f.read()
        for name, p in run_experiments.PROFILES.items():
            self.assertIn(f"{name})", script)
            if p["netem"]:
                self.assertIn(f"apply_netem {p['netem']}", script)


if __name__ == "__main__":
    unittest.main()
