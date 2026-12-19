# KAIROS/1 Mini-RFC: Member 2 sections (draft)

This file is the **clock synchronization** subsection of section 5, *Reliability & Performance
Features*. Member 3's deadline-execution subsection (5.x, in `sections_5_7_deadline_walkthrough.md`)
refers to it as **5.y**. The key words MUST, SHOULD and MAY are used as in RFC 2119.

Numbers marked *simulated* come from `scripts/sync_eval.py`. Numbers marked *proxy* come from real
KAIROS/1 runs through `scripts/delay_proxy.py`. Numbers marked *netem* come from
`scripts/run_member2_experiments.sh`, which uses real Linux netem.

---

## 5.y Clock Synchronization

### 5.y.1 Estimation

Each client estimates its offset from the server clock with the four-timestamp method. All
timestamps are 64-bit microseconds since the Unix epoch.

| Timestamp | Taken by | Carried in |
|---|---|---|
| T1 | client, when it sends `SYNC_REQ` | `SYNC_REQ` header `Send_Time` (echoed back in the `SYNC_RESP` body) |
| T2 | server, immediately after `recvfrom()` returns | `SYNC_RESP` body |
| T3 | server, when it sends `SYNC_RESP` | `SYNC_RESP` header `Send_Time` |
| T4 | client, when the reply arrives | not sent |

```
RTT            = (T4 − T1) − (T3 − T2)
offset         = ((T2 − T1) + (T3 − T4)) / 2        offset = server clock − client clock
corrected_time = local_time + offset
```

*Example (team roadmap):* T1 = 1100, T2 = 1050, T3 = 1060, T4 = 1210 ms gives RTT = 100 ms and
offset = −100 ms. The client's clock is 100 ms ahead.

The offset is exact when the forward and return one-way delays are equal. Otherwise it is biased by
(forward − return) / 2 (5.y.8).

### 5.y.2 Probe schedule and matching

