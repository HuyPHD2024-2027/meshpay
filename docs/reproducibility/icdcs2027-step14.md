# Task 14 — ICDCS 2027 emulation preparation

## Status

Offline implementation verified. Live validation is pending Step 15 approval.

## Scope completed

Generate manifests from the repository root with Python 3. Use a fresh output directory for each suite. These commands create plans and actor JSON files only.

```sh
python3 -m meshpay.experiments.mobility.icdcs2027 pilot results/icdcs27/pilot
# Illustration of the manuscript's provisional rate
python3 -m meshpay.experiments.mobility.icdcs2027 honest results/icdcs27/honest --rate 2
python3 -m meshpay.experiments.mobility.icdcs2027 persistent results/icdcs27/persistent --rate 2
python3 -m meshpay.experiments.mobility.icdcs2027 transient results/icdcs27/transient --rate 2
```

- The pilot uses 0.25, 0.5, 1, 2, 3 and 5 requests/s on seeds 30–32. Keep these exploratory seeds outside the paired study. Inspect matched honest delivery, verified approvals, deadline success, tail throughput, backlog and resource limits before freezing the study rate. Confirm the selected load and reconcile the manuscript before Step 15.
- At 2/s the honest suite has 190 runs on seeds 20–29. It reuses the low-speed, 64-bundle, uncapped control for the capacity and speed comparisons. Each seed has 16 clients, 8 validators, a 5 s warm-up, 120 s injection and 60 s drain. Apply each manifest row's environment alongside the host's WMEDIUMD_DIR. Use a fresh empty run path once per command.
- Persistent has 200 treatments. Pair the missing zero-fault cell with the honest low-speed control. Relay sets and validator sets are nested within each seed. The selective scenario uses two withholding validators and requesters sta1–sta4. Three silent validators exceed the safety theorem's fault assumption. Record actual conflicts separately.
- The prior suite requires --rankings pointing to JSON mapping each seed string to all 16 station names in descending prior transit count. Supply an independent earlier observation, record the tie rule and freeze the file before measurement. Never rank with the outcome trace. This adds 40 runs.
- Transient has 50 runs with 420 s injection and 60 s drain. The actor clock changes at 120 and 240 s even for validator-only faults. The network controller remains disabled in that case. Authority phase events record the first observed processing in a phase. A phase with no deliveries may have no observation. Relay acknowledgments record each policy application. Compare their observed times to the intended boundaries before interpreting mixed windows.

## Verification

[Offline verification run](https://github.com/HuyPHD2024-2027/meshpay/actions/runs/50840972847) passed compilation, six tests and a dry generation of 18 pilot entries.

```sh
python3 -m compileall -q meshpay
python3 -m unittest discover -s tests -p test_icdcs2027.py -v
```

## Evidence

Call `meshpay.experiments.mobility.icdcs_audit.audit(run_directory, manifest_row)` on a completed run. Keep benchmark.json, benchmark_config.json, payment.log, byzantine_metadata.json, byzantine_safety.json, attack_metadata.json where applicable, network_raw.jsonl and traces. The audit uses first verified matching collector approvals per validator, deduplicated certificates, deadline shortfall, recipient acceptance and 10 s completion counts. Review issues and safety outcomes before aggregation. Zero suppression is retained and flagged. An empty or corrupt trace needs an independent completeness check. Recovery is measured from restoration using three consecutive positive matched control bins during injection. A missing recovery is censored at 180 s after restoration.

## Limitations and next action

No measured rates, fault thresholds or performance claims. The controller applies relay policies sequentially and delays can shift actual exposure. Transit refusal uses drop_all on the outer transit bundle, including mixed batches. Held copies may outlive deactivation in the existing delay policy and validator delay blocks processing. Neither delay policy is in these suites. Routing is unchanged.

Before a campaign, validate the Mininet-WiFi environment and radio settings, trace completeness, offered vs created requests, equal weights throughout and matched controls. The manifest generator accepts an explicit rate without proving its origin. Pilot selection, prior ranking acquisition, full sweep execution, fitted reply models and confidence intervals remain separate work.
