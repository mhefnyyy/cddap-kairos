# Member 2 run log (Symmetric Delay, netem `delay 50ms`)

All four runs were made on 19 Dec 2026 with `scripts/run_member2_in_docker.ps1` on Windows. That
script uses Docker Desktop with WSL2 kernel 6.18.58.1, Python 3.12.16 and real netem on `lo`.
Failed runs are kept as evidence, as the team workflow asks.

| Folder | What it was | Result |
|---|---|---|
| `member2_20261219-005947/` | Quick check, 1 run × 5 commands | **Failed.** It found two client bugs, described below |
| `member2_20261219-011404/` | Quick check after the fixes, 1 run × 5 commands | Pass. RTT 100.69 ms (std 0.20), true divergence 0.075 ms |
| `member2_20261219-012121/` | Graded setup (5 runs × 50 commands, a PCAP per run) on the build before Member 1's PR #8 | Pass 5/5. Worst true error 0.49 ms against ±15 ms |
| `member2_20261219-015512/` | **Graded run on the merged code** (`main` at `bbb2189`), 5 runs × 50 commands, a PCAP per run | **Pass 5/5.** Worst true error 1.18 ms against ±15 ms. This is the run in the table in `docs/rfc/section_5_clock_sync.md` (5.y.8) |

**Why `005947` failed:**

1. **Crash.** The executor thread stopped with `struct.error: 'H' format requires 0 <= number <= 65535`.
   The RTT jitter had gone above the 16-bit `rtt_jitter_us` field of `ACTION_CONFIRM`, so 5
   outcomes were never confirmed. The fix: the client now saturates RTT and jitter to their field
   sizes, and catches encode errors.
2. **RTT spikes.** The client took T4 only after decoding the reply and writing logs to the
   Windows bind mount, which was slow. So the measured RTT was 133.8 ms with a std of 54.8 ms,
   while ping showed 100.3 ms. The fix: T4 is now taken right after `recvfrom()` returns, and the
   script runs on the container's own disk, copying results back at the end.

Each folder's `SUMMARY.md` and `symmetric_delay_sync_truth.csv` hold the per-run numbers.

The first three runs used the client from before Member 1's wire-format amendment (PR #8). The
fourth, `015512`, used the merged code and is the final evidence. Its environment line still says
"min samples 4". That was a stale label in the script, fixed since: the client really waited for
8 samples, as its sync CSVs show (`READY` at `window_n` 8, about 0.7 s after the first sample).
