# Task 02 — Create Byzantine user and authority node foundations

## Status

completed

## Checklist and result

- [x] **Inspect honest client and authority implementations.**
  - Result: the honest `Client` remains responsible for payment creation, verified vote collection, strict quorum, confirmation creation, and recipient crediting. The honest `Authority` retains transfer, balance, sequence, signature, epoch, vote, and confirmation validation.

- [x] **Create Byzantine package exports and profiles.**
  - Result: `meshpay/offline/byzantine_nodes/__init__.py` exports `ByzantineClient`, `ByzantineAuthority`, roles, activation phases, user/authority behavior names, selection specifications, plans, and the JSON loader.
  - Result: `byzantine_profiles.py` defines role-specific behavior validation, activation, probability, delay, rate, arbitrary JSON parameters, deterministic selection, and stable per-actor seeds.

- [x] **Create `ByzantineClient`.**
  - Result: `meshpay/offline/byzantine_nodes/byzantine_client.py` subclasses `Client`, stores its validated profile and seed, and emits auditable initialization events. Task 03 will implement its concrete malicious actions.

- [x] **Create `ByzantineAuthority`.**
  - Result: `meshpay/offline/byzantine_nodes/byzantine_authority.py` subclasses `Authority`, stores its validated profile and seed, and emits auditable initialization events. Task 04 will implement omission/equivocation behaviors.

- [x] **Add narrow hooks to honest nodes.**
  - Result: `Client._after_transfer_created()` and `Client._allow_confirmation_creation()` preserve honest defaults while supporting later Byzantine object generation and withholding.
  - Result: `Authority._allow_transfer_response()` and `Authority._after_signed_transfer()` preserve honest validation/signing while supporting later withholding and vote transformation.

- [x] **Add deterministic actor assignment.**
  - Result: selection supports explicit names, counts, or fractions, with mutually exclusive validation and SHA-256-derived stable seeds rather than Python process-randomized hashes.

- [x] **Resolve Byzantine authority voting weight.**
  - Result: fraction selection minimises distance from the requested voting-weight fraction for committees up to 16 authorities and uses deterministic greedy selection above that size. Resolved metadata records count, selected names, individual weights, Byzantine weight units, total units, and actual weight fraction.

- [x] **Integrate benchmark configuration and metadata.**
  - Result: both `examples/meshpay_benchmark.py` and `scripts/run_meshpay_benchmark_matrix.py` accept one compact `--byzantine-config <json>` option.
  - Result: the benchmark resolves actors before Mininet starts, instantiates Byzantine classes only for selected names, embeds resolved data in `benchmark_config.json`, and writes `byzantine_metadata.json`.
  - Result: `configs/byzantine_foundation.json` provides a deterministic foundation example.

- [x] **Reject invalid configurations before emulation.**
  - Result: invalid JSON/root type, missing files, role-incompatible behaviors, contradictory selectors, unknown actors, invalid fractions/probabilities, and overfull counts raise explicit errors.

- [x] **Add focused tests.**
  - Result: `tests/test_byzantine_configuration.py`, `tests/test_byzantine_node_foundation.py`, and `tests/test_byzantine_benchmark_metadata.py` cover profiles, assignment, weight resolution, honest-compatible nodes/hooks, factory selection, and metadata output.

## Verification

- `PYTHONPYCACHEPREFIX=/tmp/meshpay_pycache python3 -m pytest -q tests/test_byzantine_configuration.py tests/test_byzantine_node_foundation.py tests/test_byzantine_benchmark_metadata.py` — **14 passed**.
- `PYTHONPYCACHEPREFIX=/tmp/meshpay_pycache python3 -m pytest -q tests/test_byzantine_configuration.py tests/test_byzantine_node_foundation.py tests/test_byzantine_benchmark_metadata.py tests/test_payload_batching_and_weight_cache.py tests/test_authority_isolation.py tests/test_authority_isolation_matrix.py tests/test_authority_isolation_metrics.py tests/test_dtn_exchange_performance.py` — **34 passed**.
- `PYTHONPYCACHEPREFIX=/tmp/meshpay_pycache python3 -m py_compile meshpay/offline/byzantine_nodes/*.py meshpay/offline/nodes/client.py meshpay/offline/nodes/authority.py examples/meshpay_benchmark.py scripts/run_meshpay_benchmark_matrix.py` — passed.
- `git diff --check` — passed.
- Matrix dry run with two clients, four authorities, seed 21, mesh, range 1000, no mobility, and `configs/byzantine_foundation.json` — one child command generated and `--byzantine-config` forwarded correctly.

## Evidence

- Package: `meshpay/offline/byzantine_nodes/`.
- Honest extension hooks: `meshpay/offline/nodes/client.py` and `meshpay/offline/nodes/authority.py`.
- Benchmark integration: `examples/meshpay_benchmark.py` and `scripts/run_meshpay_benchmark_matrix.py`.
- Example input: `configs/byzantine_foundation.json`.
- At Task 02 completion, metadata reported a foundation-only implementation. Task 03 has since refined this to `behavior_implementation.users = implemented` and `behavior_implementation.authorities = foundation_only`.
- No privileged emulation was run and no Byzantine security/performance result is claimed.

## Limitations and next action

- Task 02 remains the node/configuration foundation. Task 03 subsequently activated concrete Byzantine user actions; Byzantine authority profiles remain foundation-only until Task 04.
