# AGENT.md — MeshPay research execution guide

Read `context/context.md` and `docs/README.md` before changing protocol, attack, benchmark, plot, or presentation code. This repository is a research prototype; maintain a visible boundary between implemented behavior, measured results, hypotheses, and future work.

## Current mission

MeshPay studies resilient offline payments over opportunistic wireless networks. The current research tracks cover quorum liveness under mobility/capacity/Byzantine faults, audited Wi-Fi 6 radio validation, and proposed scheduling. Keep each publication linked to its own model revision and raw evidence.

Current research tracks and publication assets are registered under `configs/studies/`. The former `context/byzantine/task.md` is absent in this checkout; follow the user-authorized task and current research guide. Do not equate unit-test success with measured validation.

## Current protocol and repository map

- `meshpay/payments/nodes/client.py`: honest client behavior and confirmation assembly.
- `meshpay/payments/nodes/authority.py`: honest transfer validation, authority voting, and confirmation application.
- `meshpay/payments/byzantine_nodes/`: implemented Byzantine client/authority profiles plus the conflicting-certificate safety oracle.
- `meshpay/payments/quorum.py`: authority vote verification and strict weighted quorum (`3 * signed_weight > 2 * total_weight`).
- `meshpay/payments/weighted_quorum.py`: run-scoped performance-weighted authority snapshots.
- `meshpay/dtn/`: payload-agnostic store-carry-forward routing and bundle storage.
- `examples/meshpay_benchmark.py`: privileged single-run benchmark entry point.
- `scripts/meshpay.py`: public research command interface; `meshpay/experiments/liveness/` and `meshpay/experiments/radio/` orchestrate studies.
- `meshpay/attacks/`: packet loss, authority isolation, and valid targeted payment load.
- `meshpay/experiments/benchmark/`: payment funnel, network metrics, and reports.
- `meshpay/analysis/`: radio, payment/network analysis and publication figures; `meshpay/network/wifi6/native/`: native radio sources and patches.
- `logs/benchmarks/`: raw run artifacts; `results/figures/`: derived presentation artifacts (PNG only; keep source tables and provenance).

The payment lifecycle is:

```text
TransferOrder
  -> authority receives and validates
  -> SignedTransferOrder returns to payer-hosting client
  -> client verifies votes and obtains strict weighted quorum
  -> ConfirmationOrder
  -> recipient acceptance
```

Confirmation and acceptance are different outcomes. Network/interface throughput is not confirmed payment throughput or application goodput.

## Byzantine model

### Threshold rule

The Byzantine fault bound applies to authority voting weight. If epoch total weight is `W_e`, Byzantine authority weight is `F_e`, and the threshold is `q_e`, the safety argument assumes `F_e < W_e/3` and strict quorum above `2W_e/3`.

Do not apply `W_e/3` to users. Users do not vote. A user population with more than one-third Byzantine users can create severe congestion or liveness failure, but cannot independently forge a valid authority certificate under the signature and quorum assumptions.

Crossing the authority-weight bound means the proof assumption is lost; it is not automatically an observed safety violation. To demonstrate a violation, preserve evidence for two conflicting, independently valid confirmations for the same payer and sequence.

### Actor profiles

Implement Byzantine behavior through explicit profiles/adapters under `meshpay/payments/byzantine_nodes/`. Keep the honest `Client` and `Authority` validation path intact; add only narrow overridable hooks to those classes when needed.

Authority profiles may include:

- `silent` or `selective_withhold`;
- `delay`;
- `equivocate` over conflicting transfers;
- `sign_invalid`;
- `stale_epoch`;
- `corrupt_vote`.

User profiles may include:

- `double_spend`/equivocation;
- `replay`;
- `invalid_signature`;
- `overspend`;
- `withhold_confirmation`;
- `flood`.

All choices must be deterministic from the seed. Every attempted Byzantine action must log actor, role, behavior, order/target, phase, result, and rejection reason. Never disable verification just to make an attack appear successful.

## Network attack targeting

Attack targeting and Byzantine behavior are separate dimensions:

