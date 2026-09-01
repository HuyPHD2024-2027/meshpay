# 03 — Learning-router ablations

Original checkpoints: Tasks 10–19. This specification implements the three progressively federated baselines before CA-FEL, so any CA-FEL gain can be attributed to its additional mechanisms.

## What it does

Implements and tests Local-Q, direct-encounter WAFL-Q, and cached/relayed DFL-Q; runs each in a smoke scenario and appends it to the matched packet-loss, authority-isolation, and targeted-load matrices.

## What changes

- `dtn/local_q.py`, `dtn/wafl_q.py`, `dtn/cached_dfl_q.py` plus benchmark/runner registration.
- `meshpay/learning/model_cache.py` with deterministic entry and byte limits.
- Unit tests for each router and cache; smoke/matrix output roots and after-router figures.

## How it changes behavior

Local-Q subclasses the existing router interface, uses the shared learner and generic utility, learns from local encounters only, and sends/aggregates no model updates. It always permits direct delivery and respects TTL, buffer, and native-copy rules; a documented classical fallback applies before sufficient observations.

WAFL-Q reuses Local-Q state/actions/reward/replication/fallback, exchanges only its current model directly with an encountered peer, validates schema/version/size/finiteness, and applies one documented sample-aware pairwise aggregation rule. It never relays third-party updates or adds caching/robust aggregation.

Cached-DFL-Q retains WAFL-Q behavior but transmits the current model plus a bounded cache subset. One active version per origin is retained; duplicate/rollback updates are rejected; relay provenance, receiver-observed age, and hops remain attached. Accepted model influence is weighted by sample count, age, and hops. All three use the same learning-byte fraction and generic utility; none introduces contact scheduling or MeshPay utility.

## Impact and expected result

The sequence isolates the value of local learning, direct federation, then delayed relay. Smoke expectations: Local-Q emits zero network learning bytes; WAFL-Q completes a direct exchange; Cached-DFL-Q relays a model beyond its origin and rejects expired work while payments confirm. Matrix results must distinguish payment confirmation and acceptance, application delivery, adaptation/recovery, cache behavior/staleness, and byte cost. Do not call model dissemination alone an application benefit.

## Verification and result record

Run each router's focused tests and the exact one-seed smoke command, inspect logs for tracebacks/non-finite/schema events, then redraw the three cumulative figures after each append. `context/results/03-learning-router-ablations.md` must list router/version, profile/seed/attack, raw/figure paths, update/cache counters, confirmation and acceptance separately, and invalid/missing runs.
