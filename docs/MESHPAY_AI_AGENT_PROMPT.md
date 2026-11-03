# AI Agent Implementation Prompt — MeshPay Conditional-Liveness Emulation

**Copy the entire prompt below into a repository-connected coding agent.** This is a request to implement and evaluate the experiments, not just describe them. The scientific protocol is provided separately as `MESHPAY_CONDITIONAL_LIVENESS_EVALUATION.md`; place both files in the repository's `docs/` directory before starting.

---

## Role and objective

Act as a senior distributed-systems researcher, Python engineer, and wireless/DTN emulation engineer. You have access to the MeshPay repository at `https://github.com/HuyPHD2024-2027/meshpay` (previously linked as `smart-pay`). Your job is to deliver a **reproducible, testable experimental framework** for the paper's main question:

> When can a signed payment order obtain a weighted quorum certificate in a Byzantine time-varying network despite short intermittent contacts and message-selective Byzantine relays?

Implement experiments **E0–E4 only** in `docs/MESHPAY_CONDITIONAL_LIVENESS_EVALUATION.md`. **Do not implement or run an authority-state, missing-funding, or predecessor-evidence delay experiment.** Keep ordinary payment validation and pre-funded account-state checks functioning as an unchanged control. **Your first implementation task MUST be a behavior-preserving refactor and validation of the existing benchmark framework; do not add attacks or collect publication figures before passing that gate.**

## Mandatory reading and fact-checking before code changes

1. Read `AGENT.md`, `README.md`, `SKILL.md`, `docs/dtn_routing_protocols.md`, `docs/meshpay-formal-verification-emulation-plan.md`, `attacks/README.md`, and this evaluation protocol.
2. Inspect `examples/meshpay_benchmark.py`, `scripts/run_meshpay_benchmark_matrix.py`, `attacks/{controller,authority_isolation,packet_loss,targeted_load}.py`, `dtn/{router,bundle,store,epidemic,spray_and_wait,prophet}.py`, `meshpay/benchmark/{config,metrics,payment_metrics,network_metrics,report,traffic}.py`, and `tests/`.
3. Verify the actual implementation branch/commit, parameter flags, routing behavior, IEEE 802.11s configuration, SSID count, radio-range treatment, mobility generation, link impairments, epoch weights, and emitted event schemas. Do not assume that a prose manuscript description is already implemented.
4. Identify and document differences between the manuscript's described baseline (1000 × 1000 m², heterogeneous 20–30 m ranges, multiple co-channel SSIDs, log-normal shadowing, wmediumd, asymmetric links) and the implementation. The inspected main branch previously used a single SSID and a common station `node_range`; re-check this against the current checkout.
5. Inventory tests and run the existing non-root test suite. Record baseline results, repository SHA, Python/OS versions, dependencies, and working tree status. Do not discard user changes.
6. Produce `docs/experiment_implementation_audit.md`: existing features vs missing features, risks, architecture/refactor proposal, and exact test commands. Label every claim **verified**, **planned**, or **unsupported**.

**Scope constraint:** E0 (calibration) and E1–E4 (mobility, Byzantine relays, selective message suppression, and interaction) are the entire evaluation. Do **not** add an E5 authority-state experiment, evidence-delay fault injector, or a missing-predecessor scenario. Ordinary account evidence is prepared before the measured workload; report its normal validity as a control, not as a separate causal factor.

**Scientific constraints:** Preserve payment semantics, payer/authority signature checks, persistent payer–sequence binding, correct-authority non-equivocation, quorum certificate signer uniqueness, and epoch-specific weights. A relay's ability to suppress packets must NOT give it authority voting rights. Never claim emulation proves safety. Emulation validates behavior for observed traces; formal safety needs separate assumptions/proofs.

## Work order: strict stage gates

### Gate 0 — Audit and baseline reproducibility

