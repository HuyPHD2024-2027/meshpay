#!/usr/bin/env bash
# Launch from the laptop owner's login. Only the service needs root.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $EUID = 0 ]]; then
    echo "Launch as your regular user. The script calls sudo." >&2
    exit 1
fi
test -f "../Latex/Papers/Paper 2026/scripts/three_baseline.py"
mountpoint -q /mnt/windows || { echo "Mount /mnt/windows first"; exit 1; }
grep -qx 1 /sys/class/power_supply/AC/online || { echo "Connect the charger"; exit 1; }
/usr/bin/python3 -c 'import dbus,numpy,matplotlib'
sudo /usr/bin/systemd-run --unit=meshpay-icdcs --collect --service-type=exec \
  --working-directory="$PWD" --description="MeshPay equal-byte comparison" \
  -p Restart=on-failure -p RestartSec=120s -p RestartPreventExitStatus=78 \
  -p StartLimitIntervalSec=3600 -p StartLimitBurst=8 \
  -p KillMode=control-group -p OOMPolicy=kill -p TimeoutStopSec=45s \
  -p MemoryHigh=5G -p MemoryMax=7G -p MemorySwapMax=512M \
  /usr/bin/python3 -u -m meshpay.experiments.mobility.icdcs_unattended "$(id -un)"
echo "Check sudo journalctl -fu meshpay-icdcs before closing the lid."
