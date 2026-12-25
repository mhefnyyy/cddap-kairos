## High jitter (delay 40ms 20ms) (tolerance ±25 ms)

| Run | Seed | Cmds | Complete | Late drops | Missing | Divergence min/med/max (ms) | \|Target error\| min/med/max (ms) | PCAP | Within tol. |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 1 | 50 | 50 | 0 | 0 | 0.0 / 0.002 / 0.156 | 0.003 / 0.005 / 0.16 | yes | yes |
| 2 | 2 | 50 | 50 | 0 | 0 | 0.0 / 0.003 / 0.144 | 0.003 / 0.005 / 0.148 | yes | yes |
| 3 | 3 | 50 | 50 | 0 | 0 | 0.0 / 0.014 / 16.917 | 0.003 / 0.018 / 16.982 | yes | yes |
| 4 | 4 | 50 | 50 | 0 | 0 | 0.0 / 0.002 / 0.171 | 0.004 / 0.005 / 0.175 | yes | yes |
| 5 | 5 | 50 | 50 | 0 | 0 | 0.0 / 0.002 / 0.572 | 0.003 / 0.005 / 0.575 | yes | yes |

Across 5 runs (250 commands): worst divergence per run min/median/max = 0.144 / 0.171 / 16.917 ms; worst |target error| per run = 0.148 / 0.175 / 16.982 ms; late drops 0; missing outcomes 0; PCAPs 5; runs within tolerance 5/5.

### late_arrival
```json
{
  "on_time": 10,
  "late": 10,
  "dup": 5,
  "stale": 3,
  "late_by_ms": 20.0,
  "lead_ms": 300,
  "clock_skew_ms": 75.0,
  "sync_samples_answered": 64,
  "exec_csv_status_counts": {
    "DUPLICATE": 5,
    "EXECUTED": 13,
    "LATE_DROPPED": 10
  },
  "server_confirm_counts": {
    "DUPLICATE": 5,
    "LATE_DROPPED": 10,
    "EXECUTED": 13
  },
  "stale_session_executed": 3,
  "abs_target_error_ms": {
    "max": 1.513,
    "median": 0.005
  },
  "failures": [],
  "pass": true
}```
### late_arrival_high_jitter
```json
{
  "on_time": 10,
  "late": 10,
  "dup": 5,
  "stale": 3,
  "late_by_ms": 20.0,
  "lead_ms": 300,
  "clock_skew_ms": 75.0,
  "sync_samples_answered": 62,
  "exec_csv_status_counts": {
    "DUPLICATE": 5,
    "EXECUTED": 13,
    "LATE_DROPPED": 10
  },
  "server_confirm_counts": {
    "LATE_DROPPED": 10,
    "DUPLICATE": 5,
    "EXECUTED": 13
  },
  "stale_session_executed": 3,
  "abs_target_error_ms": {
    "max": 0.979,
    "median": 0.005
  },
  "failures": [],
  "pass": true
}```
