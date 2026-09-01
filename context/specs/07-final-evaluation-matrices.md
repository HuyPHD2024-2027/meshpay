# 07 — Final evaluation matrices

Original checkpoints: Tasks 31–33. This specification produces the statistical evidence for online/frozen MeshPay and generic-DTN claims.

## What it does

Runs five independent seeds (20–24) for all seven routers under three MeshPay attacks, repeats them under frozen policies, and runs matching five-seed generic-DTN evidence with the selected checkpoints.

## What changes

No algorithmic behavior should change here. This phase writes immutable raw run directories, matched summaries, confidence-interval figures, and explicit missing-run records under the source-plan final output roots.

## How it changes behavior

The online matrices load training checkpoints then permit adaptation/exchange. Frozen matrices load the same compatible models and prohibit updates/exchange; reused classical rows require fingerprint compatibility. Generic matrices use `--workload generic-dtn` and must not select the MeshPay utility adapter.

For each condition, analyze seeds as independent replicates and calculate means/95% confidence intervals across seeds. Do not pool time samples as replicates. For MeshPay, report created, confirmed, and accepted TPS and offered rates separately; time to quorum and acceptance latency; funnel stage/backlog; post-restoration recovery; reachable authority power; application/control/learning traffic; confirmed payments per transmitted MB. For generic DTN, report only generic delivery, delay, overhead, drops, recovery, traffic, and fairness.

## Impact and expected result

Results can support comparative claims only when each point has five valid seeds or an explicit missing/invalid record. Frozen versus online isolates operational federation cost and adaptation. Expected figures live under `figures/ca-fel/final-online/`, `final-frozen/`, and `generic-dtn/final/`, with matching raw logs and summaries.

## Verification and result record

Before plotting, validate fingerprints, profile/router/attack/seed coverage, raw artifacts, attack lifecycle, and recovery/settlement evidence. In `context/results/07-final-evaluation-matrices.md`, tabulate each expected condition and its valid/missing state, run roots, checkpoint hashes, confidence-interval method, frozen zero-learning-byte proof, and separate MeshPay/generic findings.
