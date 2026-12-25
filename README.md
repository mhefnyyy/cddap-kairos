# KAIROS/1 — CDDAP (Project 3: Synchronized Tactical Breach)

CSE 361 Computer Networks — Major Task, Fall 2026 — **Phase 2 (features and tests)**

KAIROS/1 (*Keyed Action Issuance with Round-trip Offset Synchronization*) is our UDP protocol in
which a server (the time authority) makes 4 or more clients perform an action at the same
absolute instant. Clients estimate their clock offset from the server with the four-timestamp
method, smoothed by our RTT-weighted rolling offset (RWO) filter. The server then sends
`EXECUTE_AT(target_time)`, and every client fires when its offset-corrected clock reaches that
time. Commands that arrive after their deadline are dropped and reported, never executed late.

**Team**

| Name | ID |
|---|---|
| Marwan Mohamed Hefny | 24P0283 |
| Mohamed Ahmed Mohamed Taher | 24P0258 |
| Mohamed Ahmed Adel El Etribby | 24P0366 |
| Youssef Mohamed Aboghanima | 24P0354 |

**Phase 2 roles**

| Role | Member | Owns |
|---|---|---|
| Member 1: protocol and server | Mohamed Ahmed Adel El Etribby | `kairos/protocol.py`, `kairos/server.py`, session epoch, packet validation, server-side readiness |
| Member 2: clock synchronization | Marwan Mohamed Hefny | `kairos/clock_sync.py`, `tests/test_sync.py`, sync scripts, Symmetric Delay scenario |
| Member 3: deadline scheduler | Mohamed Ahmed Mohamed Taher | `kairos/scheduler.py`, `tests/test_scheduler.py`, High Jitter and late-arrival tests |
| Member 4: experiments and analysis | Youssef Mohamed Aboghanima | `run_experiments.py`, `analyze.py`, `scripts/netem.sh`, PCAPs, result tables and plots, Bursty Loss scenario |

**Demo video:** _add the link here_

---

## Contents

