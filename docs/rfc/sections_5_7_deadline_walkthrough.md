# KAIROS/1 Mini-RFC: Member 3 sections (draft)

This file has two contributions to the Mini-RFC. The first is the **deadline execution** subsection of section 5, *Reliability & Performance Features*. The second is section 7, *Example Use Case Walkthrough*. Experiment numbers come from the Phase 2 high-jitter run: real Linux netem `delay 40ms 20ms` on `lo` inside a Linux container (Docker Desktop LinuxKit kernel 7.0.14), Python 3.12, 4 clients, 5 runs × 50 commands, 500 ms lead, seeds 1–5, one PCAP per run. They also come from `scripts/late_arrival_test.py`. The walkthrough in section 7 uses a separate un-impaired localhost run, so that the exchange is easy to follow.

---

## 5.x Deadline Execution and Late-Packet Handling

### 5.x.1 Deadline conversion

Every `EXECUTE_AT` carries an absolute deadline `target_server` in the server's clock: 64-bit µs since the Unix epoch. Each client keeps a filtered estimate of `offset = server_clock − local_clock` (see 5.y, Clock Synchronization). On arrival, the client converts the deadline into its own clock:

```
target_local   = target_server − offset_sched
remaining_time = target_local  − local_now
```

*Example (from the project roadmap):* the server deadline is 5000 ms and the offset is −100 ms, so the client is 100 ms ahead. That gives `target_local` = 5100 ms.

### 5.x.2 Offset snapshot policy

The offset estimate keeps changing while a command waits in the buffer. KAIROS/1 therefore fixes one rule:

1. **Snapshot once, at admission.** `offset_sched` is read once, when the command is accepted. That single value is used to compute `target_local`.
2. **Report with the same offset.** `ACTION_CONFIRM` carries `corrected_exec = local_exec + offset_sched`. Scheduling, execution and error are therefore all expressed through one consistent offset. The server computes target error as `corrected_exec − target_server`.
3. **Record the drift separately.** The offset current at the moment of firing (`offset_exec`) goes in the client's exec CSV but is not used in the confirmation. `offset_exec − offset_sched` shows how far the estimate moved while the command was buffered. In the 7.1 run that drift was 6 µs.

*Why not re-read the offset at firing time?* The Phase 1 prototype scheduled with the arrival offset but reported with the firing offset. That mixed two estimates in one measurement, so a filter update between arrival and firing showed up as fake execution error. With a 300–1000 ms lead and a 100 ms sync interval, the window holds 3–10 new samples. That is not enough to justify moving a deadline the client has already committed to.

### 5.x.3 Timers: monotonic waiting

`remaining_time` is converted once into a target on the **monotonic** clock:

```
target_mono = mono_now + (target_local − local_now)
```

The executor waits on `target_mono`. It never waits on the wall clock. A wall-clock step after admission, such as an NTP correction or a manual change, therefore cannot move the firing instant. A step before admission looks like an ordinary offset change and is absorbed by the next sync samples. The executor sleeps on a condition variable until `SPIN_MARGIN` before the deadline: 3 ms on Linux, 25 ms on Windows because of its ~15.6 ms timer granularity. It then busy-waits for sub-millisecond precision. If a new command with an earlier deadline arrives, it wakes the executor out of its sleep.

### 5.x.4 Buffering

Accepted commands go into a min-heap keyed on `(target_mono, arrival order)`. Commands that arrive out of order still fire in deadline order. Commands with identical deadlines are all kept and fire one after another. Scheduling runs in its own executor thread, separate from the UDP receive thread and the synchronization thread. The three threads share the socket and the CSV writers under locks.

### 5.x.5 Admission checks and outcome states

Each received `EXECUTE_AT` goes through these checks in order. Each terminal outcome is logged on its own and never merged with another:

| Order | Check | Outcome | Executed? | ACTION_CONFIRM |
|---|---|---|---|---|
| 1 | Session id ≠ current session | `REJECTED_SESSION` | no | none (CSV only; no wire code yet) |
| 2 | `(session, cmd_id)` already seen | `DUPLICATE` | no | `DUPLICATE` |
| 3 | Clock sync not ready | `REJECTED_NOT_READY` | no | none (CSV only) |
| 4 | `target_local ≤ local_now` | `LATE_DROPPED` | **never** | `LATE_DROPPED` |
| — | otherwise | buffered, later `EXECUTED` | yes | `EXECUTED` |
| — | still queued at shutdown or session change | `CANCELLED` | no | none (CSV only) |

