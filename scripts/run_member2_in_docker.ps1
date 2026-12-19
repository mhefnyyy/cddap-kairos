# Run the Member 2 (clock sync) experiments with REAL Linux netem inside
# Docker Desktop on Windows.  Docker Desktop's Linux kernel has sch_netem, and
# the container's own "lo" is impaired, never the host.  Results land in
# .\results\member2_<stamp>\ plus a .tar.gz next to it.
#
#   powershell -ExecutionPolicy Bypass -File scripts\run_member2_in_docker.ps1
#   quick check first (about 2 minutes):
#   $env:RUNS=1; $env:COMMANDS=5; $env:ASYM_RUNS=1; powershell -ExecutionPolicy Bypass -File scripts\run_member2_in_docker.ps1
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host "Docker not found. Install Docker Desktop and start it."; exit 1 }
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Docker is not running. Open Docker Desktop and wait until it says 'Engine running'."; exit 1 }
function Get-Opt($name, $default) { $v = [Environment]::GetEnvironmentVariable($name); if ($v) { $v } else { $default } }
$Image    = Get-Opt "IMAGE" "python:3.12-slim"
$Runs     = Get-Opt "RUNS" "5"
$Commands = Get-Opt "COMMANDS" "50"
$Seed     = Get-Opt "SEED" "1"
$Asym     = Get-Opt "ASYM_RUNS" "2"
Write-Host "Starting $Image with NET_ADMIN (netem): $Runs runs x $Commands commands ..."
# NOTE: no double quotes inside $inner. Windows PowerShell 5.1 drops embedded
# double quotes when it passes an argument to a native program (docker.exe),
# which would cut the bash command short after the first word.
# The run happens on the container's OWN disk (/tmp/work): writing logs through
# the Windows bind mount is slow enough to distort the timestamps.  Results are
# copied back to .\results\ at the end.
$inner = 'echo installing iproute2 and tcpdump in the container ...; ' +
         'apt-get update -qq > /dev/null; apt-get install -y -qq iproute2 tcpdump procps iputils-ping > /dev/null; ' +
         'echo container kernel: $(uname -r); ' +
         'mkdir -p /tmp/work/results; cp -r /work/kairos /work/scripts /work/tests /work/run_baseline.py /tmp/work/; ' +
         'tr -d \\r < /tmp/work/scripts/run_member2_experiments.sh > /tmp/run_member2.sh; ' +
         'KAIROS_ROOT=/tmp/work bash /tmp/run_member2.sh; s=$?; ' +
         'mkdir -p /work/results; cp -r /tmp/work/results/member2_* /work/results/; ' +
         'echo results copied to the results folder of the repo; exit $s'
docker run --rm --cap-add NET_ADMIN --cap-add NET_RAW `
  -e RUNS=$Runs -e COMMANDS=$Commands -e SEED=$Seed -e ASYM_RUNS=$Asym `
  -v "${Root}:/work" -w /work $Image bash -c $inner
exit $LASTEXITCODE
