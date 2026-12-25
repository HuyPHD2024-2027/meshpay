"""System service entry point. Exit 78 means manual intervention is required."""
import errno
import os
import subprocess
import sys
import traceback

from .icdcs_recovery import AC, StopCampaign, inhibit
from .icdcs_three import main, ROOT, OUT


def service():
    owner=sys.argv[1]
    if AC.read_text().strip()!="1":
        raise StopCampaign("Connect AC before launching")
    fd=inhibit()
    try:
        print("MeshPay: lid, idle and sleep inhibitor acquired",flush=True)
        sys.argv=[sys.argv[0],"--suite","baseline","--include-pilots","--run","--recover"]
        main()
        paper=ROOT.parent/"Latex/Papers/Paper 2026"
        subprocess.run(["/usr/sbin/runuser","-u",owner,"--","/usr/bin/python3",
                        str(paper/"scripts/three_baseline.py"),str(OUT/"baseline.json"),
                        str(paper/"figures/three-protocol-v1")],check=True)
        print("All 60 cells verified and baseline plots generated",flush=True)
    finally:
        os.close(fd)


if __name__=="__main__":
    try:
        service()
    except (StopCampaign, SystemExit, ValueError, KeyError) as exc:
        print(f"Campaign stopped: {exc}",file=sys.stderr)
        sys.exit(78)
    except OSError as exc:
        traceback.print_exc()
        sys.exit(1 if exc.errno in (errno.ENOMEM,errno.EAGAIN,errno.EIO) else 78)