* **Command identity.** `cmd_id` is 16 bits and only unique inside one session, so a command's identity is `(session, cmd_id)`. The integrated client remembers up to 65,535 identities (the maximum command count in one server epoch), which keeps memory bounded. A command that is rejected as not-ready is *not* remembered, so a copy that arrives after synchronization is ready can still execute.
* **Readiness.** At least `--min-sync-samples` valid samples (default: full RWO window, normally 8), a valid registered epoch, and a recent sync response. Readiness is also checked before firing.
* **Session check is integrated.** WELCOME announces the epoch; stale commands are rejected. The earlier controlled test below predates integration; its three stale executions are historical evidence, not current behavior.
* **Late arrivals are never executed.** An expired command is dropped and reported; it is never run late "to recover". A datagram that never arrives produces *no* local record. The analysis reports it as **missing**, never as late.
* **Overshoot is not lateness.** A command that arrived in time but fired slightly after `target_local` is `EXECUTED`, and its `overshoot_us = local_exec − target_local` is recorded.

### 5.x.6 Shutdown

On `BYE`, or when the client's duration limit runs out, shutdown happens in this order:

1. Stop the executor and join its thread.
2. Mark every command still queued as `CANCELLED`.
3. Join the sync thread.
4. Send `BYE`.
5. Close the CSV files and the socket.

No thread is left writing to a closed file.

### 5.x.7 Per-command execution record

Every outcome produces one row of `<client>_exec.csv`. Analytics (section 6) use this as the stable schema. The first 11 columns are the Phase 1 schema, unchanged.

| Column | Meaning |
|---|---|
| `cmd_id`, `action`, `status` | identity and outcome (5.x.5) |
| `arrival_local_us` | local clock when the datagram was processed |
| `target_server_us` | deadline as sent by the server |
| `target_local_us` | `target_server − offset_sched` |
| `margin_ms` | `target_local − arrival` (negative means late) |
| `local_exec_us` | local clock at firing (blank unless EXECUTED) |
| `corrected_exec_us` | `local_exec + offset_sched` |
| `offset_us`, `rtt_us` | offset used for scheduling, last RTT |
| `session`, `lead_ms` | from EXECUTE_AT |
| `offset_sched_us`, `offset_exec_us` | offset snapshot policy (5.x.2) |
| `overshoot_us` | `local_exec − target_local` |
| `target_error_us` | `corrected_exec − target_server` |
| `note` | free text (e.g. "late by 20.000 ms") |

### 5.x.8 Measured performance

**Two error measures.** *Confirmation error* is `corrected_exec − target_server`. It is computed with each client's own offset estimate, so it only shows **scheduling precision**: clock-estimation error cancels out of it. *True error* is the real accuracy. On localhost every node shares one physical clock, and client clocks are shifted by a known injected skew. The true server time of an execution is therefore `local_exec − skew`, which does not depend on the offset estimate. Divergence is measured the same way: true divergence is the latest minus the earliest true execution time across the 4 clients. Acceptance is judged on the **true** values.

**High jitter: netem `delay 40ms 20ms`, tolerance ±25 ms.** 5 runs × 50 commands × 4 clients = 1000 execution opportunities.

| Run (seed) | Complete cmds | Late drops | Missing | Confirmation divergence max (ms) | True divergence min / median / max (ms) | Max true \|target error\| (ms) | PCAP (bytes) |
|---|---|---|---|---|---|---|---|
| 1 (1) | 50/50 | 0 | 0 | 0.156 | 1.89 / 5.60 / 11.71 | 8.10 | 393,154 |
| 2 (2) | 50/50 | 0 | 0 | 0.144 | 0.75 / 5.89 / 13.25 | 9.12 | 392,126 |
| 3 (3) | 50/50 | 0 | 0 | 16.917 | 1.11 / 5.10 / 18.21 | 19.36 | 390,352 |
| 4 (4) | 50/50 | 0 | 0 | 0.171 | 1.83 / 6.21 / 13.66 | 8.58 | 391,828 |
| 5 (5) | 50/50 | 0 | 0 | 0.572 | 1.65 / 6.00 / 12.13 | 8.99 | 390,754 |
| **All** | **250/250** | **0** | **0** | — | median **5.76**, worst **18.21** | worst **19.36** | 5 captures |

