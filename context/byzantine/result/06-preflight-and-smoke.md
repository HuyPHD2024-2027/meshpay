# Task 06 — Validate honest baseline and Byzantine smoke emulations

## Status

**Complete.** Five root-required Mininet-WiFi smoke runs were completed with
IEEE 802.11s mesh, range 1000, disabled mobility, seed 21, and retained debug
logs. These are validation runs, not replicated final-study results.

## Verification gate

- [x] Focused Byzantine, target-selection, authority-isolation, transport, and
  batching suite: **61 passed** (23 third-party deprecation warnings only).
- [x] The honest preflight has non-zero authority delivery, signing,
  signed-return delivery, and confirmation. Therefore the following smoke
  runs are transport-valid enough to interpret at the behavior level.
- [x] Each run contains `benchmark_config.json`, `byzantine_metadata.json`,
  `byzantine_safety.json`, `payment.log`, `network_raw.jsonl`, and
  `benchmark.json`; the attack run additionally contains `attack_metadata.json`.

## Measured payment results

| Run | Created | Confirmed | Accepted | Confirmation rate | Acceptance rate | Validity |
|---|---:|---:|---:|---:|---:|---|
| Honest preflight | 120 | 114 | 88 | 95.00% | 73.33% | valid baseline |
| Byzantine user replay | 120 | 119 | 96 | 99.17% | 80.00% | valid behavior smoke |
| Below-bound silent authority | 120 | 119 | 96 | 99.17% | 80.00% | valid omission smoke |
| Above-bound equivocation | 60 | 60 | 50 | 100.00% | 83.33% | valid behavior/oracle smoke |
| 30% packet loss, mixed targets | 60 | 60 | 50 | 100.00% | 83.33% | valid attack installation/cleanup smoke |

Confirmation and recipient acceptance remain separate. The 30 s settle period
was not sufficient to accept every confirmed payment, so acceptance must not
be interpreted as equal to confirmation.

## Payment funnel evidence

The funnel is `created → delivered to at least one authority → signed by at
least one authority → signed return delivered to sender → confirmed → accepted`.

| Run | Funnel counts |
|---|---|
| Honest | 120 → 120 → 120 → 120 → 114 → 88 |
| Replay | 120 → 120 → 120 → 120 → 119 → 96 |
| Silent authority | 120 → 120 → 120 → 120 → 119 → 96 |
| Above bound | 60 → 71 → 71 → 60 → 60 → 50 |
| Mixed packet loss | 60 → 60 → 60 → 60 → 60 → 50 |

The `71` values in the above-bound run include 11 deliberately conflicting
transfer orders in addition to the 60 logical benchmark payments. They are
Byzantine overhead, not denominator inflation.

## Byzantine-user replay smoke

- [x] Resolved actor: `sta1` (1/6 users; 16.7%).
- [x] Profile: replay, one extra exact replay per trigger.
- [x] `payment.log` records 20 attempts and 80 accepted validation outcomes,
  all with the expected `duplicate_order_idempotent` reason.
- [x] Byzantine authority weight is zero; the safety assumption holds and no
  conflicting valid confirmation was observed.

Result: exact replays exercise message-handling overhead without producing a
second valid payment or weakening certificate safety.

## Below-bound silent-authority smoke

- [x] Resolved Byzantine authority: `auth4`, initially 250,000/1,000,000
  weight units (25%).
- [x] Profile: always-active `silent` authority.
- [x] The run records 115 suppression attempts/outcomes; no forged vote was
  emitted. The three honest authorities supplied the strict quorum.
- [x] At final epoch 1, the silent authority had 100,000/1,000,000 weight
  units and 900,000 honest signed weight; the safety assumption held and no
  conflicting valid confirmation was observed.

Result: omission below the authority-weight bound reduced available signing
capacity but did not stop confirmations in this fully connected smoke setup.

## Above-bound double-spend/equivocation smoke

- [x] Resolved Byzantine user: `sta1`; Byzantine authorities: `auth2` and
  `auth4`, together 500,000/1,000,000 weight units (50%).
- [x] User double-spend behavior produced 11 conflicting-recipient attempts.
  Correct authorities rejected 22 conflict deliveries with
  `conflicting_pending_transfer`.
- [x] Byzantine authorities recorded 22 equivocation attempts and 22 emitted
  conflicting votes.
- [x] `byzantine_safety.json` reports `assumption_holds=false` and
  `safety_violation_observed=false`.

Result: crossing $W_e/3$ correctly removes the proof assumption, but this
specific run did **not** form two conflicting protocol-valid confirmations.
The payer-side client holds only its locally pending primary order, so the
conflicting branch is not collected into a second payer certificate. This is
a prototype limitation of the runtime smoke harness, not evidence that safety
continues above the bound.

## Mixed packet-loss smoke

- [x] Requested/realized target composition: one Byzantine and one honest
  authority.
- [x] Resolved targets: Byzantine `auth4` and honest `auth2`.
- [x] 30% loss rules: 4/4 rules installed successfully.
- [x] Observed during attack: 560 dropped packets and 234,444 dropped bytes.
- [x] Cleanup removed all four rules; zero rules remained afterward.
- [x] The during-attack cohort had 30 created and 30 eventually confirmed
  payments; post-restoration first confirmation occurred after 3.94 s.

Result: actor-aware mixed targeting, packet-loss counters, and cleanup all
worked. At this low offered rate and full mesh range, the attack did not drive
confirmation below 100%; it is an attack-mechanism smoke test, not a measured
resilience comparison.

## Raw evidence

- [Honest preflight](/home/huydq/PHD2024-2027/meshpay/logs/benchmarks/byzantine_task06/01_honest_preflight/benchmark.json)
- [Replay smoke](/home/huydq/PHD2024-2027/meshpay/logs/benchmarks/byzantine_task06/02_user_replay/benchmark.json)
- [Silent-authority smoke](/home/huydq/PHD2024-2027/meshpay/logs/benchmarks/byzantine_task06/03_authority_silent_below_bound/benchmark.json)
- [Above-bound oracle smoke](/home/huydq/PHD2024-2027/meshpay/logs/benchmarks/byzantine_task06/04_equivocation_above_bound/byzantine_safety.json)
- [Mixed packet-loss metadata](/home/huydq/PHD2024-2027/meshpay/logs/benchmarks/byzantine_task06/05_packetloss_mixed_targets/attack_metadata.json)

## Next task

Task 07 runs the staged, five-seed matrix. It must preserve these raw runs,
calibrate an offered rate that differentiates target compositions without
overloading the honest baseline, and keep failed/negative conditions visible.
