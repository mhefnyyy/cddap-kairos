## Symmetric delay (delay 50ms) (tolerance ±15 ms)

| Run | Seed | Cmds | Complete | Late drops | Missing | Divergence (confirm) min/med/max (ms) | True divergence min/med/max (ms) | \|Error vs confirm\| min/med/max (ms) | \|True error\| min/med/max (ms) | PCAP | Within tol. |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 1 | 50 | 50 | 0 | 0 | 0.0 / 0.003 / 0.345 | 0.016 / 0.072 / 0.447 | 0.011 / 0.025 / 0.367 | 0.0 / 0.04 / 0.326 | yes | yes |
| 2 | 2 | 50 | 50 | 0 | 0 | 0.001 / 0.005 / 0.671 | 0.017 / 0.07 / 0.724 | 0.019 / 0.029 / 0.699 | 0.0 / 0.038 / 0.722 | yes | yes |
| 3 | 3 | 50 | 50 | 0 | 0 | 0.001 / 0.013 / 1.132 | 0.018 / 0.089 / 1.123 | 0.017 / 0.038 / 1.169 | 0.001 / 0.045 / 1.184 | yes | yes |
| 4 | 4 | 50 | 50 | 0 | 0 | 0.001 / 0.004 / 0.357 | 0.024 / 0.07 / 0.402 | 0.018 / 0.031 / 0.395 | 0.001 / 0.032 / 0.407 | yes | yes |
| 5 | 5 | 50 | 50 | 0 | 0 | 0.0 / 0.01 / 0.608 | 0.016 / 0.081 / 0.636 | 0.018 / 0.038 / 0.638 | 0.0 / 0.038 / 0.663 | yes | yes |

*Error vs confirm* = |corrected_exec - deadline| using each client's own offset estimate (shows scheduling precision). *True error* = |local_exec - injected skew - deadline| (independent ground truth; skew logged to 0.1 ms).

Across 5 runs (250 commands): worst divergence per run min/median/max = 0.345 / 0.608 / 1.132 ms (confirm), 0.402 / 0.636 / 1.123 ms (true); worst |target error| per run = 0.367 / 0.638 / 1.169 ms (from confirmations), 0.326 / 0.663 / 1.184 ms (true, from injected skew); late drops 0; missing outcomes 0; PCAPs 5; runs within tolerance 5/5.