All 5 runs are within ±25 ms. Across the 250 commands, the median true divergence is 5.76 ms and the worst is 18.21 ms. Confirmation divergence stays below 0.6 ms in 4 of 5 runs. That confirms the executor fires within a fraction of a millisecond of its own local deadline, and that almost all of the true error comes from **offset estimation under jitter**. With independent uniform 20–60 ms one-way delays, each SYNC sample's offset is biased by half the forward/return asymmetry, which can be up to ±20 ms per sample. The RWO filter (RTT-weighted, MAD outlier rejection) averages this down to a few milliseconds, but it cannot remove it. In **run 3** a single command (cmd 7) shows a 16.9 ms confirmation divergence and a 19.4 ms true error: client 2 executed about 17 ms after its local deadline. The confirmation divergence shows this is a **scheduling overshoot**, not an estimation error. The most likely cause is that the executor thread was descheduled inside the container during the final wait. The run was kept and is reported, not re-run. No command arrived late: with a 500 ms lead, the maximum 60 ms one-way delay always leaves enough margin.

**Controlled late arrival** (`scripts/late_arrival_test.py`: 10 on-time commands with 300 ms lead, 10 commands already 20 ms past their deadline, 5 immediate duplicates, 3 stale-epoch commands; one client with +75 ms skew).

| Condition | EXECUTED | LATE_DROPPED (client CSV / server confirms) | DUPLICATE | Executed twice | Max \|target error\| of on-time cmds | Result |
|---|---|---|---|---|---|---|
| No impairment | 13 (10 on-time + 3 stale) | 10 / 10 | 5 | 0 | 1.51 ms | PASS |
| netem `delay 40ms 20ms` | 13 (10 on-time + 3 stale) | 10 / 10 | 5 | 0 | 0.98 ms | PASS |

Every expired command was dropped and explicitly reported to the server. None was executed late. Duplicates were reported and never executed twice, even when jitter reordered a duplicate ahead of the original.

**Baseline (localhost, no impairment, 2 runs × 20 commands).** Confirmation divergence was at most 1.87 ms, with 0 late drops and 0 missing.

---

## 7. Example Use Case Walkthrough

### 7.1 Setup

Historical pre-integration wire-format example (for current sizes, see [Member 1 wire-format amendment](../member1-rfc-section4.md)). This is one real localhost run: `python run_baseline.py --clients 4 --commands 1 --repeat 1 --seed 3`. There is one server on UDP 5600 and four clients. Each client has a simulated clock skew so the offset estimator does real work. This walkthrough follows client **c2**, whose clock is **104.8 ms behind** the server, so its true offset is ≈ +104.8 ms. All times are µs since the Unix epoch. "Δ" is relative to the server issuing the command, at 1797634857527884.

### 7.2 Registration (INIT)

| Step | Who | Message | Key fields |
|---|---|---|---|
| 1 | c2 → server | `HELLO` (18 B, flag `SIM_SKEW`) | requested sync interval 100 ms |
| 2 | server → c2 | `WELCOME` (21 B) | node_id = 2, sync interval 100 ms, lead_min 300 ms |

### 7.3 Clock synchronization (one SYNC exchange shortly before the command)

| Timestamp | Clock | Value (µs) |
|---|---|---|
| T1, c2 sends `SYNC_REQ` | c2 | 1797634857362062 |
| T2, server receives | server | 1797634857466978 |
| T3, server sends `SYNC_RESP` | server | 1797634857467030 |
| T4, c2 receives | c2 | 1797634857362476 |

```
RTT    = (T4 − T1) − (T3 − T2) = 414 − 52           = 362 µs
offset = ((T2 − T1) + (T3 − T4)) / 2
       = (104916 + 104554) / 2                      = 104735 µs  (raw)
RWO filtered offset (8 samples)                      = 104766 µs
```

The filtered estimate is within ~0.03 ms of the injected skew.

### 7.4 Command distribution (DATA)

