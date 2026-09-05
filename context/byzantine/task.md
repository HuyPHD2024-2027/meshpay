# Byzantine actor and adversarial-network execution plan

This plan introduces Byzantine authorities and users without weakening honest validation, evaluates internal Byzantine behavior separately from external network attacks, and regenerates figures only after validated emulations. Execute tasks in order. Each task writes the matching record under `context/byzantine/result/`.

## Task 01 — Consolidate research context and evidence boundaries

### Purpose

Establish one authoritative description of the implemented prototype, source literature, threat model, threshold semantics, research questions, artifacts, and evidence limitations.

### Changes

- Create `context/context.md`.
- Replace stale instructions in `AGENT.md` with the current weighted-quorum, attack, benchmark, and Byzantine-workflow description.
- Create `context/byzantine_actors.tex` as a standalone Beamer section.

### Verification

- Confirm every referenced source PDF exists and is readable.
- Cross-check protocol names and quorum formula against repository code.
- Confirm the document says that $W_e/3$ concerns Byzantine authority weight, not Byzantine users.
- Confirm existing isolation-only figures are not called Byzantine experiments.

### Result

Write `context/byzantine/result/01-research-context.md` with inspected sources, changed files, semantic corrections, and unresolved slide-source integration.

## Task 02 — Create Byzantine user and authority node foundations

### Purpose

Create explicit Byzantine node types around the existing honest `Client` and `Authority` implementations, then add the configuration and deterministic assignment needed to instantiate them reproducibly. This foundation comes before implementing the full behavior catalogue.

### Checklist

- [x] Inspect the current honest node implementations in `meshpay/offline/nodes/client.py` and `meshpay/offline/nodes/authority.py`.
- [x] Confirm `meshpay/offline/byzantine_nodes/` exists and record its initial empty state.
- [x] Add `meshpay/offline/byzantine_nodes/__init__.py`.
- [x] Add a shared behavior/profile definition in `meshpay/offline/byzantine_nodes/byzantine_profiles.py`.
- [x] Add `ByzantineClient` in `meshpay/offline/byzantine_nodes/byzantine_client.py`, extending the honest `Client` without duplicating its validation/state logic.
- [x] Add `ByzantineAuthority` in `meshpay/offline/byzantine_nodes/byzantine_authority.py`, extending the honest `Authority` without weakening honest verification.
- [x] Add narrow extension hooks to `meshpay/offline/nodes/client.py` for post-creation processing and confirmation withholding.
- [x] Add narrow extension hooks to `meshpay/offline/nodes/authority.py` for response withholding and post-signing processing.
- [x] Keep `Client` and `Authority` honest by default and backward-compatible with existing constructors and tests.
- [x] Define actor role, behavior profile, activation phase, probability/rate parameters, and stable per-actor seeds.
- [x] Add deterministic actor selection by explicit names, count, or fraction.
- [x] Resolve Byzantine authority assignments against the actual epoch weight snapshot; record count and weight fraction separately.
- [x] Add one compact benchmark/matrix option, `--byzantine-config`, for Byzantine selection, behavior profiles, activation, and seed.
- [x] Serialize resolved assignments, profile parameters, per-actor seeds, epoch, committee digest, and weights into `benchmark_config.json` and `byzantine_metadata.json`.
- [x] Reject impossible or contradictory configurations before Mininet-WiFi starts.
- [x] Add focused tests for construction, honest-default compatibility, deterministic selection, weighted authority assignment, node factory behavior, and metadata serialization.

### Required test cases

- [x] Fixed seeds produce identical actor assignments, per-actor seeds, and profile state.
- [x] Honest and Byzantine partitions do not overlap and cover the intended actor population.
- [x] Explicit actor names are respected exactly.
- [x] Requested Byzantine authority fraction is resolved and reported using voting weight, not only actor count.
- [x] Empty/default, overfull, unknown, and impossible actor selections have explicit handling and errors.
- [x] With zero Byzantine actors, the node factory selects existing honest classes and emits explicit zero-valued Byzantine metadata.

### Impact

All later behavior and attack work receives concrete, auditable node types. The honest classes remain the protocol reference implementation, while Byzantine subclasses control only explicitly selected deviations.

### Result

Update `context/byzantine/result/02-byzantine-configuration.md` after every checklist item. Tick an item only when its code or test evidence is recorded there.

## Task 03 — Implement Byzantine user behaviors

### Purpose

Test whether malicious clients can violate protocol validation or degrade liveness as their population grows.

### Changes

