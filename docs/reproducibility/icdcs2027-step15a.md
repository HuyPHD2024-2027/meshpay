# Step 15A — One honest pilot

**Prepared for execution review. No live result.** The [offline job](https://github.com/HuyPHD2024-2027/meshpay/actions/runs/50929299426) at `287509c` passed compilation, ten tests and the command preview. The launcher test mocks the benchmark. This is separate from the Step 14 campaign planner.

## Preview

From the repository root on the icdcs branch, inspect the exact generated command without creating the run directory.

```bash
python3 -m meshpay.experiments.mobility.icdcs_pilot
```

## Execution proposal

Use the local MeshPay Mininet-WiFi host exclusively for one run. Record the machine name and free bytes at launch. Check CPU, RAM, disk, wireless dependencies and that no other Mininet job is active. Reserve 185 s of configured time plus topology startup, teardown and analysis. Allow a 10-minute host slot for this probe and inspect any overrun manually. The slot is a planning allowance. There is no forced termination. Check available disk against previous trace-heavy runs before approving. The initial storage limit in the experiment is uncapped.

After separate approval, run once from the repository root with the system Python configured for the local wireless environment.

```bash
sudo env WMEDIUMD_DIR="$HOME/PHD2024-2027/wmediumd" /usr/bin/python3 -m meshpay.experiments.mobility.icdcs_pilot --run
```

The launcher requires a clean benchmark source and a fresh directory. It records the revision, effective command, study environment and host information under `results/icdcs27/pilot-2-seed30/manifest.json`. It never schedules a second run. Keep every failure, including partial logs. Resolve the cause and agree on a new output path before repeating.

- Seed 30, 16 clients and 8 equal validators, six approvals, Epidemic over ad hoc radio, no faults or QAE.
- Random Direction 0.5–2 m/s, 200 × 160 m area, 30 m nominal range, ax5 channel 36 at 20 MHz.
- 64 bundles and 262144 bytes per exchange. No persistent store cap. Legacy vaccine pruning off.
- 5 s warm-up, 120 s injection at 2 requests/s and 60 s drain. Expect 240 requests. Measure each deadline from creation.

## Review and stop

Review `review.json` alongside `run-0000/`. A failed subprocess or unreadable artifact can stop before the review file exists.

1. Reconcile manifest, benchmark_config.json, benchmark.json and payment.log. Require 240 scheduled, submitted and distinct created requests, correct timing and full follow-up.
2. Check traces/payments.jsonl for actual validator receipt and matching verified returns, then check certification and recipient acceptance separately. Inspect byzantine_metadata.json and byzantine_safety.json. Preserve any conflicts.
3. Check network_raw.jsonl and router logs for RX and TX growth, missed contacts, timeouts and routing failures. Inspect queue growth, the final 30 s of injection and pending counts every 10 s. A drain can conceal sustained overload.
4. Stop after the probe even on success. A zero-certification control requires diagnosis before proceeding. No rate selection, attack comparison or 15B sweep follows automatically.
