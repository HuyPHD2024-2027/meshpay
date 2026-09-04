# Task 04 — Implement Byzantine authority behaviors and safety oracle

## Status

completed

## Checklist and result

- [x] **Implement omission behaviors.**
  - Result: `silent` suppresses every otherwise-valid response. `selective_withhold` suppresses only configured sender/recipient sets. Both record the malicious decision but emit no forged `SignedTransferOrder`.

- [x] **Implement deterministic delay.**
  - Result: `delay` waits for the configured `delay_seconds` only when its activation phase and stable per-order probability match.

- [x] **Implement authority equivocation.**
  - Result: an equivocating authority may sign a second otherwise-valid order only when it conflicts on the same payer and sequence. Honest `Authority` instances retain the original conflict rejection.

- [x] **Implement invalid and stale votes.**
  - Result: `sign_invalid` changes only the authority signature. `stale_epoch` decrements only the vote epoch. `corrupt_vote` deterministically changes one configured field: authority identity, weight, total weight, or committee digest, then signs the mutated vote fields where applicable.

- [x] **Preserve honest validation.**
  - Result: transfer signature, balance, amount, sender, and sequence checks remain in `Authority`. A narrow `_allow_conflicting_pending()` hook defaults to false; only the explicit Byzantine subclass can override it.

- [x] **Record client vote decisions.**
  - Result: `Client` records accepted vote collection and rejection reasons including invalid authority vote, stale/unknown epoch, mixed epochs, duplicate authority, unknown/finalized order, sender mismatch, and sequence mismatch.

- [x] **Prevent duplicate weight inflation.**
  - Result: duplicate votes from one authority are rejected before replacement and remain one dictionary entry. The safety oracle also keys votes by authority before summing weight.

- [x] **Add the safety oracle.**
  - Result: `ByzantineSafetyOracle` groups evidence by `(payer, sequence, epoch)`, records all conflicting order IDs, valid/invalid votes, honest/Byzantine signed weight per order, candidate confirmations, and protocol-valid confirmations.

- [x] **Separate assumption loss from observed violation.**
  - Result: `assumption_holds` evaluates strict `F_e < W_e/3`. `safety_violation_observed` becomes true only when two different order IDs for one key both have independently valid strict-quorum confirmations.

- [x] **Record dynamic weight and reachability evidence.**
  - Result: oracle timeline rows include epoch, total, Byzantine, honest, signed Byzantine/honest, and reachable Byzantine/honest weight. Reachable fields are null unless measured authority-isolation samples are supplied; `BenchmarkAttack` now forwards those samples.

- [x] **Persist benchmark evidence.**
  - Result: `benchmark.json` embeds `byzantine_safety`, and each run writes a dedicated `byzantine_safety.json`. Authority attempt/outcome events remain in `payment.log` and aggregate by role, behavior, reason, and phase.

## Verification

- `PYTHONPYCACHEPREFIX=/tmp/meshpay_pycache python3 -m pytest -q tests/test_byzantine_authority_behaviors.py tests/test_byzantine_user_behaviors.py tests/test_byzantine_configuration.py tests/test_byzantine_node_foundation.py tests/test_byzantine_benchmark_metadata.py tests/test_payload_batching_and_weight_cache.py tests/test_authority_isolation.py tests/test_authority_isolation_matrix.py tests/test_authority_isolation_metrics.py tests/test_dtn_exchange_performance.py` — **57 passed**, 23 dependency deprecation warnings.
- Focused authority suite covers silence, selective withholding, phase-aware delay, equivocation, six invalid/stale vote variants, duplicate votes, below-bound safety, above-bound concrete violation, weight timeline separation, and runtime rejection events.
- `PYTHONPYCACHEPREFIX=/tmp/meshpay_pycache python3 -m py_compile meshpay/offline/byzantine_nodes/*.py meshpay/offline/nodes/client.py meshpay/offline/nodes/authority.py meshpay/cli/meshpay_cli.py meshpay/benchmark/payment_metrics.py attacks/controller.py examples/meshpay_benchmark.py scripts/run_meshpay_benchmark_matrix.py` — passed.
- `python3 -m json.tool configs/byzantine_authorities_smoke.json` — passed.
- Matrix dry run with two clients, four authorities, range 1000, mesh, no mobility, Epidemic, seed 21, and `configs/byzantine_authorities_smoke.json` — one child command generated and the compact configuration was forwarded.
- `git diff --check` — passed.
- The repository-wide suite still cannot collect `tests/test_synthetic_attack_figures.py` because the pre-existing module `scripts.packet_loss.generate_dummy_attack_data` is absent; the Task 04 and relevant regression suites pass.

## Evidence

- Authority behaviors: `meshpay/offline/byzantine_nodes/byzantine_authority.py`.
- Safety oracle: `meshpay/offline/byzantine_nodes/safety_oracle.py`.
- Honest vote validation telemetry: `meshpay/offline/nodes/client.py`.
- Honest conflict hook and confirmation epoch validation: `meshpay/offline/nodes/authority.py`.
- Runtime propagation and client outcomes: `meshpay/cli/meshpay_cli.py`.
- Reachability integration: `attacks/controller.py`.
- Benchmark artifact: `examples/meshpay_benchmark.py` writes `byzantine_safety.json`.
- Reproducible smoke input: `configs/byzantine_authorities_smoke.json`.
- Tests: `tests/test_byzantine_authority_behaviors.py`.

## Research interpretation

- In the equal-weight four-authority test, one Byzantine authority has 25% weight. One three-vote strict quorum is valid, but a second conflicting quorum cannot be formed without a correct authority equivocating; no safety violation is observed.
- With two Byzantine authorities (50% weight), the assumption is false. Scripted collusion plus a different correct signer for each branch creates two protocol-valid three-vote confirmations, and the oracle reports a concrete violation.
- These are deterministic protocol-level tests using development signatures. They are not Mininet-WiFi performance measurements and do not establish attack frequency in a real deployment.

## Limitations and next action

- No privileged emulation was run. Task 06 must validate transport, action traces, safety artifacts, and liveness under a real smoke run before scientific claims.
- `stale_epoch` now rejects votes older than the runtime's current epoch. This is conservative and may reduce liveness for transfers delayed across an epoch rollover; cross-epoch carry-over would require an explicit checkpoint rule.
- One profile is assigned per role in the current configuration. Multiple simultaneous authority profiles and target-class composition belong to Task 05.
- Task 05 is next: actor-aware attack targeting, matrix construction, fingerprints, and Byzantine-aware metrics.
