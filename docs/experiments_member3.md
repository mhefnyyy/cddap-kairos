# Running the Member 3 experiments (high jitter + late arrival)

A single script runs everything and packs the results into one `.tar.gz`. It needs **Linux with sudo**, because netem is a Linux kernel feature. On a Mac, use a CentOS Stream VM in VMware Fusion.

Total time is about 15 minutes for VM setup plus about 6 minutes for the experiments.

## Fallback: run directly on a Mac (no VM, no netem)

Use this if a VM is not an option. Because the Mac has no netem, the script switches automatically to `MODE=proxy`. In that mode, `scripts/jitter_proxy.py` sits between the clients and the server and holds every packet for a random 20–60 ms in both directions, which is the same as `netem delay 40ms 20ms`. The results are labelled `mode=proxy`; report them as *application-level jitter emulation*, not netem.

1. Quit VMware Fusion. Open **Terminal**. If macOS asks to install the command line developer tools, click Install. That provides `git` and `python3`.
2. Run:
   ```bash
   git clone https://github.com/mhefnyyy/cddap-kairos.git
   cd cddap-kairos
   bash scripts/run_member3_experiments.sh
   ```
   It asks for your Mac password once, because `tcpdump` needs it to capture the PCAPs on `lo0`. If you don't want to give it, add `PCAP=0 ` in front of the command and the run will produce no PCAPs.
3. After about 6 minutes, the last line names `results/member3_….tar.gz`. Send that file back. In Finder, press ⌘⇧G and paste the folder path.

## A. Create the VM (VMware Fusion + CentOS Stream ISO)

1. In VMware Fusion, choose **File → New** and drag in the CentOS Stream ISO. On an Apple-silicon Mac the ISO must be the **aarch64** build; on an Intel Mac use **x86_64**.
2. Give the VM **2 CPUs, 4 GB RAM and a 20 GB disk**, then click Finish and start it.
3. In the installer:
   - **Software Selection**: choose *Server* (or *Minimal Install*).
   - **User Creation**: create a user and tick *Make this user administrator*.
   - **Network & Host Name**: switch the network **ON**.
   - Click **Begin Installation**. When it finishes, click **Reboot**, then log in as your user.

## B. Install what the experiments need (inside the VM)

```bash
sudo dnf update -y
sudo dnf install -y git python3 iproute-tc tcpdump kernel-modules-extra
sudo reboot
```

After the reboot, log in again and check that netem loads:

```bash
sudo modprobe sch_netem && echo netem OK
```

## C. Get the code and run

```bash
git clone https://github.com/mhefnyyy/cddap-kairos.git
cd cddap-kairos
bash scripts/run_member3_experiments.sh
```

The script asks for your sudo password once. It then runs these steps:

| Step | What | Output folder |
|---|---|---|
| 1 | unit tests | `unit_tests.txt` |
| 2 | controlled late-arrival test, no impairment | `late_arrival/` |
| 3 | **high jitter**: `tc qdisc add dev lo root netem delay 40ms 20ms`, 4 clients, **5 runs × 50 commands**, 500 ms lead, ±25 ms tolerance, one PCAP per run | `high_jitter/` |
| 4 | late-arrival test again, under high jitter | `late_arrival_high_jitter/` |
| 5 | summary tables, environment record, archive | `SUMMARY.md`, `environment.txt` |

netem is always cleared at the end, even after Ctrl-C or a failure. To check it manually, run `tc qdisc show dev lo`. The output should not mention `netem`.

The last line of the output prints where the archive is, for example:

```
DONE. Send this file back:  /home/<you>/cddap-kairos/results/member3_20261219-150312.tar.gz
```

## D. Copy the results to your Mac

The simplest way is to serve the file from the VM and download it in a browser on the Mac:

```bash
ip -4 addr show | grep inet          # note the VM address, e.g. 192.168.x.y
sudo firewall-cmd --add-port=8000/tcp
cd ~/cddap-kairos/results && python3 -m http.server 8000
```

On the Mac, open `http://192.168.x.y:8000` in a browser and download the `member3_….tar.gz` file. Then press Ctrl-C in the VM to stop the server.

## What "good" looks like

- **True error / true divergence columns.** These use the injected clock skew as ground truth, so they don't depend on the offset estimate. The tolerance check uses them. The "vs confirm" columns only show scheduling precision.
- **`SUMMARY.md` (high jitter).** Each run should show **5 PCAPs = yes**. Worst |target error| and divergence should be **≤ 25 ms**. Missing outcomes and late drops should both be **0**: with a 500 ms lead, 40 ± 20 ms of delay should not make commands late.
- **Late-arrival tests.** Each should report `"pass": true`, with 10 `LATE_DROPPED`, 5 `DUPLICATE` and the on-time commands `EXECUTED`.
- **If a run fails, keep it.** Don't re-run until it passes. The report has to explain failures, not hide them.

Options: `RUNS=5 COMMANDS=50 SEED=1 IFACE=lo bash scripts/run_member3_experiments.sh`.
To test the script without netem, run `NO_NETEM=1 RUNS=1 COMMANDS=5 bash scripts/run_member3_experiments.sh`. That dry run also works on a Mac.
