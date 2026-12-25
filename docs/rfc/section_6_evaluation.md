# KAIROS/1 Mini-RFC: section 6

## 6. Experimental evaluation

### 6.1 Method

Each run starts one server and four clients, sends 50 commands with a 500 ms lead, and captures every packet with tcpdump. The network conditions come from Linux netem on the loopback interface of a Docker container (kernel 7.0.14, Python 3.12.16). Netem acts on each packet, so both directions are affected.

| Scenario | netem setting | Limit |
|---|---|---|
| Baseline | none | Divergence ≤ 5 ms |
| Symmetric delay | `delay 50ms` | Target error ≤ 15 ms |
| High jitter | `delay 40ms 20ms` | Target error ≤ 25 ms |
| Bursty loss | `loss 5% 10%` | Target error ≤ 15 ms |
| Late arrivals and loss (extra) | `delay 200ms 150ms loss 5% 10%`, 300 ms lead | No late execution |

We had no separate limit for bursty loss, so we used the project's general 15 ms target.

**True time.** All processes share one computer, and each client gets a known artificial skew (0, −146.3, +139.0 and +105.5 ms). Subtracting that skew from the client's clock gives the true execution time. The results below use this true time, not the client's own corrected time, which would hide any offset error.

### 6.2 Results

Each graded scenario has 250 commands, which is 1000 client executions. Divergence and target error are shown as median / worst, in ms. Target error is the absolute value.

| Scenario | Divergence | Target error | Mean RTT | Runs passed |
|---|---|---|---|---|
| Baseline | 0.10 / 0.41 | 0.11 / 13.07 | 0.74 | 5 of 5 |
| Symmetric delay | 0.14 / 1.14 | 0.07 / 1.07 | 101.27 | 5 of 5 |
| High jitter | 5.79 / 14.42 | 1.88 / 8.74 | 80.64 | 5 of 5 |
| Bursty loss | 0.10 / 0.30 | 0.11 / 0.32 | 0.73 | 5 of 5 |

![Dot plot of target error for the four scenarios, all below their limits](../../results/matrix_20261225-182303/plots/target_error.png)

*Figure 1. Target error of every execution. Each dot is one client executing one command.*

![Dot plot of divergence for the four scenarios; baseline is far below its 5 ms limit](../../results/matrix_20261225-182303/plots/divergence.png)

*Figure 2. Divergence of every command.*

- **A constant delay does not matter.** With 50 ms added each way, the error stayed as small as in the baseline, because the offset formula cancels equal delays.
- **Jitter is the hardest graded case.** Each packet is delayed by a different amount, so single offset samples are wrong by several milliseconds. The filter reduces this, but the clients still disagree by 5.79 ms in the median.
- **The baseline outlier was a pause, not a clock error.** In run 4, all four clients executed command 4 about 13.1 ms late, although their offsets were correct to 0.04 ms and the command had arrived 499 ms early. We think the virtual machine paused at that moment. Divergence stayed small because all clients were late together.

![Line charts of offset error over ten seconds; within 0.5 ms except under high jitter, where it swings by up to about 8 ms](../../results/matrix_20261225-182303/plots/offset_convergence.png)

*Figure 3. Error of each client's filtered offset during the first run of each scenario. The high jitter panel uses a larger scale.*

![Histograms of round-trip time for the four scenarios](../../results/matrix_20261225-182303/plots/rtt.png)

*Figure 4. Round-trip times measured by the clients, all five runs together.*

### 6.3 Packet loss

Loss did not affect timing. A lost sync message is replaced 100 ms later, and the filter keeps working with the samples it has. Loss did affect delivery:

| Outcome | Bursty loss | Late arrivals and loss |
|---|---|---|
| Executed and confirmed | 974 | 330 |
| Executed, confirmation lost | 18 | 3 |
| Command lost | 8 | 10 |
| Arrived late and dropped | 0 | 57 |
| **Total** | **1000** | **400** |

![Stacked bars of command outcomes; 97.4% executed and confirmed under bursty loss, 82.5% in the late arrival test](../../results/matrix_20261225-182303/plots/outcomes.png)

*Figure 5. What happened to each command sent to a client.*

- **The real loss rate was lower than 5%.** We measured 1.24%. In netem, the second number is a correlation: each random value is mixed with the previous one, which makes very low values rarer. We simulated the kernel's formula with these settings and got 1.25%.
- **The server's own log says FAIL for these runs.** Its check requires every confirmation to arrive, which cannot happen under loss without retransmission. Our result table judges timing and counts losses separately.

### 6.4 Late commands

Loss alone made no command late, so we added two tests:

- **Extra scenario, two runs.** With 200 ± 150 ms delay and a 300 ms lead, 57 of 400 commands arrived late, by 1.1 to 76.9 ms. All 57 were dropped and reported. Executed commands had a median target error of 16.03 ms and a worst of 80.14 ms, so timing is poor when jitter is this large.
- **Controlled test.** We sent 10 commands on time, 10 that were 20 ms late, 5 duplicates and 3 from an old session. Only the 10 on-time commands were executed. The test passed on a clean network and under high jitter.

### 6.5 Limit: unequal delay

No four-timestamp method can see a path that is slower in one direction. The offset is then wrong by half the difference. We tested 80 ms one way and 50 ms the other in two runs with a delay proxy, because netem on loopback treats both directions the same.

| Quantity | Expected | Run 1 | Run 2 |
|---|---|---|---|
| Median offset error (ms) | 15.00 | 15.07 | 15.11 |
| Worst target error (ms) | about 15 | 15.57 | 15.62 |
| Worst divergence (ms) | small | 1.02 | 0.85 |

The target error goes just over 15 ms, but the clients still act together, because all of them are wrong by the same amount.

### 6.6 A failed run

Before the full test we ran a quick check with five commands per scenario. Its symmetric delay run failed, with a worst target error of 23.65 ms. All four clients were late together, on two of the five commands, while their offsets were correct to within 2 ms. The computer was busy at the time, so we think the cause was the same kind of pause as in the baseline outlier. We kept this run in the repository.
