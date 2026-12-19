## Symmetric delay (delay 50ms) (tolerance ±15 ms)

| Run | Seed | Cmds | Complete | Late drops | Missing | Divergence (confirm) min/med/max (ms) | True divergence min/med/max (ms) | \|Error vs confirm\| min/med/max (ms) | \|True error\| min/med/max (ms) | PCAP | Within tol. |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 1 | 5 | 5 | 0 | 0 | 0.0 / 0.001 / 0.003 | 0.029 / 0.041 / 0.075 | 0.005 / 0.006 / 0.009 | 0.0 / 0.018 / 0.066 | yes | yes |

*Error vs confirm* = |corrected_exec - deadline| using each client's own offset estimate (shows scheduling precision). *True error* = |local_exec - injected skew - deadline| (independent ground truth; skew logged to 0.1 ms).

Across 1 runs (5 commands): worst divergence per run min/median/max = 0.003 / 0.003 / 0.003 ms (confirm), 0.075 / 0.075 / 0.075 ms (true); worst |target error| per run = 0.009 / 0.009 / 0.009 ms (from confirmations), 0.066 / 0.066 / 0.066 ms (true, from injected skew); late drops 0; missing outcomes 0; PCAPs 1; runs within tolerance 1/1.

