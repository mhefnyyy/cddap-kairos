## Symmetric delay (delay 50ms) (tolerance ±15 ms)

| Run | Seed | Cmds | Complete | Late drops | Missing | Divergence (confirm) min/med/max (ms) | True divergence min/med/max (ms) | \|Error vs confirm\| min/med/max (ms) | \|True error\| min/med/max (ms) | PCAP | Within tol. |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 1 | 50 | 50 | 0 | 0 | 0.0 / 0.001 / 0.199 | 0.006 / 0.063 / 0.262 | 0.002 / 0.004 / 0.201 | 0.0 / 0.037 / 0.221 | yes | yes |
| 2 | 2 | 50 | 50 | 0 | 0 | 0.0 / 0.002 / 0.256 | 0.011 / 0.056 / 0.261 | 0.002 / 0.005 / 0.257 | 0.0 / 0.024 / 0.261 | yes | yes |
| 3 | 3 | 50 | 50 | 0 | 0 | 0.0 / 0.001 / 0.069 | 0.019 / 0.065 / 0.154 | 0.002 / 0.004 / 0.074 | 0.0 / 0.026 / 0.153 | yes | yes |
| 4 | 4 | 50 | 50 | 0 | 0 | 0.0 / 0.001 / 0.525 | 0.02 / 0.064 / 0.545 | 0.003 / 0.005 / 0.529 | 0.0 / 0.025 / 0.492 | yes | yes |
| 5 | 5 | 50 | 50 | 0 | 0 | 0.0 / 0.001 / 0.337 | 0.021 / 0.074 / 0.329 | 0.003 / 0.006 / 0.341 | 0.0 / 0.041 / 0.322 | yes | yes |

*Error vs confirm* = |corrected_exec - deadline| using each client's own offset estimate (shows scheduling precision). *True error* = |local_exec - injected skew - deadline| (independent ground truth; skew logged to 0.1 ms).

Across 5 runs (250 commands): worst divergence per run min/median/max = 0.069 / 0.256 / 0.525 ms (confirm), 0.154 / 0.262 / 0.545 ms (true); worst |target error| per run = 0.074 / 0.257 / 0.529 ms (from confirmations), 0.153 / 0.261 / 0.492 ms (true, from injected skew); late drops 0; missing outcomes 0; PCAPs 5; runs within tolerance 5/5.

