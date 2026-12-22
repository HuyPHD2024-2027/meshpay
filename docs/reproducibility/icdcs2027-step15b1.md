# Step 15B.1 — Honest offered-load calibration

The [offline run](https://github.com/HuyPHD2024-2027/meshpay/actions/runs/50933188549) checked compilation, 15 tests, and a dry preview. It did not run Mininet. The tests mock execution and exercise the 17-launch count, reuse, configuration mismatch, disk guard, safe resumption and distinct validator receipts.

Use the same host, system Python, radio installation and source baseline as Step 15A. Start in the updated MeshPay checkout on icdcs. Ensure no other experiment is active. The launcher checks for a clean benchmark tree and compares the underlying benchmark with f9508a9. Keep the original pilot directory in place.

```bash
/usr/bin/python3 -m meshpay.experiments.mobility.icdcs_load
df -h .
sudo env GIT_OPTIONAL_LOCKS=0 WMEDIUMD_DIR="$HOME/PHD2024-2027/wmediumd" /usr/bin/python3 -m meshpay.experiments.mobility.icdcs_load --run
```

The preview is read-only. Execution uses one exclusive host and the existing pilot audit. The original 2/s seed 30 is read and rechecked without rewriting it. The 17 additional runs require 52 min 25 s of configured time plus startup, shutdown and audit. Reserve 75 minutes as a planning estimate. Check disk before running. The 2 GiB pre-run guard is a minimum, not a forecast of total space. Preserve all traces. The launcher stops on an invalid control, missing evidence, unexpected revision, process error or insufficient disk.

| Offered requests/s | New seeds | Scheduled requests per run |
|---|---|---|
| 0.25 | 30–32 | 30 |
| 0.5 | 30–32 | 60 |
| 1 | 30–32 | 120 |
| 2 | 31–32 | 240 |
| 3 | 30–32 | 360 |
| 5 | 30–32 | 600 |

## Outputs and recovery

Results live under `results/icdcs27/load-v1/rate-*/seed-*/`. Each new cell has a manifest, console.log and run-0000. A completed.json marker requires successful execution and review. Progress and the per-cell P60 fraction print to the terminal. The running summary.json includes per-requester counts and rates.csv contains one row per audited cell. Confirm 18 rows including the pilot before analyzing the curve.

For a pause between runs or insufficient space, repeat the execution command with `--run --resume`. Every finished cell is rechecked against its original metadata and raw artifacts. If a directory lacks a completion marker, inspect the logs and preserve that entire directory in a separate archive before retrying. Never manually mark an invalid run complete. A zero-certification control requires diagnosis before resuming.

Compare all three seeds at each rate. Check deadline hits divided by creations, completed certificates per 180 seconds, last 30 seconds of injection, pending counts at 90, 120 and 180 seconds and recipient acceptance. The requester breakdown distinguishes fewer than six distinct validator receipts by deadline from other misses. It cannot alone attribute all other misses to the return path. Check signature and return traces before making causal claims. No automatic rate selection or fault campaign follows.
