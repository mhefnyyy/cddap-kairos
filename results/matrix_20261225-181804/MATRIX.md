# KAIROS/1 test matrix

Times are ground truth (injected skew removed), in ms. "min / median / max" is over all commands or executions of all runs; failed runs are included.

## Scenarios

| Scenario | netem | Runs passed | Limit | Divergence min / median / max | \|Target error\| min / median / max | RTT mean | RTT variance (ms²) | PCAPs |
|---|---|---|---|---|---|---|---|---|
| Baseline | `none` | 1 / 1 | divergence ≤ 5 ms | 0.18 / 0.36 / 3.29 | 0.01 / 0.21 / 61.78 | 5.55 | 90.82 | 1 |
| Symmetric delay | `delay 50ms` | 0 / 1 | target error ≤ 15 ms | 0.35 / 1.28 / 3.20 | 0.11 / 1.61 / 23.65 | 112.15 | 339.90 | 1 |
| High jitter | `delay 40ms 20ms` | 1 / 1 | target error ≤ 25 ms | 4.25 / 6.21 / 11.48 | 0.36 / 1.67 / 6.52 | 85.02 | 301.59 | 1 |
| Bursty loss | `loss 5% 10%` | 1 / 1 | target error ≤ 15 ms | 0.05 / 0.13 / 0.14 | 0.01 / 0.10 / 0.18 | 0.67 | 0.06 | 1 |
| Late arrivals + loss | `delay 200ms 150ms loss 5% 10%` | 1 / 1 | late = dropped | 12.29 / 23.28 / 83.77 | 0.87 / 13.07 / 59.21 | 390.64 | 14951.11 | 1 |

## What happened to every command

One row per scenario; each command counts once per client.

| Scenario | Sent to clients | Executed and confirmed | Executed, confirmation lost | Late, dropped | Command lost in network | Rejected by client | Unexplained | Datagrams lost |
|---|---|---|---|---|---|---|---|---|
| Baseline | 20 | 20 | 0 | 0 | 0 | 0 | 0 | 0.00% |
| Symmetric delay | 20 | 20 | 0 | 0 | 0 | 0 | 0 | 0.00% |
| High jitter | 20 | 20 | 0 | 0 | 0 | 0 | 0 | 0.00% |
| Bursty loss | 20 | 20 | 0 | 0 | 0 | 0 | 0 | 1.09% |
| Late arrivals + loss | 20 | 19 | 0 | 1 | 0 | 0 | 0 | 0.48% |

## Every run

| Scenario | Seed | Complete cmds | Worst divergence | Worst \|target error\| | Median offset error | Late drops | Commands lost | Confirmations lost | Result |
|---|---|---|---|---|---|---|---|---|---|
| Baseline | 1 | 5 / 5 | 3.29 | 61.78 | 0.204 | 0 | 0 | 0 | pass |
| Symmetric delay | 1 | 5 / 5 | 3.20 | 23.65 | 0.474 | 0 | 0 | 0 | FAIL: worst target error 23.65 ms is over the 15 ms limit |
| High jitter | 1 | 5 / 5 | 11.48 | 6.52 | 1.756 | 0 | 0 | 0 | pass |
| Bursty loss | 1 | 5 / 5 | 0.14 | 0.18 | 0.146 | 0 | 0 | 0 | pass |
| Late arrivals + loss | 1 | 4 / 5 | 83.77 | 59.21 | 11.736 | 1 | 0 | 0 | pass |