- Record the current `pytest` baseline and a minimal unmodified Mininet-WiFi smoke run, where the environment supports it.
- Preserve a baseline run's `benchmark_config.json`, `payment.log`, metrics JSON, manifest, and any attack metadata. Explicitly record if an executable smoke run cannot be performed (missing root, Mininet-WiFi, kernel module, or dependencies).
- Calibrate topology **before** studying Byzantine effects. A uniform 60-node deployment in 1000 × 1000 m² with ~25 m range is likely too sparse for meaningful payment certification. Keep the stated large-area scenario only as a dedicated sparse-network stress case; add a reproducible connected/temporally connected reference topology (clustered region or denser bounded area).
- Establish a low offered load where the benign baseline achieves useful certificate completions. Otherwise the Byzantine experiment is not identifiable.

**Gate 0 passes only when:** baseline is documented; tests are known; topology and offered-load sanity checks have been recorded; no guessed performance results are used.

### Gate 1 — Refactor FIRST, without changing externally observed behavior

Refactor incrementally, preserving current CLI flags, output paths, JSON keys, event names, and routing decisions wherever possible. Avoid a massive rewrite. Use the following separation of concerns, adapting filenames to the real repository:

- **Typed configuration and validation**: separate matrix/sweep configuration from a single-run normalized experiment config. One canonical source for ranges, speeds, epochs, attacks, TTL, timing windows, and topology settings. Reject invalid combinations clearly.
- **Scenario construction**: move node placement, mobility, mesh/SSID setup, radio/channel/wmediumd configuration, and seeded contact scenario construction out of the monolithic benchmark entry point. Explicitly separate user, authority, and relay roles; an ordinary user may serve as a relay. Keep backward-compatible defaults.
- **Routing and contact transport**: keep each routing algorithm's existing selection policy intact. Add a small common interface for exchanging/observing bundles, not a new routing algorithm. Distinguish contact observation, forwarding intent, attempted delivery, confirmed delivery, and application acceptance.
- **Attack controller**: extract attack lifecycle (`pre`, `during`, `post`, `drain`), policy interface, target selection, scheduling, restoration, and validation. Keep legacy packet-loss/authority-isolation modes working.
- **Metrics and event tracing**: use a common validated append-only JSONL event schema. Separate collection, aggregation, correctness validation, censoring, and plotting. Never mix plot-generation logic into measurement generation.
- **Runner**: make every run a self-contained, immutable configuration with a reproducible manifest, independent output directory, seed, matched baseline ID, and explicit success/failed/invalid status.

Write tests **before or alongside** each extraction. Compare old vs refactored runs using the same deterministic fixtures and seeds. Normalize volatile timestamps and paths before comparing metrics or events; do not expect wall-clock times to match bit-for-bit. Preserve legacy tests. Do not refactor cryptography or financial state transitions unless necessary to fix a clearly demonstrated bug (document the bug and test before editing).

Deliver `docs/refactor_report.md` including changed modules, compatibility matrix, regression test outcomes, and any intentional deviations.

**STOP HERE if Gate 1 fails.** Do not implement Byzantine-selective forwarding or run research experiment sweeps until baseline regression, deterministic unit tests, and at least one real emulation smoke run have passed (when real emulation is possible).

### Gate 2 — Add observational instrumentation, without attack behavior

Implement timestamps/events for:
- `payment_created`, `transfer_order_injected`, `transfer_order_delivered_to_authority`, `authority_signed_transfer`, `signed_transfer_order_delivered_to_collector`, `confirmation_created`, optionally recipient acceptance and on-chain settlement **as separate outcomes**. Preserve any existing rejection/deferral logging for ordinary protocol correctness, but do not build evidence-delay injection or state-readiness experiments;
- `contact_started`, `contact_ended`, actual usable directed contacts and duration; `bundle_forward_attempted`, `bundle_forward_succeeded`, `bundle_forward_failed` with meaningful reason, `bundle_dropped` and `bundle_expired`;
- committee descriptor/epoch, authority weight, actual quorum threshold, approval signer identities, `quorum_progress` with deduplicated signed weight; routing policy and bundle type;
- consistent IDs linking all hops and protocol stages; node role and attack/seed/time-window metadata.

