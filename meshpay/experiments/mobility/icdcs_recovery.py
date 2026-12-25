"""Recovery for the unattended equal-byte campaign. No global power policy edits."""
import json
import os
from pathlib import Path
import time

MIN_AVAILABLE_KIB = 3 * 1024**2
AC = Path("/sys/class/power_supply/AC/online")


class StopCampaign(Exception):
    """Stop without an automatic restart on invalid evidence or configuration."""


def available_kib():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1])
    raise StopCampaign("Cannot determine available RAM")


def wait_ready():
    while True:
        if AC.read_text().strip() != "1":
            raise StopCampaign("Reconnect AC and relaunch. Sleep inhibition released.")
        ram = available_kib()
        if ram >= MIN_AVAILABLE_KIB:
            return
        print(f"Waiting for RAM: {ram//1024} MiB available, need 3072 MiB", flush=True)
        time.sleep(60)


def recover(dest, target, spec, out):
    """Return True to archive a completed measurement without rerunning it."""
    partial = target.with_suffix(".partial")
    manifest = dest/"manifest.json"
    if manifest.exists() and json.loads(manifest.read_text()) != spec:
        raise StopCampaign(f"Changed manifest at {dest}")
    if (dest/"invalid.txt").exists():
        raise StopCampaign(f"Inspect validation failure at {dest}")
    sealed = (dest/"completed.json").exists()
    if (sealed and not manifest.exists()) or (target.exists() and not sealed):
        raise StopCampaign(f"Unmatched evidence at {dest} or {target}")
    if partial.exists():
        partial.rename(partial.with_name(f"{partial.name}.{time.time_ns()}"))
    if sealed:
        return True
    failed = out/"interrupted"/dest.parent.name
    if dest.exists():
        failed.mkdir(parents=True,exist_ok=True)
        saved = failed/f"{dest.name}.{time.time_ns()}"
        dest.rename(saved)
        print(f"Preserved interrupted attempt in {saved}",flush=True)
    if len(list(failed.glob(dest.name+".*"))) >= 5:
        raise StopCampaign(f"Five interrupted attempts for {dest.name}. Inspect {failed}")
    return False


def inhibit():
    import dbus
    manager = dbus.SystemBus().get_object("org.freedesktop.login1", "/org/freedesktop/login1")
    return manager.Inhibit("sleep:idle:handle-lid-switch","MeshPay ICDCS",
                           "Unattended wireless emulation","block",
                           dbus_interface="org.freedesktop.login1.Manager").take()