A client sends one `SYNC_REQ` every `sync_interval` (100 ms, set by `WELCOME`) for as long as it is
registered. The `SYNC_REQ` body carries the session epoch, and the server echoes it in `SYNC_RESP`
(wire format: Member 1's amendment, section 4). While the client is ready (5.y.5) it sets the
`SYNC_READY` header flag, so the server knows it can take commands. Before the datagram is transmitted, the client MUST record the probe (sequence number and
T1) in its probe table. It does this under the same lock that allocates the sequence number.
Otherwise a reply on a fast path can arrive before its probe is recorded and be discarded.

A `SYNC_RESP` is matched to its probe by the echoed T1, so reordered replies are matched correctly.
An unanswered probe expires 2 s after T1. Expiry is by age, never by sequence number, because the
16-bit sequence number wraps. At most 64 probes are kept; beyond that, the oldest is discarded.

### 5.y.3 Sample validation

A client MUST discard a `SYNC_RESP`, and log it as a dropped packet with the reason
(`DROP sync_<reason>`), if any of these hold:

| Reason | Condition |
|---|---|
| `epoch_mismatch` | The epoch in `SYNC_RESP` is not the client's current epoch. This is checked first, so the probe stays outstanding |
| `unmatched` | The echoed T1 is not an outstanding probe: a duplicate, a replay, or a probe from a previous session |
| `expired` | T4 − T1 > 2 s |
| `server_order` | T3 < T2 |
| `negative_rtt` | RTT < 0 |
| `rtt_too_large` | RTT > 2 s |

A discarded sample never changes the offset estimate.

### 5.y.4 RTT-weighted rolling offset (RWO) filter: original mechanism #1

The client keeps the last W = 8 valid (RTT, offset) samples. It excludes samples whose RTT exceeds
median(RTT) + 3 × MAD, and averages the rest with weight w_i = 1 / max(RTT_i, 50 µs):

```
MAD             = median(|RTT_i − median(RTT)|)
filtered_offset = Σ (w_i × offset_i) / Σ w_i
```

A sample with a long RTT has usually queued in one direction, so its offset is lopsided. Excluding
slow outliers and favouring fast samples makes the estimate robust to delay spikes. Under smooth,
uniformly distributed jitter, RWO performs like a plain rolling average, which is what the
project's High Jitter scenario asks for.

*Simulated comparison, window 8* (20 runs × 400 probes, |offset error| in ms):

| Estimator | High jitter p95 | High jitter worst | Spikes p95 | Spikes worst |
|---|---|---|---|---|
| Newest sample only | 15.36 | 19.87 | 49.97 | 50.05 |
| Plain rolling average | 5.61 | 12.03 | 6.26 | 18.75 |
| Median of window | 6.93 | 13.92 | 0.02 | 0.03 |
| Lowest-RTT sample | 10.71 | 18.65 | 0.03 | 0.05 |
| **RWO (KAIROS/1)** | **5.65** | **12.12** | **0.01** | **0.13** |

*High jitter* = 40 ± 20 ms uniform, independent per direction, as netem `delay 40ms 20ms` on loopback.
*Spikes* = 0.2 ms paths with 5% of probes delayed by 100 ms in one direction.

**Window size.** W = 8 was chosen from the simulated RWO error under high jitter:

| Window | Median (ms) | p95 (ms) | Worst (ms) | Memory at 100 ms interval |
|---|---|---|---|---|
| 4 | 2.82 | 8.34 | 17.56 | 0.4 s |
| 8 | 1.99 | 5.65 | 12.12 | 0.8 s |
| 16 | 1.38 | 3.90 | 6.99 | 1.6 s |
| 32 | 0.87 | 2.63 | 4.60 | 3.2 s |

W = 8 keeps the worst case under half of the 25 ms high-jitter tolerance, and old samples leave the
window within 0.8 s. W = 16 MAY be used when jitter is the only concern (`--window 16`).

### 5.y.5 Readiness and freshness

A client's clock is in one of four states:

| State | Condition |
|---|---|
| `NO_SAMPLES` | no valid sample in this session |
| `WARMING_UP` | fewer valid samples than `min_samples` |
| `READY` | at least `min_samples` valid samples, newest less than 1 s old (`--sync-max-age-ms`) |
| `STALE` | samples exist, but none valid for 1 s |

`min_samples` defaults to the full RWO window (8), so a client is only `READY` once the outlier
test of 5.y.4 has a full window to work with. It can be lowered with `--min-sync-samples`.

The client is ready to take commands when all three hold: it is registered in an epoch, its clock is
`READY`, and it received a valid reply within the sync timeout, max(3 s, 5 × sync interval). If the
timeout passes, the client drops its registration and sends `HELLO` again (Member 1, section 4).

A client MUST NOT schedule a command while it is not ready. The deadline scheduler (5.x.5) checks
readiness when the command arrives and again just before firing, and reports `REJECTED_NOT_READY`
otherwise. While `STALE`, the last estimate is kept but not used. At one probe per 100 ms, a client
normally becomes ready about 0.8 s after registering.

### 5.y.6 Session handling

The session identifier is the epoch the server announces in `WELCOME` (Member 1, section 4).
When a client learns an epoch different from its current one, it MUST discard all samples and
outstanding probes and return to `NO_SAMPLES`. It does the same when it drops its registration after
the sync timeout (5.y.5), even if the server later gives back the same epoch. A late reply that
carries another epoch is dropped as `epoch_mismatch`. A late reply to a probe sent before the reset is
rejected as `unmatched`. Either way it cannot change the new estimate.

### 5.y.7 Timers and thresholds

| Parameter | Value |
|---|---|
| Sync interval | 100 ms (from `WELCOME`) |
| RWO window, outlier threshold, weight floor | 8 samples, 3 × MAD, 50 µs |
| Samples to become `READY` | 8, the full window (`--min-sync-samples`) |
| Age after which the clock is `STALE` | 1 s |
| No valid reply before re-registering | max(3 s, 5 × sync interval) |
| Probe expiry | 2 s |
| Maximum accepted RTT | 2 s |
| Probe table size | 64 |

### 5.y.8 Accuracy limits and measured behaviour

**Path asymmetry.** With forward delay d_f and return delay d_r, the estimate is off by
(d_f − d_r) / 2. This cannot be detected from the four timestamps, so no filter removes it. When all
clients share the same asymmetric path, they are shifted by the same amount. They still execute
together, but early or late against the server clock.

**Clock drift.** Crystal oscillators drift by tens of parts per million, a few microseconds per
100 ms probe interval. This is negligible next to network jitter.

**Ground truth.** On one machine every client shares the real clock, and the test harness injects a
known skew s per client (`--clock-skew-ms`, logged as `sim_skew_us`). So:

* true offset = −s
* offset error = filtered_offset + s
* true execution time = local_exec − s

None of these depend on the client's own estimate.

**Symmetric Delay, netem `delay 50ms` (graded scenario, tolerance ±15 ms).**
Source: `results/member2_20261219-015512/`, run on 2026-12-19 on `main` at commit `bbb2189`. That is
the merged code, with Member 1's wire format, Member 3's scheduler and this section's clock sync.
Setup: 1 server + 4 clients on loopback inside Docker Desktop (WSL2 kernel 6.18.58.1), Python
3.12.16, iproute2 6.15.0, tcpdump 4.99.5. netem applied `tc qdisc replace dev lo root netem delay
50ms`, and ping before the runs showed RTT 100.19 ms. Skews up to ±200 ms, lead 500 ms, window 8,
readiness after 8 samples, probe every 100 ms. Each run is 50 commands to 4 clients, so 200
executions per run and 1000 in total. All values were recomputed from the raw per-client CSVs.

| Run (seed) | Complete cmds | Mean RTT (ms) | Median \|offset error\| (ms) | True divergence max (ms) | Max true \|target error\| (ms) | Sync replies rejected | PCAP |
|---|---|---|---|---|---|---|---|
| 1 (1) | 50 / 50 | 100.72 | 0.043 | 0.447 | 0.326 | 0 | yes |
| 2 (2) | 50 / 50 | 100.61 | 0.026 | 0.724 | 0.722 | 0 | yes |
| 3 (3) | 50 / 50 | 100.68 | 0.027 | 1.123 | 1.184 | 0 | yes |
| 4 (4) | 50 / 50 | 100.64 | 0.022 | 0.402 | 0.407 | 0 | yes |
| 5 (5) | 50 / 50 | 100.69 | 0.027 | 0.636 | 0.663 | 0 | yes |

* **Result: pass, 5/5.** The worst true error of any execution was 1.18 ms, more than 12 times
  inside the ±15 ms tolerance. All 1000 executions had status `EXECUTED`: no late drops, no missing
  outcomes, no rejected sync replies.
* **Across all runs:** median true |target error| 0.039 ms (p95 0.124 ms). Over 10,584 `READY`
  samples, |offset error| had median 0.028 ms, p95 0.096 ms and max 0.272 ms. RTT over 10,724
  samples was 100.67 ms mean, 0.33 ms std, 0.11 ms² variance.
* **The RWO filter at work:** in run 1, one probe of client 3 took 124.6 ms instead of about
  100.6 ms. Its raw offset was 12.19 ms wrong. The outlier test of 5.y.4 left it out, so the
  filtered error at that moment was −0.027 ms.
* **Warm-up:** every client reached `READY` 702–706 ms after its first sample, which is eight probes
  at the 100 ms interval (5.y.5).
* **Why 50 ms disappears:** the four-timestamp formula subtracts the path delay out when both
  directions are equal (5.y.1). So a 100 ms RTT costs nothing in accuracy. What is left is
  scheduling noise.
* **Before the merge:** the same test on the earlier build (`results/member2_20261219-012121/`,
  4-sample readiness, no epoch fields) also passed 5/5. Its offset error was the same (median
  0.030 ms, p95 0.111 ms) and its worst execution was 0.49 ms. In the merged run, the worst
  execution (run 3, 1.18 ms) was just as late against the client's own estimate (1.17 ms). So the
  difference came from when the operating system woke the executor thread, not from the clock
  estimate.

**Trace check (run 3, client 2).** In `capture.pcap`, one `SYNC_REQ` (24 bytes, flags
`SIM_SKEW | SYNC_READY`) and its `SYNC_RESP` (40 bytes) carried the same epoch,
11803368434565262129, and these timestamps:

| Field | Value (µs, client or server clock) |
|---|---|
| T1 (SYNC_REQ header timestamp) | 1797645458965729 |
| T2 (SYNC_RESP body, server receive) | 1797645459120613 |
| T3 (SYNC_RESP header timestamp, server send) | 1797645459120678 |
| T4 (client receive, from `c2_sync.csv`) | 1797645459066127 |

RTT = (T4 − T1) − (T3 − T2) = 100.333 ms. Offset = ((T2 − T1) + (T3 − T4)) / 2 = 104.717 ms. After
the RWO filter it is 104.796 ms. The injected skew was −104.8 ms, so the true offset is 104.800 ms
and the filtered error is 4 µs. The capture timestamps show the request reaching the server
50.049 ms after it was sent, and the reply 50.045 ms after it was sent. The two directions differ by
4 µs, so the asymmetry bias here is about 2 µs.

**Asymmetric check (same script, same laptop).** Two 50-command proxy runs at 80 ms forward /
50 ms back gave median offset error 15.07 and 15.11 ms, and worst target error 15.57 and 15.62 ms.
True divergence between clients stayed at 1.02 and 0.85 ms. This matches the proxy table below:
all clients share the 15 ms bias, so they still act together.

**Proxy measurements** (1 server + 4 clients on one Linux machine, skews up to ±200 ms, 500 ms lead;
each direction impaired separately by `scripts/delay_proxy.py`). Values are for the median run, with
the min–max range in brackets.

| Profile | Runs × commands | Mean RTT (ms) | RTT std / variance | Median \|offset error\| (ms) | Worst \|target error\| (ms) | Criterion | Result |
|---|---|---|---|---|---|---|---|
| Symmetric delay, 50 ms each way | 5 × 50 | 101.9 | 0.47 ms / 0.22 ms² | 0.07 (0.06–0.11) | 0.74 (0.71–1.98) | ±15 ms | Pass, 5/5 |
| High jitter, 40 ± 20 ms each way | 3 × 30 | 82.1 | 16.1 ms / 260 ms² | 1.99 (1.93–2.07) | 7.23 (6.89–7.93) | ±25 ms | Pass, 3/3 |
| Asymmetric delay, 80 ms there, 50 ms back | 2 × 30 | 132.1 | 0.42 ms / 0.18 ms² | 15.03 (15.02–15.04) | 15.22 (15.22–15.23) | ±15 ms | Off by the predicted 15 ms bias |
| Baseline | 1 × 30 | 0.61 | 0.26 ms / 0.07 ms² | 0.06 | 0.97 | 5 ms divergence | Pass |
| Loss, 5% with 10% correlation | 1 × 30 | 0.62 | 0.24 ms / 0.06 ms² | 0.06 | 0.69 | — | Sync unaffected |

* **Jitter.** The measured RTT standard deviation (16.1 ms) matches the theory for two independent
  uniform 20–60 ms delays (16.3 ms). The measured median offset error (1.99 ms) matches the
  simulation (1.99 ms). Member 3's netem High Jitter runs (5.x.8) are consistent with this: median
  true divergence 5.76 ms.
* **Asymmetry.** Clients still agreed with each other within 0.95 ms, because they all share the same
  bias. The error appears only against the server clock.
* **Loss.** No client left `READY`. Lost probes expired as designed (5.y.2).
* **Race fix.** In 20-command baseline runs, the Phase 1 client discarded 4–5 valid replies per run as
  `unmatched` (5.y.2). The current client discarded none.
