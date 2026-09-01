# 08 — CA-FEL ablations and findings

Original checkpoints: Tasks 34–35. This specification attributes outcomes to individual CA-FEL mechanisms and turns validated artifacts into research findings.

## What it does

Runs controlled CA-FEL ablations, validates every figure and conclusion, then writes the experiment manifest and results document.

## What changes

Use the CA-FEL switches/configuration to disable exactly one mechanism per run: contact-capacity budget, store-carry-forward relay, staleness/hop weighting, per-source cap, candidate validation/rollback, or application task utility. Separately vary learning-byte fraction (0.02, 0.05, 0.10, 0.20) and full models versus sparse/quantized deltas. Keep full CA-FEL as an unchanged control.

## How it changes behavior

Start each ablation at seed 20. Promote only a meaningful mechanism effect to seeds 20–24, keeping all other profile, checkpoint, topology, traffic, and attack fields constant. Measure application delivery, MeshPay finality, delay, recovery, application/learning bytes, rejected updates, model age/hops, contributor diversity, capacity utilization, and buffer drops. A byte-fraction sweep changes only the fraction; it is not evidence for any other mechanism.

Validate figures point-by-point: raw-log directory and fingerprint, expected router/seed presence, correct 60/30/60 phase marks, seed-level intervals, payment-versus-network throughput wording, distinct confirmation/acceptance, learning overhead inclusion, installed/validated/removed attack plus recovery, and independent generic-DTN/MeshPay narratives. Retain negative and neutral results.

## Impact and expected result

The final argument can say which mechanism helps, where it costs traffic or fairness, and whether generic delivery gains differ from MeshPay finality gains. It cannot claim a contribution from an ablation that changes more than one variable or a figure lacking raw evidence. Expected deliverables are `docs/ca_fel_experiment_manifest.md` and `docs/ca_fel_results.md` plus the final log and figure roots.

## Verification and result record

In `context/results/08-ablations-and-findings.md`, enumerate every ablation/control, fixed versus changed field, seed state, raw/figure paths, validity/fingerprint, measured effects, and unsupported research questions. Link the final documents and state whether the plan's contribution statement is supported, qualified, or omitted.