Do not mislabel approximate neighbor detection as a proven usable contact. If wmediumd link quality or TCP exchange status differs from geometric connectivity, record those separately.

Create an **offline diagnostic oracle** (not in the live protocol): (a) physically feasible temporal request–response paths under measured contacts and capacity assumptions and (b) actually observed correct approvals. Keep ordinary valid pre-funded authority state fixed and verified for the core experiments; do not implement a separate evidence-readiness oracle or intentionally delay account evidence. An ideal contact-schedule oracle is an upper bound on what the real DTN router can deliver, not a guarantee that the router uses the path. Analyze both directions, causality, finite TTL, and contact duration.

Add deterministic artificial temporal-contact fixtures (sufficient/insufficient duration, delayed reverse path, alternative path, duplicate relay event) and unit tests for the oracle.

**Gate 2 passes only when:** event schema validates; clock and order invariants hold; trace-to-payment joins are complete; same-seed benign runs are comparable; metrics are computed from raw logs and consistent with known fixtures.

### Gate 3 — Add message-selective Byzantine relay fault injection

Add a policy operating at the DTN forwarding layer, distinct from physical link loss and authority behavior. Supported policies:

1. `honest`: normal forwarding.
2. `drop_all`: malicious intermediate relay drops every selected transit bundle.
3. `drop_transfer_order`: suppress only requests while allowing ordinary traffic.
4. `drop_signed_transfer_order`: suppress only authority approval responses.
5. `probabilistic_drop(p)`: use separately seeded RNG; p ∈ [0,1].
6. `delay(d)`: retain selected transit bundles until at least d seconds have elapsed, obeying TTL/buffer constraints; allow the run to finish and detect late deliveries.
7. Optional: time-window/target-payer/target-authority selective policies if needed for critical-cut experiments.

Attack only **transit** bundles, not data created or consumed locally, unless a separately declared malicious endpoint experiment is configured. Do not silently combine dropped relays with a physically removed node; physical cuts and Byzantine omission are separate interventions. The fault policy must work with Spray-and-Wait without secretly altering its replication semantics. Provide attack-on/off logging and cleanup, and expose attacked roles/types and selected nodes in metadata.

Include random relay placement and **graph-aware strategic placement** determined from a fixed pre-attack topology or a clearly stated temporal contact-window statistic. Avoid oracle lookahead that would give the adversary unrealistic future mobility knowledge unless explicitly labeled omniscient worst case. Implement controlled bridge and redundant-path topologies. Test whether the attack **actually intersects the paths** used by the traffic; a malicious node with no transit traffic is an invalid attack realization for the intended hypothesis.

**Gate 3 passes only when:** deterministic policy unit tests pass; selected packets are suppressed while non-target packets pass; drops/delays have logged evidence; controls prove policy off is equivalent to baseline; experiment-specific Byzantine fault bounds and authority weights are not accidentally violated.

### Gate 4 — Implement experiment scenarios in the Markdown protocol

Implement and register scenarios as declarative configs, not hard-coded plot scripts:
- **E0** topology, radio/contact and workload calibration;
- **E1** mobility/contact-duration impact, no adversary;
- **E2** benign versus random and strategic Byzantine relay placement in a controlled bridge topology;
- **E3** request-only vs approval-only suppression vs random packet-loss control;
- **E4** factorial mobility × Byzantine relay severity; recovery via alternative temporal paths;

Use Spray-and-Wait as the *primary* routing condition; add Epidemic and PRoPHET as robustness checks only after the main figures are stable. Freeze epoch weights/disable adaptive updates for the main controlled study; restore dynamic weights only as a separate sensitivity experiment. Use actual on-chain/off-chain quorum threshold for the epoch and never substitute `> 2/3` for the concrete `q_e` during analysis.

Require realistic per-run duration, traffic/drain timing, TTL, cache/buffer bounds, contact capacity, paired mobility traces and offered payment schedules, replication count, random seeds, and parameter sweep values.