1. [Status](#1-status)
2. [Repository layout](#2-repository-layout)
3. [Requirements](#3-requirements)
4. [Quick start](#4-quick-start)
5. [Running the server and clients by hand](#5-running-the-server-and-clients-by-hand)
6. [Phase 2 scenarios (netem, Linux)](#6-phase-2-scenarios-netem-linux)
7. [Testing without netem (delay proxy, any OS)](#7-testing-without-netem-delay-proxy-any-os)
8. [How the client works](#8-how-the-client-works)
9. [Output files](#9-output-files)
10. [Analysis tools](#10-analysis-tools)
11. [Protocol summary](#11-protocol-summary)
12. [Team workflow](#12-team-workflow)

---

## 1. Status

| Item | State |
|---|---|
| Phase 1: proposal, Mini-RFC sections 1–3, INIT + DATA prototype, baseline script | Done |
| Clock sync module (`clock_sync.py`): validation, readiness, session reset, race fix | Done, 30 unit tests |
| Deadline scheduler (`scheduler.py`): offset snapshot, duplicates, late drops, readiness | Done, unit tests + late-arrival test |
| Wire-format amendment, session epoch, `SYNC_READY` flag, packet validation | Done (Member 1, PR #8). See `docs/member1-rfc-section4.md` |
| Retransmission of `EXECUTE_AT` / `ACTION_CONFIRM` under loss | Not used, by design (Member 1, section 4.3). A missing confirmation is reported as *unknown* |
| Baseline scenario | Done: worst divergence 0.41 ms (5 ms allowed) |
| Symmetric Delay scenario, graded netem runs (5 × 50 commands) | Done on the merged code: pass 5/5, worst error 1.18 ms (±15 ms allowed), 5 PCAPs. `results/member2_20261219-015512/`, table in `docs/rfc/section_5_clock_sync.md` |
| Full test matrix with netem (4 scenarios × 5 runs × 50 commands, 20 PCAPs) | Done: 20/20 runs pass. `results/matrix_20261225-182303/MATRIX.md` |
| High Jitter scenario | Done: worst error 8.74 ms (±25 ms allowed) |
| Bursty Loss scenario | Done: worst error 0.32 ms; 8 of 1000 commands and 18 confirmations lost |
| Late arrivals (extra scenario and controlled test) | Done: every late command dropped, none executed |
| Mini-RFC sections 4–7 | Drafts: `docs/member1-rfc-section4.md` (3 amendment + 4), `docs/rfc/sections_5_7_deadline_walkthrough.md` (5.x + 7), `docs/rfc/section_5_clock_sync.md` (5.y), `docs/rfc/section_6_evaluation.md` (6). The final report joins them: `docs/KAIROS_Phase2_Report.pdf` |

The final report, `docs/KAIROS_Phase2_Report.pdf`, holds the whole Mini-RFC (sections 1–8).

**Where the results are** (under `results/`)

| Folder | What it holds |
|---|---|
| `matrix_20261225-182303/` | The graded runs: 4 scenarios × 5 runs, the extra late-arrival runs, PCAPs, tables and graphs |
| `matrix_20261225-181804/` | A quick check with 5 commands per scenario. Its Symmetric Delay run failed (23.65 ms) and is kept |
| `member2_20261219-015512/` | Symmetric Delay runs from 19 December, and the unequal delay runs (proxy) |
| `member3_20261218-234949/`, `member3_20261218-234918/` | High Jitter and late-arrival runs from 18 December |

## 2. Repository layout

```
cddap-kairos/
├── kairos/
│   ├── protocol.py      wire format: 16-byte header, 7 message types, Fletcher-16, hex dump
│   ├── server.py        time authority + coordinator           (python -m kairos.server)
│   ├── client.py        executor: registration, sync loop, I/O  (python -m kairos.client)
│   ├── clock_sync.py    clock synchronization: probes, validation, RWO filter, readiness, session
│   ├── scheduler.py     deadline scheduler: admission, duplicates, late drops, executor thread
│   └── packetlog.py     CSV packet logger (every TX/RX/DROP with µs timestamps)
├── tests/
│   ├── test_basic.py        encoding, checksum, RWO filter, late drop
│   ├── test_protocol.py     body formats, header and value validation
│   ├── test_server.py       server registration, readiness, confirmations
│   ├── test_session.py      epochs, re-registration, stale packets (server and client)
│   ├── test_sync.py         clock sync (fake clock): math, validation, readiness, session, races
│   ├── test_scheduler.py    scheduler (fake clock): admission, ordering, shutdown, client wiring
│   └── test_analysis.py     analysis metrics, outcome reconciliation, netem cleanup
├── scripts/
│   ├── netem.sh                   apply/clear netem profiles (Linux, sudo)
│   ├── run_experiments_in_docker.sh  the whole test matrix inside Docker (macOS / Windows)
│   ├── run_member3_experiments.sh High Jitter + late-arrival experiments, packed as .tar.gz
│   ├── run_in_docker.sh           the same experiments inside Docker (real netem on Mac/Windows)
│   ├── run_member2_experiments.sh Symmetric Delay (graded) + sync accuracy + asymmetric test, as .tar.gz
│   ├── run_member2_in_docker.sh / .ps1  the same inside Docker (bash, or PowerShell on Windows)
│   ├── late_arrival_test.py       controlled on-time / late / duplicate / stale-session test
│   ├── summarize_runs.py          aggregate repeated runs: min/median/max, true error
│   ├── delay_proxy.py             per-direction delay/jitter/loss proxy (dev tool, any OS)
│   ├── sync_scenarios.py          server + proxy + 4 clients per profile, with truth check
│   ├── sync_truth.py              ground-truth sync accuracy of any run folder
│   └── sync_eval.py               offline comparison of offset filters and window sizes
├── docs/
│   ├── member1-rfc-section4.md                    3 wire-format amendment + 4 procedures (Member 1)
│   ├── rfc/sections_5_7_deadline_walkthrough.md   5.x deadline execution + 7 walkthrough (Member 3)
│   ├── rfc/section_5_clock_sync.md                5.y clock synchronization (Member 2)
│   ├── rfc/section_6_evaluation.md                6 experimental evaluation (Member 4)
│   └── experiments_member3.md     step-by-step VM setup for the netem experiments
├── run_baseline.py      Baseline scenario: 1 server + 4 clients, pass/fail
├── run_baseline.sh / .bat   wrappers for Linux/macOS and Windows
├── run_experiments.py   the Phase 2 test matrix: every scenario, netem, PCAPs, metadata
├── analyze.py           metrics + plots for one run, or --matrix for all scenarios
└── results/             one folder per run: logs, CSVs, summary.json (+ capture.pcap)
```

## 3. Requirements

* Python **3.8+** (tested on 3.12 and 3.13). The protocol, tests and scripts use the
  **standard library only**.
* Optional: `matplotlib` for `analyze.py` plots; `tcpdump` for PCAPs (`--pcap`).
* Runs on Linux, Windows and macOS. **netem (the Phase 2 scenarios) needs Linux**: use a Linux VM
  (see `docs/experiments_member3.md`), Docker (`scripts/run_in_docker.sh`), or WSL2 if its kernel has
  `sch_netem`. Check with `sudo tc qdisc add dev lo root netem delay 1ms && sudo tc qdisc del dev lo root`.

## 4. Quick start

```bash
git clone https://github.com/mhefnyyy/cddap-kairos.git
cd cddap-kairos

python3 -m unittest discover -s tests -v          # all unit tests (Windows: python instead of python3)
./run_baseline.sh                                  # Windows: run_baseline.bat
python3 run_baseline.py --clients 4 --commands 10 --repeat 5 --seed 1
python3 analyze.py                                 # metrics + plots of the latest run
```

`run_baseline.py` starts the server on UDP 5600 and 4 local clients. Each client gets a seeded
*simulated clock skew* (for example −146 ms or +139 ms), so the offset estimator does real work on
one PC. It then issues the commands with a 500 ms lead and prints PASS or FAIL. The exit code is 0
on PASS: every command confirmed by every client, and divergence at most `--tolerance-ms`
(default 5 ms).

## 5. Running the server and clients by hand

```bash
# terminal 1: time authority, waits for 4 clients, issues 10 commands
python3 -m kairos.server --port 5600 --clients 4 --commands 10 --lead-ms 500 --outdir results/manual

# terminals 2-5: executors (--clock-skew-ms only simulates a wrong local clock)
python3 -m kairos.client --server 127.0.0.1 --port 5600 --name c1 --outdir results/manual
python3 -m kairos.client --server 127.0.0.1 --port 5600 --name c2 --clock-skew-ms -146 --outdir results/manual --verbose
python3 -m kairos.client --server 127.0.0.1 --port 5600 --name c3 --clock-skew-ms 139  --outdir results/manual
python3 -m kairos.client --server 127.0.0.1 --port 5600 --name c4 --clock-skew-ms 105  --outdir results/manual
```

| Option | Where | Meaning |
|---|---|---|
| `--lead-ms 0` | server | random 300–1000 ms lead per command |
| `--interval-ms`, `--warmup-s`, `--tolerance-ms`, `--seed` | server | command spacing, sync warm-up, pass threshold, randomness |
| `--sync-interval-ms` | both | SYNC_REQ period (default 100 ms) |
| `--window` | client | RWO filter window (default 8 samples) |
| `--min-sync-samples` | client | valid samples needed before the clock is READY (default: the full window, 8) |
| `--sync-max-age-ms` | client | clock becomes STALE without a valid sample this long (default 1000) |

To use two machines, give the server's real IP in `--server`, run the server with
`--bind 0.0.0.0`, and allow UDP 5600 in the firewall.

## 6. Phase 2 scenarios (netem, Linux)

| Scenario | netem on `lo` | Pass rule (project description) | Owner |
|---|---|---|---|
| Baseline | none | all clients within ±5 ms of each other | all |
| Symmetric Delay | `delay 50ms` | RTT math cancels the delay; within ±15 ms | Member 2 |
| High Jitter | `delay 40ms 20ms` | rolling-average offsets; within ±25 ms | Member 3 |
| Bursty Loss | `loss 5% 10%` | late packets identified and dropped | Member 4 / Member 1 |

On loopback every packet crosses `lo` once in each direction, so `delay 50ms` gives an RTT of
about 100 ms.

**Rules for the evidence:** 50 commands per run, at least 5 runs per scenario (min / median / max),
PCAPs for at least 2 runs, fixed seeds, and netem always cleared afterwards.

```bash
# the whole matrix: 4 scenarios x 5 runs x 50 commands, plus the late-arrival tests (about 25 min)
sudo python3 run_experiments.py --supplementary               # Linux
bash scripts/run_experiments_in_docker.sh                     # macOS / Windows, needs Docker Desktop

sudo python3 run_experiments.py --profile bursty_loss --runs 1 --commands 10     # one quick scenario
python3 analyze.py --matrix results/matrix_<stamp>            # rebuild the tables and graphs
```

`run_experiments.py` clears netem after every run, also after an error or Ctrl-C. Failed runs are kept.
Each run folder gets a `profile.json` (netem command, seed, skews, limits), and the matrix folder gets
`environment.json`, `MATRIX.md`, `matrix_runs.csv`, `matrix_summary.json` and `plots/`.

```bash
# any single scenario by hand with run_baseline.py (example: Symmetric Delay)
sudo bash scripts/netem.sh apply lo symmetric_delay
sudo python3 run_baseline.py --clients 4 --commands 50 --repeat 5 --seed 1 \
     --tolerance-ms 15 --pcap --results-root results/symmetric_delay
sudo bash scripts/netem.sh clear lo
python3 scripts/summarize_runs.py results/symmetric_delay --tolerance-ms 15 --name "Symmetric delay"
python3 scripts/sync_truth.py results/symmetric_delay/baseline_*      # true sync accuracy

# Symmetric Delay + sync accuracy + asymmetric test, one command (Member 2)
bash scripts/run_member2_experiments.sh             # Linux VM; writes results/member2_<stamp>.tar.gz
bash scripts/run_member2_in_docker.sh               # Docker on macOS / Linux
powershell -ExecutionPolicy Bypass -File scripts\run_member2_in_docker.ps1   # Docker Desktop on Windows

# High Jitter + late-arrival experiments, one command (Linux VM)
bash scripts/run_member3_experiments.sh             # writes results/member3_<stamp>.tar.gz

# the same in Docker on macOS / Windows (real netem inside the container)
bash scripts/run_in_docker.sh                       # RUNS=1 COMMANDS=5 for a quick check
```

Profiles in `scripts/netem.sh`: `baseline`, `symmetric_delay`, `high_jitter`, `bursty_loss`, and the
supplementary `late_loss` (loss plus 50 to 350 ms delay, so that some commands really arrive late).
Check that nothing is left behind with `tc qdisc show dev lo`.

## 7. Testing without netem (delay proxy, any OS)

`scripts/delay_proxy.py` sits between the clients and the server and impairs **each direction
separately**. It can therefore also create *asymmetric* delay, which netem on loopback cannot do
easily. Use it to develop on Windows or macOS. It does **not** replace the graded netem runs.

```bash
python3 scripts/sync_scenarios.py --profile symmetric_delay --commands 50 --repeat 5
python3 scripts/sync_scenarios.py --profile all --commands 30 --repeat 3
python3 scripts/sync_eval.py          # offline filter/window comparison -> results/sync_eval.csv
```

The profiles are `baseline`, `symmetric_delay` (50/50 ms), `asymmetric_delay` (80/50 ms),
`high_jitter` (40 ± 20 ms each way) and `bursty_loss` (5%, 10% correlation). Results go to
`results/dev_proxy/`, with one line per run appended to `results/dev_proxy/summary.csv`.

## 8. How the client works

```
receive thread ──SYNC_RESP──▶ clock_sync.ClockSync ◀──register_probe── sync thread (every 100 ms)
      │                          offset_us(), is_ready()
      └──EXECUTE_AT──▶ scheduler.SchedulerRunner ──▶ executor thread fires at the deadline
                                                    └─▶ ACTION_CONFIRM to the server
```

**Clock sync (`kairos/clock_sync.py`).**
* RTT = (T4 − T1) − (T3 − T2) and offset = ((T2 − T1) + (T3 − T4)) / 2, where offset = server clock − client clock.
* Each SYNC_REQ is recorded *before* it is sent and matched by its echoed T1. Unanswered probes expire after 2 s.
* Replies are rejected (logged as `DROP sync_<reason>`) when they are unmatched or a duplicate, expired, have T3 < T2, a negative RTT, or an RTT over 2 s.
* The RWO filter keeps 8 samples, ignores RTT outliers (above median + 3 × MAD) and weights the rest by 1/RTT.
* Clock states: `NO_SAMPLES`, `WARMING_UP`, `READY` (a full window of 8 samples by default, newest under 1 s old) and `STALE`. Only `READY` lets commands run.
* The client is ready for commands when it is registered in an epoch, its clock is `READY`, and a valid reply came within max(3 s, 5 × sync interval). It then sets the `SYNC_READY` flag on its `SYNC_REQ`s. Past that timeout it re-registers.
* The session is the epoch from `WELCOME`. A new epoch, or a re-registration, resets all timing state. Sync replies from another epoch are dropped.

**Scheduler (`kairos/scheduler.py`).**
* The offset is snapshotted once, when a command is admitted, and the firing instant is held on the monotonic clock.
* Every command ends in exactly one outcome: `EXECUTED`, `LATE_DROPPED`, `DUPLICATE`, `REJECTED_NOT_READY`, `REJECTED_SESSION` or `CANCELLED`.
* Command identity is `(session, cmd_id)`.
* Full description: `docs/rfc/sections_5_7_deadline_walkthrough.md`.

## 9. Output files

One folder per run:

| File | Content |
|---|---|
| `packets_server.csv`, `packets_c*.csv` | every datagram sent, received or dropped: µs timestamp, direction, peer, type, seq, flags, length, summary |
| `c*_sync.csv` | each accepted sync sample: `t1_us`…`t4_us`, `rtt_us`, `raw_offset_us`, `filtered_offset_us`, `window_n`, `rtt_jitter_us`, `sync_state`, `session`, `sim_skew_us` |
| `c*_exec.csv` | one row per command outcome: the Phase 1 columns, then `session`, `lead_ms`, `offset_sched_us`, `offset_exec_us`, `overshoot_us`, `target_error_us`, `note` |
| `commands.csv` | per command: issue and target time, confirmations, late drops, `execution_divergence_ms` |
| `confirms.csv` | every `ACTION_CONFIRM` with its error against the target |
| `summary.json` | min/median/max divergence, `deadline_miss_count`, pass/fail |
| `server.log`, `c*.log` | console logs |
| `capture.pcap` | with `--pcap` and tcpdump (Linux) |
| `plots.png` | from `analyze.py` |

**Ground truth on one PC.** Every client shares the real clock, and `sim_skew_us` is the injected
skew. So the true offset is −`sim_skew_us`, and the true execution time is `local_exec_us` −
`sim_skew_us`. `scripts/sync_truth.py` and `scripts/summarize_runs.py` both report accuracy this
way, independently of the client's own estimate.

## 10. Analysis tools

| Command | Gives |
|---|---|
| `python3 analyze.py [run_dir]` | the 4 project metrics, every command's outcome + `plots.png` for one run |
| `python3 analyze.py --matrix <dir>` | tables and comparison graphs over all scenarios and runs |
| `python3 scripts/summarize_runs.py <dir> --tolerance-ms N --name "..."` | min/median/max over repeated runs, true error, missing outcomes, PCAP check |
| `python3 scripts/sync_truth.py <run_dir> [...]` | true divergence, true target error, offset error, RTT variance (ms²) |
| `python3 scripts/sync_eval.py` | simulated error of 5 offset filters × 4 window sizes |
| `python3 -m kairos.protocol` | a sample `EXECUTE_AT` hex dump |

## 11. Protocol summary

16-byte header `!BBBBHQH`: Magic `0x4B` | Version/Type | Flags | Node_ID | Seq_Num | 64-bit µs
Send_Time | Fletcher-16 checksum.

| Type | Message | Direction | Purpose |
|---|---|---|---|
| 0 | `HELLO` | client → server | register |
| 1 | `WELCOME` | server → client | node id, sync interval, minimum lead, epoch, echoed HELLO time |
| 2 | `SYNC_REQ` | client → server | epoch; T1 is the header Send_Time |
| 3 | `SYNC_RESP` | server → client | T1 echoed, T2, epoch; T3 in the header |
| 4 | `EXECUTE_AT` | server → clients | command id, action, target time, lead, epoch |
| 5 | `ACTION_CONFIRM` | client → server | outcome, execution times, offset, RTT, jitter, epoch |
| 6 | `BYE` | both | reason, epoch |

Flags: bit 0 `RETRANSMIT`, bit 1 `URGENT`, bit 2 `SIM_SKEW` (test only), bit 3 `SYNC_READY`.
The server picks a random 64-bit epoch at startup, and every message after `HELLO` carries it. Exact
body formats are in `docs/member1-rfc-section4.md`. The largest datagram is 57 bytes, well under the
256-byte limit.

## 12. Team workflow

* Work on your own branch (`feature/<area>`) and open small pull requests into `main`.
* Before pushing: `python3 -m unittest discover -s tests` and `./run_baseline.sh` must both pass.
* Only the owner edits a module (see *Phase 2 roles*). Ask the owner for interface changes.
* Keep every result folder, including failed runs, and write down why a run failed.
* Never commit with netem still applied on a shared machine: `tc qdisc show dev lo` should show no `netem`.
