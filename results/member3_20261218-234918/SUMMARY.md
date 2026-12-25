## High jitter (delay 40ms 20ms) (tolerance ±25 ms)

| Run | Seed | Cmds | Complete | Late drops | Missing | Divergence min/med/max (ms) | \|Target error\| min/med/max (ms) | PCAP | Within tol. |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 1 | 5 | 5 | 0 | 0 | 0.001 / 0.002 / 0.017 | 0.004 / 0.005 / 0.022 | yes | yes |

Across 1 runs (5 commands): worst divergence per run min/median/max = 0.017 / 0.017 / 0.017 ms; worst |target error| per run = 0.022 / 0.022 / 0.022 ms; late drops 0; missing outcomes 0; PCAPs 1; runs within tolerance 1/1.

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
  "sync_samples_answered": 65,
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
    "max": 1.71,
    "median": 0.004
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
  "sync_samples_answered": 63,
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
    "max": 0.901,
    "median": 0.004
  },
  "failures": [],
  "pass": true
}```