### Gate 5 — Validate IMMEDIATELY AFTER EACH EXPERIMENTAL RUN

**Important:** After *each run*, execute the experiment validator before moving to the next combination, not just at the end of an entire matrix. Build `scripts/validate_meshpay_experiment.py` (CLI naming may differ with documented mapping) and tests. Emit `validation_report.json` plus a short human-readable report. The run is `PASS`, `FAIL`, or `INVALID`; missing data is `INVALID`, never zero-filled.

Minimum per-run validators:

1. **Completeness:** config, manifest, seeds, logs, routing/attack metadata, run start/stop, payment cohort, metric summary, environment versions, and output hashes exist; parse all JSONL lines, enforce event schema and unique event IDs.
2. **Configuration fidelity:** actual node count, committee, weighted threshold, transmitter ranges, mobility settings, area, SSIDs and channel, radio mode, routing algorithm, attack window/targets are consistent with the manifest. Do not claim multiple SSIDs, heterogeneous per-node radio ranges, or wmediumd if not verified.
3. **Payment safety:** no conflicting certificates for the same `(payer,sequence)` in the test execution; all certificate signers distinct, legitimate epoch members and signatures verified by the actual verifier; certificate signer weight >= actual threshold. This is an observed-run invariant, not a general proof.
4. **Payment trace correctness:** payment IDs unique per attempt; timestamps do not run backwards per chain of causally linked events; one approval per distinct authority counted once; no certificate before its counted approvals; confirmation is not confused with recipient acceptance or settlement.
5. **Liveness accounting:** all valid submitted orders are included in the denominator; unfinished attempts are counted as failures by fixed deadline and right-censored for survival-time analysis; no mean time-to-quorum is fabricated from successes only; absent events remain absent, not imputed.
6. **Attack effectiveness:** check attack installed and removed, selected relay was alive/usable before fault, policy really saw transit messages, targeted drops/delays occurred when expected, controls had zero intentional drops, no stale policy survived cleanup. Distinguish `attack ineffective` from `payment resilient`.
7. **Mobility/contact fidelity:** node positions and movement inside configured bounds, contact durations nonnegative, contact intervals ordered, direction respected, delivery within feasible contact interval or a documented store-carry-forward path. Surface missing contact instrumentation as invalid for contact-dependent claims.
8. **Weight math:** actual per-epoch `W_e`, Byzantine **authority** weight `B_e`, `q_e` satisfy declared fault and quorum assumptions; malicious **relay** count is separately tracked and is not compared directly to authority-weight bound. Check strict inequalities exactly (use integer weight units when available).
9. **Resource and execution:** no unhandled process exceptions, leftover Mininet processes or attack rules, excessive log loss, unrecoverable timeouts; a run ending early is invalid unless explicitly designed as a crash fault.
10. **Ground-truth consistency:** trace-derived counts agree with aggregate metrics; negative or impossible latency/weight forbidden; graph-aware attack placements have an auditable selection snapshot; preliminary oracle prediction is labeled as upper-bound/conditional, not observed reality.

**Experiment-specific gates:**
- E0: at least one benign scenario demonstrates actual request → approval → certificate flow; monitor contact density and saturation; sparse-stress cases may legitimately fail certification but are not the baseline.
- E1: no Byzantine policy active; target speeds/contacts are observed; test insufficient/sufficient contact fixtures; do not force a monotonic mobility effect.
- E2: fixed topology confirmed; strategic relay actually separates/affects relevant routes; matched honest control; Byzantine omission is demonstrated in log; no unintended authority corruption.
- E3: request-only injection does not drop approval types, approval-only does not drop request types; compare stage funnel; classify precise failure stage.
- E4: paired mobility traces where possible, same offered workload and committee, pre/during/post windows captured, recovery measured after attack removal; factor interactions tested.

An **expected negative result** (e.g., zero confirmations because a true physical partition makes quorum impossible) may PASS validation. An experiment whose intended fault did not activate must be INVALID for that hypothesis. Never force a result to match a hypothesis.