- [x] Implement explicit user profiles: `double_spend`, `replay`, `invalid_signature`, `overspend`, `withhold_confirmation`, and `flood`.
- [x] Preserve honest `Client` as the default and reuse the normal encoder/DTN injection path.
- [x] For equivocation, create conflicting transfers with the same payer and sequence but different recipient/order content.
- [x] For replay, resend exact prior objects and distinguish pending idempotence from finalized/stale rejection.
- [x] For invalid traffic, mutate one field at a time so the rejection reason is attributable.
- [x] Emit deterministic `byzantine_action_attempted`, `byzantine_action_accepted`, and `byzantine_action_rejected` events with actor, profile, order ID, sequence, phase, and reason.
- [x] Keep extra malicious attempts out of the logical `payment_created`, confirmation, and acceptance denominators.

### Tests

- [x] Zero selected Byzantine users still instantiate the unchanged honest `Client` class.
- [x] Invalid signatures, overspending, self-payment, stale sequence, finalized replay, and conflicts are rejected by honest authorities with explicit reasons.
- [x] A duplicate of the current pending order is idempotent and does not create a second payment or confirmation identity.
- [x] Extra replay/flood actions do not inflate logical payment counts.
- [x] Flood rate, total budget, per-trigger cap, probability sequence, and activation phase are deterministic and bounded by configuration.

### Research hypotheses

- Crossing one third Byzantine users has no direct quorum-safety meaning.
- Increasing Byzantine-user fraction can reduce liveness through offered load, validation cost, queues, and DTN replication.
- No valid conflicting confirmation should form while Byzantine authority weight remains within the safety assumption.

### Result

Write `context/byzantine/result/03-byzantine-users.md` with behavior traces, rejection evidence, compatibility tests, and remaining emulation work.

## Task 04 — Implement Byzantine authority behaviors and safety oracle

### Purpose

Evaluate omission, equivocation, invalid signing, and stale-state behavior as Byzantine authority weight approaches and crosses $W_e/3$.

### Changes

- [x] Implement authority profiles: `silent`, `selective_withhold`, `delay`, `equivocate`, `sign_invalid`, `stale_epoch`, and `corrupt_vote`.
- [x] Keep honest authority validation unchanged and place all deviations in `ByzantineAuthority` hooks.
- [x] Make activation, probability, collusion-group labels, and conflicting-order choice deterministic.
- [x] Record every attempted Byzantine vote action and whether the payer-hosting client accepts or rejects the returned vote.
- [x] Add a safety oracle keyed by `(payer, sequence, epoch)` that records conflicting orders, signed weight for each conflict, candidate confirmations, and cryptographically/protocol-valid confirmations.
- [x] Detect and report two conflicting valid confirmations as a safety violation without terminating execution.
- [x] Record time-varying Byzantine, honest, reachable, and signed voting weight; leave reachability null unless a measured isolation sample is supplied.

### Tests

- [x] Silent/withholding authorities affect liveness but emit no forged vote.
- [x] Bad signatures, wrong weights, wrong total weights, wrong committee digests, forged authority identities, and stale epochs are rejected.
- [x] Below-bound equivocation cannot produce two strict quorums when correct authorities do not equivocate.
- [x] Above-bound scripted collusion is tested as a loss-of-assumption scenario and separately reports whether a concrete violation is observed.
- [x] Duplicate votes never add weight twice at the client or safety oracle.

### Impact

The implementation can separate “the theoretical assumption is exceeded” from “a concrete safety violation occurred.”

### Result

Write `context/byzantine/result/04-byzantine-authorities.md` with weight traces, safety-oracle cases, validation results, and limitations of prototype signatures.

## Task 05 — Add actor-aware attack targeting, matrix generation, and metrics

### Purpose

Cross internal Byzantine behavior with packet loss, authority isolation, and targeted load under honest-only, Byzantine-only, and mixed targeting.

### Changes

- [x] Extend attack selection with `target-composition={honest,byzantine,mixed}` and optional target role `{user,authority,both}`.
- [x] Record target actor class and role per target.
- [x] For mixed targeting, define and record the requested/realized composition.
- [x] For targeted load, separately configure load sources and destination authorities.
- [x] For authority isolation, report isolated/reachable honest and Byzantine voting weight.
- [x] Extend run fingerprints with Byzantine assignments, behaviors, activation phases, and target composition.
- [x] Extend reports with rejection counters, safety-oracle outcomes, actor-class traffic, and the complete payment funnel.
- [x] Update matrix resume/config-match checks so incompatible runs cannot be reused.

### Tests

- [x] Target sets match the requested class and are deterministic.
- [x] Impossible Byzantine-only/honest-only selection fails before Mininet starts.
- [x] Fingerprints change for any Byzantine or target-composition change.
- [x] Metrics keep attempts, confirmations, acceptance, network bytes, and malicious bytes separate.

### Primary matrix design

Use staged studies rather than one unmanageable full factorial:

