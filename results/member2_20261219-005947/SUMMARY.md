# Member 2 experiments, 20261219-005947

## Environment
```
date: 2026-12-19T00:59:47+0000
uname: Linux 2b21aa0b8f83 6.18.58.1-microsoft-standard-WSL2 #1 SMP PREEMPT_DYNAMIC Tue Oct 27 00:24:11 UTC 2026 x86_64 GNU/Linux
python: Python 3.12.16
git:  0 dirty files
tc: tc utility, iproute2-6.15.0, libbpf 1.5.0
tcpdump: tcpdump version 4.99.5
iface: lo  runs: 1  commands: 5  seed: 1  asym_runs: 1  no_netem: 0
sync: window 8, min samples 4, stale after 1000 ms, sync interval 100 ms (client defaults)
netem randomness: kernel PRNG (not seeded by --seed; the seed controls skews and leads)
```

## Symmetric delay (netem delay 50ms, tolerance 15 ms)
## Symmetric delay (delay 50ms) (tolerance ±15 ms)

| Run | Seed | Cmds | Complete | Late drops | Missing | Divergence (confirm) min/med/max (ms) | True divergence min/med/max (ms) | \|Error vs confirm\| min/med/max (ms) | \|True error\| min/med/max (ms) | PCAP | Within tol. |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 1 | 5 | 3 | 0 | 5 | 0.001 / 0.002 / 0.021 | 0.679 / 1.372 / 4.339 | 0.004 / 0.005 / 0.026 | 0.036 / 0.755 / 3.042 | yes | NO |

*Error vs confirm* = |corrected_exec - deadline| using each client's own offset estimate (shows scheduling precision). *True error* = |local_exec - injected skew - deadline| (independent ground truth; skew logged to 0.1 ms).

Across 1 runs (5 commands): worst divergence per run min/median/max = 0.021 / 0.021 / 0.021 ms (confirm), 4.339 / 4.339 / 4.339 ms (true); worst |target error| per run = 0.026 / 0.026 / 0.026 ms (from confirmations), 3.042 / 3.042 / 3.042 ms (true, from injected skew); late drops 0; missing outcomes 5; PCAPs 1; runs within tolerance 0/1.


### Sync accuracy against ground truth (ms)
```
run,commands,incomplete,late_dropped,true_div_max,true_div_med,reported_div_max,abs_target_err_max,offset_err_med_abs,offset_err_p95_abs,rtt_mean,rtt_var_ms2,rtt_std_ms
baseline_20261219-005950_seed1,4,1,0,4.339,1.718,0.021,3.042,1.025,26.107,133.757,3006.461,54.831
baseline_20261219-005950_seed1: sync replies rejected = 0
```

## Supplementary: asymmetric delay through the proxy (80 / 50 ms)
```
asymmetric_delay,20261219-010005_seed1,1,1,3.635,17.063,15.027,33.155,162.269,46.015,False
summary appended to /work/results/member2_20261219-005947/asymmetric_delay_proxy/summary.csv
```

## Offline filter and window comparison
```

== baseline: |offset error| in ms  (median / p95 / max) ==
window                  last                  mean                median                minrtt                   rwo
     4    0.01/  0.04/  0.05    0.01/  0.02/  0.04    0.01/  0.02/  0.04    0.01/  0.04/  0.05    0.01/  0.02/  0.04
     8    0.01/  0.04/  0.05    0.01/  0.01/  0.03    0.01/  0.02/  0.03    0.01/  0.03/  0.05    0.01/  0.01/  0.03
    16    0.01/  0.04/  0.05    0.00/  0.01/  0.02    0.00/  0.01/  0.02    0.01/  0.02/  0.04    0.00/  0.01/  0.02
    32    0.01/  0.04/  0.05    0.00/  0.01/  0.01    0.00/  0.01/  0.02    0.00/  0.01/  0.03    0.00/  0.01/  0.01

== symmetric: |offset error| in ms  (median / p95 / max) ==
window                  last                  mean                median                minrtt                   rwo
     4    0.01/  0.04/  0.05    0.01/  0.02/  0.04    0.01/  0.02/  0.04    0.01/  0.04/  0.05    0.01/  0.02/  0.04
     8    0.01/  0.04/  0.05    0.01/  0.01/  0.03    0.01/  0.02/  0.03    0.01/  0.03/  0.05    0.01/  0.01/  0.03
    16    0.01/  0.04/  0.05    0.00/  0.01/  0.02    0.00/  0.01/  0.02    0.01/  0.02/  0.04    0.00/  0.01/  0.02
    32    0.01/  0.04/  0.05    0.00/  0.01/  0.01    0.00/  0.01/  0.02    0.00/  0.01/  0.03    0.00/  0.01/  0.01

== jitter: |offset error| in ms  (median / p95 / max) ==
window                  last                  mean                median                minrtt                   rwo
     4    5.85/ 15.51/ 19.76    2.75/  7.93/ 15.65    3.19/  9.22/ 17.64    4.82/ 14.47/ 19.76    2.82/  8.34/ 17.56
     8    5.80/ 15.36/ 19.87    1.96/  5.61/ 12.03    2.36/  6.93/ 13.92    3.42/ 10.71/ 18.65    1.99/  5.65/ 12.12
    16    5.96/ 15.67/ 19.67    1.38/  3.87/  6.83    1.72/  5.16/  9.58    2.38/  7.78/ 13.73    1.38/  3.90/  6.99
    32    5.74/ 15.58/ 19.41    0.88/  2.59/  4.58    1.13/  3.52/  6.81    1.54/  5.47/ 11.95    0.87/  2.63/  4.60

== asymmetric: |offset error| in ms  (median / p95 / max) ==
window                  last                  mean                median                minrtt                   rwo
     4   15.00/ 15.03/ 15.05   15.00/ 15.02/ 15.04   15.00/ 15.02/ 15.04   15.00/ 15.03/ 15.05   15.00/ 15.02/ 15.04
     8   15.00/ 15.03/ 15.05   15.00/ 15.01/ 15.02   15.00/ 15.01/ 15.03   15.00/ 15.02/ 15.04   15.00/ 15.01/ 15.03
    16   15.00/ 15.03/ 15.05   15.00/ 15.01/ 15.02   15.00/ 15.01/ 15.02   15.00/ 15.02/ 15.03   15.00/ 15.01/ 15.02
    32   15.00/ 15.03/ 15.05   15.00/ 15.00/ 15.01   15.00/ 15.01/ 15.01   15.00/ 15.01/ 15.03   15.00/ 15.01/ 15.01

== spikes: |offset error| in ms  (median / p95 / max) ==
window                  last                  mean                median                minrtt                   rwo
     4    0.01/  0.05/ 50.05    0.01/ 12.51/ 25.02    0.01/  0.03/ 25.02    0.01/  0.04/  0.05    0.01/  0.02/  0.29
     8    0.02/ 49.97/ 50.05    0.01/  6.26/ 18.75    0.01/  0.02/  0.03    0.01/  0.03/  0.05    0.01/  0.01/  0.13
    16    0.02/ 49.96/ 50.05    0.01/  6.25/  9.38    0.00/  0.01/  0.02    0.01/  0.02/  0.04    0.00/  0.01/  0.02
    32    0.01/  0.05/ 50.04    1.56/  4.68/  7.81    0.00/  0.01/  0.02    0.00/  0.01/  0.03    0.00/  0.01/  0.01

written /work/results/sync_eval.csv
```
