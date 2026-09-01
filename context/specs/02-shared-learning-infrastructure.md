# 02 — Shared learning infrastructure

Original checkpoints: Tasks 07–09. This specification supplies the generic, deterministic components that every learning router uses; it deliberately contains no CA-FEL policy or MeshPay-only reward.

## What it does

Defines application-neutral routing feedback, a common Q learner/feature schema/checkpoint representation, and store-carry-forward model-update envelopes with explicit traffic accounting.

## What changes

- Add `meshpay/learning/task_utility.py` and `events.py`; extend `dtn/router.py` with optional feedback hooks.
- Add `meshpay/learning/q_model.py`, `features.py`, and `checkpoint.py`.
- Add `meshpay/learning/update.py` and `metrics.py`; classify update bundles in `dtn/bundle.py` and `dtn/store.py`.
- Add focused tests for utility feedback, router compatibility, model/features, update validation, and accounting.

## How it changes behavior

`TaskUtility.progress(event, context)` and `terminal_success(event, context)` are the only application-specific input available to the learning core. Generic features include link EWMA/inter-contact behavior, conservative capacity estimates, encounter/destination history, local/peer queue occupancy, bundle size/age/TTL/priority/copy budget, and recent delivery/delay/drop/congestion. Quorum, authorities, and voting weights are forbidden features.

The Q model has seeded initialization, fixed ordered feature schema and hash, finite-value checks, reproducible serialization, epsilon-greedy training, deterministic evaluation, version/source/sample metadata. A model update carries origin/id/version/schema/model hashes/sample count/origin counter/receiver first-seen monotonic time/hops/encoded bytes/authentication tag. Do not infer freshness from synchronized clocks: use origin-local order, receiver-observed residence, and hop count.

Account `application_*_bytes`, `routing_control_*_bytes`, and `learning_*_bytes` independently. Reject duplicate, corrupt, schema-mismatched, rollback, and non-finite updates before aggregation. Learning traffic must never become application goodput.

## Impact and expected result

All learning variants are comparable because they share state representation, action/reward boundary, validation, and byte definitions. Existing classical routers continue unchanged when no feedback hook is supplied. Expected result: deterministic unit tests, inspectable update provenance, and unambiguous application/control/learning totals in artifacts.

## Verification and result record

Run `tests/test_task_utility.py`, `test_router_feedback.py`, `test_q_model.py`, `test_learning_features.py`, `test_learning_update.py`, and `test_learning_accounting.py`. Record schemas/hashes, rejection cases, byte-counter evidence, changed files, and test output in `context/results/02-shared-learning-infrastructure.md`.