- `honest-only`: targets must all be honest;
- `byzantine-only`: targets must all be Byzantine;
- `mixed`: deterministic documented mixture.

Fail a run if the requested target composition is impossible. Never silently fall back to a different actor class.

For targeted load, distinguish the load-generating actors from the destination actors. For authority isolation, record actual isolated/reachable honest and Byzantine weight. For packet loss, record target role and actor class per node.

## Experiment discipline

Before any Byzantine attack matrix:

1. Run focused unit tests.
2. Run a no-attack honest preflight with non-zero authority receipt and confirmations.
3. Run one seeded Byzantine smoke case and verify behavior/rejection events.
4. Verify attack installation, target composition, cleanup, and post-attack connectivity.
5. Only then run the full matched matrix.

Use one seed for development and five independent seeds for final evidence. Use configuration fingerprints and separate output roots. Do not mix rates or overwrite aggregate summaries.

For every run inspect:

- `benchmark_config.json`;
- `benchmark.json` and `benchmark.csv`;
- `payment.log`;
- `network_raw.jsonl`;
- `attack_metadata.json`;
- Byzantine actor assignment and behavior logs;
- relevant router logs.

A process exit code, plot, or packet count does not prove a valid experiment. Require a matched transport-valid baseline. Report missing, censored, failed, and invalid runs.

## Required metrics

Keep these categories separate:

- `payments_created`, `payments_confirmed`, and `payments_accepted`;
- created, confirmed, and accepted TPS;
- time to quorum and time to acceptance;
- payment-funnel stages and before/during/after/settle cohorts;
- attempted/accepted/rejected Byzantine actions by reason;
- conflicting orders, conflicting votes, candidate confirmations, and valid conflicting confirmations;
- reachable honest, Byzantine, and total authority weight;
- application goodput, routing-control bytes, learning bytes, and interface bytes;
- backlog, queue pressure, drops, recovery time, and tail completed throughput.

Safety and liveness are separate. Zero confirmation is a liveness symptom, not proof of a safety failure. High traffic is not payment progress.

## Plot and slide rules

- Generate figures only from raw, configuration-matched artifacts.
- Show seed replicates or uncertainty intervals for final comparisons.
- Preserve raw measurements; document visualization-only smoothing.
- Never relabel authority isolation as Byzantine behavior.
- Annotate the one-third line as the Byzantine **authority-weight assumption**, not a user threshold.
- Distinguish “bound exceeded” from “conflicting valid certificates observed.”
- Keep classical DTN routing payload-agnostic. MeshPay-specific prioritisation belongs in an application adapter or scheduling policy explicitly scoped for that experiment.
- Mark synthetic/dummy figures and hypotheses clearly.

The standalone Byzantine presentation section is `context/byzantine_actors.tex`. It can be included from the main Beamer source after the system/security model and before measured Byzantine results.

## Coding conventions

- Use Python 3 with `from __future__ import annotations` in new modules.
- Use `safe_node_cmd()` for Mininet node commands and `iptables -w` for iptables operations.
- Preserve existing user changes and historical logs; never reset or broadly clean the repository.
- Add explicit configuration fields rather than hidden environment behavior.
- Validate inputs and serialize resolved assignments into run configuration.
- Keep behavior selection, actor assignment, metrics, and attack targeting in separable modules with focused tests.
- Existing honest behavior must remain the default.

## Result record

Record task scope, verification, evidence, and limitations alongside the relevant study or under `docs/reproducibility/`. Historical Byzantine task records, when present, retain their original identities. A result record contains:

```markdown
# Task NN — title

## Status
pending | in_progress | completed | blocked | failed

## Scope completed
- Concrete files and behavior.

## Verification
- Exact commands and outcomes.

## Evidence
- Configurations, run directories, artifacts, figures, and measured facts.

## Limitations and next action
- Missing evidence, deviations, invalid runs, or dependency for the next task.
```

No task is complete until its record contains concrete verification. Emulation tasks remain pending when root/Mininet execution is unavailable.
