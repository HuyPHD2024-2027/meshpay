# 05 — Generic-DTN validation

Original checkpoints: Tasks 27–28. This specification tests whether CA-FEL mechanisms generalize beyond offline-payment semantics.

## What it does

Adds a generic DTN workload to the existing matrix runner and produces one-seed comparative evidence under loss, service isolation, and hotspot load.

## What changes

- Add `examples/dtn_routing_benchmark.py` and dispatch to it when `--workload generic-dtn` is selected.
- Complete `configs/ca_fel_generic_dtn.json`; add generic benchmark and plot tests.
- Add `scripts/generic_dtn/plot_generic_dtn_results.py` and generic output/figure roots.

## How it changes behavior

The workload generates reproducible random unicast pairs with multiple bundle sizes, priorities, and TTLs at an open-loop offered rate. It reuses topology, mobility, wireless medium, queues/buffers, and attack-controller timing from MeshPay, but must import neither MeshPay payment objects nor authority/signature/quorum classes. Packet loss remains packet loss; authority isolation becomes service isolation of critical destination/gateway nodes; targeted payment load becomes hotspot congestion.

The generic output contains only `created_bundles`, `delivered_bundles`, delivery ratio, end-to-end delay, hop count, overhead ratio, buffer drops, application/learning bytes, recovery time, and per-flow fairness. It must contain no payment/finality/quorum fields.

## Impact and expected result

This removes the possibility that a CA-FEL delivery outcome is solely an artifact of the MeshPay reward adapter. Expected result: all seven routers execute through the same runner without MeshPay objects, figures show delivery/delay/overhead/recovery/drops/bytes/fairness, and conclusions are stated as generic transport behavior rather than finality.

## Verification and result record

Run the generic benchmark/plot tests and the three exact source-plan seed-20 commands. Verify all seven routers and no prohibited fields/imports. In `context/results/05-generic-dtn-validation.md`, state profile, seed, disruptions, raw/figure paths, generic metric values, learning bytes, invalid runs, and a clear separation from MeshPay conclusions.
