# Task 03 — Implement Byzantine user behaviors

## Status

completed

## Checklist and result

- [x] **Implement all configured Byzantine user profiles.**
  - Result: `ByzantineClient.prepare_payment_attempts()` implements `double_spend`, `replay`, `invalid_signature`, `overspend`, `withhold_confirmation`, and `flood` while leaving `Client` as the default honest implementation.

- [x] **Create genuine same-sequence equivocation.**
  - Result: `double_spend` emits a normally signed logical payment plus a second correctly signed order with the same payer and sequence but a different order ID and recipient. An honest authority signs whichever arrives first and rejects the other as `conflicting_pending_transfer`.

- [x] **Implement exact replay with explicit semantics.**
  - Result: `replay` resends the byte-equivalent `TransferOrder`. An exact duplicate of the current pending order returns the cached authority response as `duplicate_order_idempotent`; after that sequence is finalized, the same object is rejected as `stale_sequence`.

- [x] **Implement attributable invalid objects.**
  - Result: `invalid_signature` changes only the sender-signature field. `overspend` creates a correctly signed order whose amount exceeds the local balance. Honest authority decisions now report `invalid_sender_signature`, `insufficient_balance`, `self_payment`, `stale_sequence`, `unknown_sender`, `non_positive_amount`, or `conflicting_pending_transfer` as applicable.

- [x] **Implement confirmation withholding.**
  - Result: the malicious payer follows the normal transfer and vote-verification path, then suppresses `ConfirmationOrder` creation only after a valid quorum is present. The event reason is `valid_quorum_observed_confirmation_suppressed`.

- [x] **Implement deterministic bounded flooding.**
  - Result: flood objects are exact replay payloads that still traverse the ordinary MeshPay encoder, batching, and DTN path. `rate_per_second * window_seconds` defines the requested budget; `max_messages` caps the total, `max_per_trigger` caps a single workload trigger, and hard safety caps prevent unbounded lists.

- [x] **Respect activation phases and probability.**
  - Result: `always`, `pre_attack`, `during_attack`, and `post_attack` are resolved from benchmark time. Profile activation and seeded probability determine whether a selected client deviates on each logical workload request.

- [x] **Add action and validation telemetry.**
  - Result: `payment.log` receives `byzantine_action_attempted`, `byzantine_action_accepted`, and `byzantine_action_rejected` with actor, role, behavior/action, order ID, sequence, phase, reason, authority, and outcome stage where applicable.

- [x] **Protect benchmark accounting.**
  - Result: exactly one object per workload request is marked as the logical `payment_created`. Extra equivocation, replay, and flood payloads contribute to network/application overhead but cannot inflate created, confirmed, or accepted payment identities.
  - Result: `collect_payment_metrics()` adds a separate `byzantine_actions` section with attempted/accepted/rejected totals and breakdowns by behavior, reason, and phase.

- [x] **Preserve routing semantics and honest defaults.**
  - Result: no DTN router examines Byzantine state or payment content. With no selected Byzantine users, the node factory still instantiates the unchanged `Client` class and the existing honest payment path is used.

## Verification

- `PYTHONPYCACHEPREFIX=/tmp/meshpay_pycache python3 -m pytest -q tests/test_byzantine_user_behaviors.py tests/test_byzantine_configuration.py tests/test_byzantine_node_foundation.py tests/test_byzantine_benchmark_metadata.py tests/test_payload_batching_and_weight_cache.py tests/test_authority_isolation.py tests/test_authority_isolation_matrix.py tests/test_authority_isolation_metrics.py tests/test_dtn_exchange_performance.py` — **43 passed**, 23 dependency deprecation warnings.
- `PYTHONPYCACHEPREFIX=/tmp/meshpay_pycache python3 -m py_compile meshpay/offline/byzantine_nodes/*.py meshpay/offline/nodes/client.py meshpay/offline/nodes/authority.py meshpay/cli/meshpay_cli.py meshpay/benchmark/payment_metrics.py examples/meshpay_benchmark.py scripts/run_meshpay_benchmark_matrix.py` — passed.
- Matrix dry run using `configs/byzantine_users_smoke.json`, two clients, four authorities, range 1000, mesh, no mobility, Epidemic, and seed 21 — one child command generated and the compact Byzantine configuration was forwarded.
- `git diff --check` — passed.
- A repository-wide `python3 -m pytest -q` cannot collect `tests/test_synthetic_attack_figures.py` because the pre-existing module `scripts.packet_loss.generate_dummy_attack_data` is absent. This is outside Task 03; the focused Byzantine and regression suite above passes.

## Evidence

- Behavior implementation: `meshpay/offline/byzantine_nodes/byzantine_client.py`.
- Honest rejection decisions: `meshpay/offline/nodes/authority.py`.
- Phase-aware injection and outcome logging: `meshpay/cli/meshpay_cli.py` and `examples/meshpay_benchmark.py`.
- Counters: `meshpay/benchmark/payment_metrics.py` under `byzantine_actions`.
- Focused behavioral evidence: `tests/test_byzantine_user_behaviors.py`.
- Reproducible smoke input: `configs/byzantine_users_smoke.json`.
- At Task 03 completion, authority behavior remained foundation-only. Task 04 subsequently changed `behavior_implementation.authorities` to `implemented`.

## Research interpretation

- The one-third threshold has no direct meaning for Byzantine **users**, because users contribute no authority voting weight.
- Increasing Byzantine-user fraction can still harm liveness by increasing invalid validation work, DTN replication, queue pressure, and bandwidth consumption. This must be measured in later emulations rather than inferred from unit tests.
- These tests show honest authorities reject or idempotently process the implemented malicious objects. They do not establish an empirical network-level safety or performance result.

## Limitations and next action

- No privileged Mininet-WiFi emulation was run in this task. Task 06 owns the transport-valid Byzantine-user smoke run and must inspect `benchmark_config.json`, `byzantine_metadata.json`, `payment.log`, `benchmark.json`, `network_raw.jsonl`, and router logs.
- A flood is currently a bounded exact-replay workload. A future profile parameter may add distinct invalid or valid flood objects if the experiment needs separate validation-cost and deduplication-cost treatments.
- The configuration currently assigns one profile per actor role; mixed user profiles and explicit collusion groups remain future matrix work.
- Task 04 subsequently implemented Byzantine authority deviations and the conflicting-certificate safety oracle.
