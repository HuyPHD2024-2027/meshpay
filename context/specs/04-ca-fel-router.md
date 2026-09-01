# 04 — CA-FEL router

Original checkpoints: Tasks 20–26. This specification adds the proposed router only after the common learner and ablation baselines are available.

## What it does

Implements conservative encounter-capacity estimation, joint application/model scheduling, delay/provenance-aware aggregation, portable utility adapters, and their integration in `dtn/ca_fel.py`. It then fault-tests CA-FEL and appends it to each matched MeshPay attack matrix.

## What changes

- Add `contact_estimator.py`, `contact_scheduler.py`, `delay_aware_aggregation.py`, and `policy_validator.py` under `meshpay/learning/`.
- Add `utilities/generic_dtn.py` and `utilities/meshpay.py`.
- Add `dtn/ca_fel.py`, runner/benchmark integration, focused tests, and ablation switches.

## How it changes behavior

The estimator uses elapsed contact time, observed peer-contact durations, throughput/loss EWMAs, transferred bytes, and uncertainty margin to calculate finite, non-negative remaining capacity. It never uses future contacts or synchronized clocks. Scheduler ranks encoded items by expected utility gain/size, constrains total bytes to capacity and learning bytes to the configured fraction, and allows direct destination/urgent application work to preempt learning.

Aggregation verifies origin/schema, rejects duplicate/rollback/non-finite work, clips update norms, calculates receiver-observed age, decays age/hops, caps each source, counts independent origins rather than relay paths, uses robust aggregation only with enough independent sources, validates candidates against bounded replay, and retains the prior policy on failure. The generic utility rewards delivery/progress/delay/bytes/queue pressure/drops; MeshPay additionally rewards valid returned signatures, confirmation, and acceptance, never invalid/duplicate/replayed signatures. CA-FEL imports only `TaskUtility`.

Integrate sparse/quantized delta selection, bounded store-carry-forward relay, per-component reward/schedule logs, persistence, direct delivery, and switches disabling contact budget, relay, staleness, source cap, or task utility.

## Impact and expected result

CA-FEL allocates short contacts without starving useful payloads and limits stale/overrepresented model influence. Fault tests must safely reject duplicate ids, rollback versions, non-finite/excessive values, multi-path duplicates, early contact ends, low-diversity aggregates, and invalid candidates. Smoke requires delivery and budget-compliant learning bytes. The one-seed attack matrix provides implementation evidence only—not superiority evidence.

## Verification and result record

Run estimator, scheduler, aggregation, policy-validator, utility, CA-FEL, smoke, and injected-fault tests. Append CA-FEL to all three attack matrices and redraw figures. Record capacity/scheduling decisions, rejected updates, source diversity, model age/hops, per-class bytes, exact artifacts, and confirmation versus acceptance in `context/results/04-ca-fel-router.md`.