If validation FAILS/INVALID, preserve artifacts; create `failure_diagnosis.md` with raw evidence and root cause; fix/test; rerun only that affected seed/scenario; rerun regression as necessary. Do not silently delete failed runs, overwrite figures, or proceed with aggregate statistics that include invalid runs.

### Gate 6 — Statistics, figures, and reviewer-ready report

Only validated runs may contribute to primary results. Report how many runs were scheduled, passed, failed, or invalid for each scenario. Use five pilot seeds for calibration and aim for ≥30 independent seeds for final inference (adjust with a documented power/precision plan). Use paired baseline vs attack executions and a 95% confidence interval appropriate to independent seeds/paired differences. Explicitly identify nested payment attempts within each seed: payments in one run are not independent replications.

Generate, from raw logs and source-controlled scripts, the figures specified in the protocol: mobility vs certification probability, time-to-quorum survival, strategic vs random relay comparison, per-order cumulative collected weight vs quorum, protocol-stage funnel, and mobility × Byzantine heatmap. Include time windows, sample sizes, uncertainty, and correct axis units in every figure. Separate accepted payments from quorum certification; do not present bandwidth degradation alone as a liveness result.

Generate `results/conditional_liveness/EXPERIMENT_REPORT.md` with: provenance, methods, parameters, hypotheses, validation outcome, figures, numeric tables, interpretation, threats to validity, and a cautious conclusion. State clearly which results are **measured**, **modeled**, and **hypothesized**. Never fabricate measurements, synthetic plots, confidence intervals, or benchmark outcomes. Put mock graphs only under `examples/` and label them synthetic.

## Engineering requirements

- Use small reviewable commits or clearly separated changesets: (0) audit, (1) refactor, (2) instrumentation/oracle, (3) attack policies, (4) scenarios, (5) validation, (6) figures/report.
- Favor pure functions and typed dataclasses for configuration, event normalization, temporal-path checks, aggregation, and validation.
- Seed mobility, traffic, attacker selection, and probabilistic drops separately; persist all seeds. Preserve the ability to replay identical topology/contact traces under different attacks.
- No unbounded root commands, silent `sudo`, mass directory deletion, or changes outside the repository. Before Mininet-WiFi cleanup, scope cleanup to the experiment's processes/rules as far as possible.
- Run the fast non-root tests before invoking costly real emulation. Record environment constraints if integration emulation cannot be run; do not falsely mark it PASS.
- Prefer repo scripts/configs for figures over notebook-only manual edits. Every figure must be regenerable.
- Maintain `docs/EXPERIMENT_PROGRESS.md` with explicit gate status, commands run, artifacts produced, unresolved bugs, and next steps. This progress file is not evidence of an experiment passing; the validator result is.
- Keep the manuscript and code consistent. If a declared parameter is not supported (e.g., multiple SSIDs or heterogeneous per-node transmission ranges), implement it with tested controls or revise the methods description, but do not quietly pretend it was applied.

## Immediate first task

**Do not start by implementing an attack.** First read the repo and protocol, run existing tests, reproduce one no-attack baseline, create the implementation audit, and refactor only the experiment-related code with regression tests. Once Gate 1 passes, proceed automatically to instrumentation, attacks, experiments, and post-run validation as permitted by your execution environment. If a gate fails, document the failure and fix it before advancing. Do not request permission repeatedly for routine code and test work; never claim that long-running experiments executed if they did not.

## Required final handoff

Deliver:
1. Refactored and tested benchmark code with old CLIs retained where possible.
2. Configurable Byzantine forwarding policy and deterministic scenarios.
3. Contact/event logging and a documented temporal-reachability diagnostic oracle.
4. Per-run and per-scenario validators plus automated tests.
5. Reproducible run matrix, seeds, manifests, raw data, figures, and generated experiment report **for runs actually executed**.
6. A concise summary of completed gates and explicit blockers/limitations, with exact commands to reproduce.

---

**End of agent prompt.**
