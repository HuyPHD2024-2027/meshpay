# Phase 2 request-expiry comparison

From the MeshPay checkout on branch `icdcs`, preview the exact commands without running Mininet-WiFi.

```bash
python3 -m meshpay.experiments.mobility.icdcs_phase2 --core
```

On an idle wireless emulation host with interactive sudo and adequate storage, run the six pilots first. The second command reuses validated pilots and continues with the 60 study runs.

```bash
sudo /usr/bin/python3 -m meshpay.experiments.mobility.icdcs_phase2 --run
sudo /usr/bin/python3 -m meshpay.experiments.mobility.icdcs_phase2 --run --core
```

Use the same `--out /path/to/fresh/campaign` on both commands for an alternative filesystem. Default output is `results/icdcs27/request-expiry-v1`. Repeating a command skips matching completed cells. Incomplete runs or changed manifests stop execution. Preserve failed artifacts and investigate before selecting a fresh output root. Based on the largest previous cell (194 MiB), budget roughly 15 GiB including the 2 GiB reserve and recheck actual pilot sizes before the study. At 185 seconds each, the minimum runtime is 18.5 minutes for six pilots and 185 minutes for 60 study cells, plus setup, teardown and analysis.

The dedicated pilot seed 30 is excluded from paired estimates. The three policies are Epidemic, deadline ordering and full QAE. Each uses 1 request/s, 120 requests, K=64, a 60-second deadline, identical application-level unbatching and separate B=16 and B=128 runs. Inside each seed and storage setting the study randomizes policy order deterministically. Transport exchange batches remain enabled. The physical lifetime of each request and approval is limited to the remaining interval measured from payment creation. Certificates retain their independent physical TTL. A fixed per-bundle TTL of 60 seconds is a different experiment.

The active runtime checks generated votes and certificates against the committee before encoding in this omission-only comparison. Relays match compact vote identifiers, and certificate checks at relays remain structural. This does not establish relay-level cryptographic verification under injection faults. The controller supplies the absolute deadline through existing TTL fields. Report this emulation assumption. No prior batched, 900-second runs are matched controls.

Check `pilots.json` before continuing. Inspect authority delivery, verified returns, certificate and acceptance counts, throughput, backlog and radio counters. A zero-certification pilot stops the campaign. Study runs retain zero outcomes. The report in `core.json` includes the mean difference in P60 for QAE minus each control with 20,000 seed-pair resamples. Transport counts reflect attempted payload and acknowledged exchange windows. Store measurements sample serialized payload size approximately once a minute and exclude metadata and process memory. To apply a calibrated payload byte cap, pass `--max-store-bytes N` to both commands in a separate fresh output root. These caps do not equalize whole-process memory. Weighted, fault, and individual ablation runs require separate manifests and validation.