| Δ (ms) | Who | Event |
|---|---|---|
| 0.000 | server | issues cmd 1, `BREACH`, lead 500 ms, `target_server` = 1797634858027884 |
| +0.261 | server → c2 | `EXECUTE_AT` (30 B): `cmd=1 action=BREACH target=1797634858027884 lead=500 epoch=1` |
| +0.547 | c2 | receives it. Admission passes all checks (session 1, new id, sync ready, not late). `offset_sched` = 104766 µs, so `target_local` = 1797634857923118. Margin is 499.381 ms; command is buffered |
| +500.0 | c2 | executor fires at `local_exec` = 1797634857923128 (overshoot 10 µs) |
| +500.8 | c2 → server | `ACTION_CONFIRM` (49 B): `status=EXECUTED local_exec=…923128 corrected_exec=…027894 offset=104766 rtt=314` |

`corrected_exec − target_server` = 1797634858027894 − 1797634858027884 = **+10 µs**. The offset at firing was 104760 µs, a drift of 6 µs that is logged but not used (5.x.2).

### 7.5 Server result for this command

| Client | Simulated skew | Offset used (µs) | corrected_exec (µs) | Error |
|---|---|---|---|---|
| c1 | 0 | 27 | …027892 | +8 µs |
| c2 | −104.8 ms | 104766 | …027894 | +10 µs |
| c3 | +17.7 ms | −17731 | …027893 | +9 µs |
| c4 | −52.0 ms | 51999 | …027891 | +7 µs |

Execution divergence (latest − earliest) = **0.003 ms**. The command passes the 5 ms baseline criterion.

### 7.6 Late-arrival example

This comes from a controlled late-arrival run. The client's clock is 75 ms ahead (offset −75066 µs). The scripted server sends cmd 2 with a deadline that has already passed:

```
c1 log : cmd 2: DEADLINE MISS, arrived 20.819 ms late -> dropped
exec   : 2,BREACH,LATE_DROPPED,arrival=1797638140232489,target_server=1797638140136604,
         target_local=1797638140211670,margin_ms=-20.819,...,note="late by 20.819 ms"
TX     : ACTION_CONFIRM cmd=2 status=LATE_DROPPED local_exec=1797638140232489
         corrected_exec=1797638140157423 offset=-75066us rtt=663us
```

`target_local = target_server − offset = …136604 + 75066 = …211670`. That is 20.819 ms before the arrival time of `…232489`, so admission check 4 (5.x.5) rejects the command. It is never buffered and never executed, and the server counts it as a deadline miss.

### 7.7 PCAP excerpt

This is an `EXECUTE_AT` captured with `tcpdump -i lo -w capture.pcap 'udp port 5600'` during a 4-client localhost run, shown with `tcpdump -nn -X`. It is a 30-byte UDP payload, starting at offset 0x1c after the IPv4 and UDP headers:

```
1797638146.032223 IP 127.0.0.1.5600 > 127.0.0.1.58842: UDP, length 30
0x0010:  .... .... .... .... .... .... 4b14 0000
0x0020:  005f 0006 62f1 3f21 0204 5ae6 0001 0100
0x0030:  0662 f13f 28a3 0901 f401
```

| Bytes | Field | Value |
|---|---|---|
| `4b` | Magic | 0x4B (`'K'`) |
| `14` | Version / type | version 1, type 4 = `EXECUTE_AT` |
| `00` | Flags | none |
| `00` | Node ID | 0 (server) |
| `005f` | Sequence | 95 |
| `0006 62f1 3f21 0204` | Send time (64-bit µs) | 1797638146032132 |
| `5ae6` | Fletcher-16 checksum | 0x5AE6 |
| `0001` | Command ID | 1 |
| `01` | Action | 1 = `BREACH` |
| `0006 62f1 3f28 a309` | Target time (64-bit µs) | 1797638146532105 |
| `01f4` | Lead (ms) | 500 |
| `01` | Session / epoch | 1 |

The target is 499.973 ms after the header's send time, which is the 500 ms lead minus the server's processing time between issuing and sending. All multi-byte fields are big-endian (network byte order). The netem runs' captures (`high_jitter/*/capture.pcap` in the results archive) contain the same messages. Under netem, each datagram is additionally held for 20–60 ms on `lo`.
