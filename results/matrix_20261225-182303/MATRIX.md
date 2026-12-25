# KAIROS/1 test matrix

Times are ground truth (injected skew removed), in ms. "min / median / max" is over all commands or executions of all runs; failed runs are included.

## Scenarios

| Scenario | netem | Runs passed | Limit | Divergence min / median / max | \|Target error\| min / median / max | RTT mean | RTT variance (ms²) | PCAPs |
|---|---|---|---|---|---|---|---|---|
| Baseline | `none` | 5 / 5 | divergence ≤ 5 ms | 0.00 / 0.10 / 0.41 | 0.00 / 0.11 / 13.07 | 0.74 | 0.28 | 5 |
| Symmetric delay | `delay 50ms` | 5 / 5 | target error ≤ 15 ms | 0.01 / 0.14 / 1.14 | 0.00 / 0.07 / 1.07 | 101.27 | 0.51 | 5 |
| High jitter | `delay 40ms 20ms` | 5 / 5 | target error ≤ 25 ms | 1.05 / 5.79 / 14.42 | 0.00 / 1.88 / 8.74 | 80.64 | 270.01 | 5 |
| Bursty loss | `loss 5% 10%` | 5 / 5 | target error ≤ 15 ms | 0.01 / 0.10 / 0.30 | 0.00 / 0.11 / 0.32 | 0.73 | 0.06 | 5 |
| Late arrivals + loss | `delay 200ms 150ms loss 5% 10%` | 2 / 2 | late = dropped | 3.42 / 40.97 / 106.27 | 0.07 / 16.03 / 80.14 | 397.18 | 14910.35 | 2 |

## What happened to every command

One row per scenario; each command counts once per client.

| Scenario | Sent to clients | Executed and confirmed | Executed, confirmation lost | Late, dropped | Command lost in network | Rejected by client | Unexplained | Datagrams lost |
|---|---|---|---|---|---|---|---|---|
| Baseline | 1000 | 1000 | 0 | 0 | 0 | 0 | 0 | 0.00% |
| Symmetric delay | 1000 | 1000 | 0 | 0 | 0 | 0 | 0 | 0.00% |
| High jitter | 1000 | 1000 | 0 | 0 | 0 | 0 | 0 | 0.00% |
| Bursty loss | 1000 | 974 | 18 | 0 | 8 | 0 | 0 | 1.24% |
| Late arrivals + loss | 400 | 330 | 3 | 57 | 10 | 0 | 0 | 1.35% |

## Every run

| Scenario | Seed | Complete cmds | Worst divergence | Worst \|target error\| | Median offset error | Late drops | Commands lost | Confirmations lost | Result |
|---|---|---|---|---|---|---|---|---|---|
| Baseline | 1 | 50 / 50 | 0.37 | 1.52 | 0.173 | 0 | 0 | 0 | pass |
| Baseline | 2 | 50 / 50 | 0.25 | 0.26 | 0.152 | 0 | 0 | 0 | pass |
| Baseline | 3 | 50 / 50 | 0.35 | 0.44 | 0.145 | 0 | 0 | 0 | pass |
| Baseline | 4 | 50 / 50 | 0.41 | 13.07 | 0.125 | 0 | 0 | 0 | pass |
| Baseline | 5 | 50 / 50 | 0.34 | 2.08 | 0.166 | 0 | 0 | 0 | pass |
| Symmetric delay | 1 | 50 / 50 | 0.83 | 0.69 | 0.091 | 0 | 0 | 0 | pass |
| Symmetric delay | 2 | 50 / 50 | 0.53 | 0.56 | 0.103 | 0 | 0 | 0 | pass |
| Symmetric delay | 3 | 50 / 50 | 0.52 | 0.46 | 0.167 | 0 | 0 | 0 | pass |
| Symmetric delay | 4 | 50 / 50 | 1.14 | 1.07 | 0.047 | 0 | 0 | 0 | pass |
| Symmetric delay | 5 | 50 / 50 | 0.29 | 0.37 | 0.113 | 0 | 0 | 0 | pass |
| High jitter | 1 | 50 / 50 | 12.05 | 8.40 | 1.882 | 0 | 0 | 0 | pass |
| High jitter | 2 | 50 / 50 | 12.28 | 8.74 | 2.032 | 0 | 0 | 0 | pass |
| High jitter | 3 | 50 / 50 | 14.42 | 8.30 | 1.869 | 0 | 0 | 0 | pass |
| High jitter | 4 | 50 / 50 | 10.70 | 7.84 | 1.914 | 0 | 0 | 0 | pass |
| High jitter | 5 | 50 / 50 | 14.21 | 8.13 | 2.016 | 0 | 0 | 0 | pass |
| Bursty loss | 1 | 48 / 50 | 0.28 | 0.32 | 0.159 | 0 | 2 | 5 | pass |
| Bursty loss | 2 | 49 / 50 | 0.20 | 0.25 | 0.160 | 0 | 1 | 1 | pass |
| Bursty loss | 3 | 48 / 50 | 0.29 | 0.31 | 0.162 | 0 | 2 | 8 | pass |
| Bursty loss | 4 | 48 / 50 | 0.30 | 0.32 | 0.165 | 0 | 2 | 2 | pass |
| Bursty loss | 5 | 49 / 50 | 0.28 | 0.20 | 0.114 | 0 | 1 | 2 | pass |
| Late arrivals + loss | 1 | 20 / 50 | 95.29 | 62.04 | 14.365 | 32 | 3 | 2 | pass |
| Late arrivals + loss | 2 | 26 / 50 | 106.27 | 80.14 | 14.430 | 25 | 7 | 1 | pass |