1. **User-scaling study:** no external attack; Byzantine-user fractions `0, 0.10, 0.25, 0.34, 0.50, 0.75`; fixed honest authority committee.
2. **Authority-threshold study:** Byzantine authority weight `0`, below one third, closest representable below one third, first representable at/above one third, and approximately one half; run omission and equivocation separately.
3. **Interaction study:** choose one below-bound authority regime and one fixed Byzantine-user regime, then cross three network attacks with honest-only, Byzantine-only, and mixed target composition.

Each study includes the three classical routers. Learning routers are added only after their own baseline task is complete.

### Result

Write `context/byzantine/result/05-attack-matrix-and-metrics.md` with resolved dry-run matrices, fingerprints, metric schema, and expected run counts.

## Task 06 — Validate honest baseline and Byzantine smoke emulations

### Purpose

Prove transport, protocol events, Byzantine behavior, and attack cleanup before spending time on the final matrix.

### Steps

1. [x] Run focused unit/integration tests without root.
2. [x] Run a matched no-attack honest preflight.
3. [x] Require authority delivery, authority signing, signed-return delivery, `payments_confirmed > 0`, and attack-free metadata.
4. [x] Run one Byzantine-user replay/equivocation smoke case.
5. [x] Run one below-bound Byzantine-authority omission case.
6. [x] Run one above-bound scripted equivocation case for the safety oracle.
7. [x] Run one attack-target-composition smoke case and verify installation, counters, cleanup, and post-attack connectivity.
8. [x] Calibrate offered rate/settle time so the honest baseline is not already overloaded.

### Pass criteria

- [x] Every selected behavior appears in logs and has the expected accepted/rejected outcome.
- [x] No attack result is interpreted when the matched honest baseline has zero confirmation.
- [x] Payment confirmation and recipient acceptance remain separate.
- [x] Clean process exit is not sufficient; all raw artifacts were inspected.

### Result

Write `context/byzantine/result/06-preflight-and-smoke.md` with exact commands, run roots, configurations, funnel counts, validity decisions, and any blocked root-required execution.

## Task 07 — Run final emulation studies and statistical analysis

### Purpose

Answer the research questions with configuration-matched, replicated evidence.

### Preparation

- [x] Generate deterministic user-scaling, authority-threshold, and attack-interaction configurations.
- [x] Add seed-level coverage validation, invalid-run reporting, and 95% confidence-interval analysis.
- [x] Validate the planned manifest count: 375 runs across five seeds and three classical routers.

### Execution

- Use five independent seeds for each final condition.
- Store each study and offered rate under separate output roots.
- Preserve raw logs and do not replace failed/negative runs silently.
- Validate expected router/seed/condition coverage before analysis.
- Compute seed-level summaries and 95% confidence intervals; seeds are replicates, not individual payments.
- Analyse before/during/after/settle cohorts and post-restoration payments.

### Required conclusions

- Byzantine-user scaling: separate security rejection from load-driven liveness degradation.
- Authority threshold: report actual Byzantine weight over time, proof-assumption status, and observed safety-oracle outcome.
- Attack interaction: compare honest-only, Byzantine-only, and mixed targets for each attack.
- Localise failure to a payment-funnel stage instead of attributing every zero-confirmation run to quorum.

### Result

Write `context/byzantine/result/07-final-emulation.md` with the complete coverage table, invalid/missing runs, statistical methods, results, and raw artifact paths.

## Task 08 — Regenerate figures and integrate the Beamer/paper narrative

### Purpose

Replace hypothetical or isolation-only Byzantine claims with traceable measured evidence and clearly explain actor design.

### Figures

- Byzantine-user fraction versus confirmation, acceptance, latency, backlog, and overhead.
- Byzantine authority weight versus safety/liveness, with threshold annotations.
- Byzantine action/rejection breakdown.
- Attack-by-target-composition panels for packet loss, authority isolation, and targeted load.
- Phase timelines, payment funnels, actor-class traffic, recovery, and coverage/validity tables.

### Slide changes

- Insert `context/byzantine_actors.tex` into the main deck.
- Show what each actor can do, how behavior is activated, and how validation observes it.
- Explain that one third of users is not the authority-weight threshold.
- Rename existing isolation-only Byzantine captions.
- Mark future/design slides separately from measured-result slides.
- Replace any unsupported numeric statement with a raw-artifact-backed value or an explicit hypothesis.

### Verification

- Every plotted point maps to a raw run and fingerprint.
- Figure tables list all expected seeds and invalid/missing conditions.
- LaTeX compiles without missing assets, overfull critical content, or captions outside figure/table environments.
- Confirmed and accepted payment metrics remain separate throughout the deck.

### Result

Write `context/byzantine/result/08-figures-and-slides.md` with plot commands, output paths, source run mapping, LaTeX build result, and remaining publication caveats.
