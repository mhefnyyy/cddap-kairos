# KAIROS/1 Mini-RFC: Member 3 sections (draft)

This file has two contributions to the Mini-RFC. The first is the **deadline execution** subsection of section 5, *Reliability & Performance Features*. The second is section 7, *Example Use Case Walkthrough*. Text marked `[[TODO …]]` is a placeholder. It gets filled from the Phase 2 experiment runs (high jitter and the controlled late-arrival test) and from the PCAP captures. Every number shown without a TODO comes from the localhost run described in 7.1.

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
| 1 | Session id ≠ current session | `REJECTED_SESSION` | no | none (CSV only) [[TODO: wire code if Member 1 adds one]] |
| 2 | `(session, cmd_id)` already seen | `DUPLICATE` | no | `DUPLICATE` |
| 3 | Clock sync not ready | `REJECTED_NOT_READY` | no | none (CSV only) |
| 4 | `target_local ≤ local_now` | `LATE_DROPPED` | **never** | `LATE_DROPPED` |
| — | otherwise | buffered, later `EXECUTED` | yes | `EXECUTED` |
| — | still queued at shutdown or session change | `CANCELLED` | no | none (CSV only) |

* **Command identity.** `cmd_id` is 16 bits and only unique inside one session, so a command's identity is `(session, cmd_id)`. The client remembers the most recent 4096 identities, which keeps memory bounded. A command that is rejected as not-ready is *not* remembered, so a copy that arrives after synchronization is ready can still execute.
* **Readiness.** For now: at least `--min-sync-samples` (default 4) valid samples in the RWO window. [[TODO: replace with the readiness signal from clock_sync.py once merged.]]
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

| Scenario | Tolerance | Max \|target error\| | Divergence min / median / max | Late drops | Missing |
|---|---|---|---|---|---|
| Baseline (localhost, 2 runs × 20 cmds, pre-Phase-2 runner) | 5 ms | — | max 1.87 ms | 0 | 0 |
| High jitter, `delay 40ms 20ms` (5 runs × 50 cmds) | ±25 ms | [[TODO]] | [[TODO]] | [[TODO]] | [[TODO]] |
| Controlled late arrival (10 on-time, 10 late by 20 ms, 5 duplicates) | — | 0.44 ms (on-time cmds) | n/a | 10/10 dropped and confirmed | 0 |

[[TODO: one paragraph explaining variance in the high-jitter runs; keep failed runs.]]

---

## 7. Example Use Case Walkthrough

### 7.1 Setup

This is one real localhost run: `python run_baseline.py --clients 4 --commands 1 --repeat 1 --seed 3`. There is one server on UDP 5600 and four clients. Each client has a simulated clock skew so the offset estimator does real work. This walkthrough follows client **c2**, whose clock is **104.8 ms behind** the server, so its true offset is ≈ +104.8 ms. All times are µs since the Unix epoch. "Δ" is relative to the server issuing the command, at 1797634857527884.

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

[[TODO: paste one LATE_DROPPED row from `scripts/late_arrival_test.py` output, e.g.
`cmd 2: DEADLINE MISS, arrived 20.xxx ms late -> dropped`, and the matching
`ACTION_CONFIRM status=LATE_DROPPED` on the server.]]

### 7.7 PCAP excerpt

[[TODO: from the high-jitter run, `tcpdump -r <run>.pcap -X 'udp port 5600'`. Show one EXECUTE_AT and its ACTION_CONFIRM, and annotate the 16-byte header: magic, ver/type, flags, node, seq, 64-bit send time, checksum.]]
