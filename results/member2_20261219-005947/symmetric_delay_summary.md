## Symmetric delay (delay 50ms) (tolerance ±15 ms)

| Run | Seed | Cmds | Complete | Late drops | Missing | Divergence (confirm) min/med/max (ms) | True divergence min/med/max (ms) | \|Error vs confirm\| min/med/max (ms) | \|True error\| min/med/max (ms) | PCAP | Within tol. |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 1 | 5 | 3 | 0 | 5 | 0.001 / 0.002 / 0.021 | 0.679 / 1.372 / 4.339 | 0.004 / 0.005 / 0.026 | 0.036 / 0.755 / 3.042 | yes | NO |

*Error vs confirm* = |corrected_exec - deadline| using each client's own offset estimate (shows scheduling precision). *True error* = |local_exec - injected skew - deadline| (independent ground truth; skew logged to 0.1 ms).

Across 1 runs (5 commands): worst divergence per run min/median/max = 0.021 / 0.021 / 0.021 ms (confirm), 4.339 / 4.339 / 4.339 ms (true); worst |target error| per run = 0.026 / 0.026 / 0.026 ms (from confirmations), 3.042 / 3.042 / 3.042 ms (true, from injected skew); late drops 0; missing outcomes 5; PCAPs 1; runs within tolerance 0/1.

