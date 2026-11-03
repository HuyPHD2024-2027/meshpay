# MeshPay: Experimental Protocol for Conditional Liveness in Byzantine Time-Varying Networks

**Document status:** Research and implementation specification, **not an experimental results report**. All numerical parameter values marked *proposed* are starting points to calibrate and verify, not claims that completed experiments used them. The attached AI-agent prompt is `MESHPAY_AI_AGENT_PROMPT.md`.

**Application:** MeshPay — weighted authority-quorum certification for offline payments over opportunistic wireless networks.

**Research target:** Conditional liveness of quorum-based validation, emphasizing temporal request–response reachability, Byzantine relays, and short contacts caused by mobility. Correct authority account state is prepared and held valid as a control, not varied experimentally.

**Source methodology:** Adapt methodological ideas from Manon Sourisseau's 2026 doctoral thesis *Robust Multi-layered Block-Building Algorithms Against Byzantine Latency Manipulation*: Chapter 3, §3.1.2 and §3.3.4 (Byzantine partitionability, strategic vertex-cut placement and comparison to benign baselines); Chapter 4, §4.4.3 (Byzantine latency manipulation and quorum-formation delay). **Do not transfer her synchronous static-network proofs to an asynchronous time-varying MeshPay model.** The thesis measures different protocols and addresses different correctness problems.

**Codebase checked during planning:** `https://github.com/HuyPHD2024-2027/meshpay` (`main` at review time). Relevant paths: `examples/meshpay_benchmark.py`, `scripts/run_meshpay_benchmark_matrix.py`, `dtn/`, `attacks/`, `meshpay/benchmark/`, and `tests/`. Features of the currently inspected checkout must be re-audited before execution. The main benchmark has `--speeds`, `--area-width`, `--area-height`, `--ranges`, `--routing`, and several existing attack modes. Existing per-payment event logs and a Kaplan–Meier time-to-quorum implementation can be reused. Message-selective Byzantine transit filtering and precise contact-schedule instrumentation are **planned extensions**, not confirmed present features.

---

## Abstract / paper-oriented evaluation summary

This evaluation investigates the conditions under which quorum-based offline payment validation achieves progress in Byzantine time-varying networks (BTVNs). Unlike conventional Byzantine quorum settings, where enough correct authority weight may be assumed responsive, wireless participants communicate through intermittent, possibly asymmetric contacts and opportunistic relays. We consider two independent causes of liveness degradation: (i) mobility, which changes the existence and duration of contact opportunities, and (ii) Byzantine relays, which may deliberately withhold requests or approvals despite physical connectivity. We further study how their interaction affects the completion of weighted authority quorums. Mininet-WiFi emulation with DTN Spray-and-Wait forwarding is used as the primary implementation environment, with reproducible mobility and workload seeds and explicit validation of every experimental run. We measure certification probability within a deadline, time to quorum, correctly received approval weight, usable temporal paths, and message-stage losses. The goal is to evaluate how closely the empirical conditions for certification correspond to the paper's conditional-liveness assumptions, rather than claim that emulation establishes universal liveness or safety.

**Experimental scope:** Exactly five stages, E0 (calibration) and E1–E4 (four research experiments). **No authority-state, delayed-funding, or missing-predecessor experiment will be implemented or run.** All research experiments use correctly initialized, valid, pre-funded payment orders; existing account-verification safeguards remain in place. Any discussion of account evidence is background or validity control, not a tested factor.

## 1. Research questions and hypotheses

**RQ1 — Mobility:** How do the duration, frequency, and temporal ordering of contacts influence the probability that a correct payer collects enough authority approvals by deadline `T`?

**RQ2 — Byzantine relays:** Can malicious relays occupying influential forwarding positions prevent certification even when the authority committee contains sufficient correct voting weight?

**RQ3 — Asymmetry:** Is the quorum-collection process more sensitive to request suppression, signed-approval suppression, or protocol-agnostic packet loss of comparable intensity?

**RQ4 — Interaction:** Does mobility create alternative temporal paths around Byzantine relays, and when are those paths too brief or too late to complete the request–response chain?


| ID | Hypothesis (to test, not assume) | Independent factor | Primary dependent evidence |
|:--|:--|:--|:--|
| H1 | Mobility may both create useful paths and shorten contact opportunities; quorum success therefore need not be monotonic in speed. | Speed, contact duration, location/density | Deadline-bounded certification probability, time to quorum |
| H2 | Strategic Byzantine transit relays have a greater effect on quorum completion than randomly selected relays at comparable malicious-node count. | Attacker placement and omission policy | Certification probability and missing approval weight |
| H3 | Selectively suppressing signed authority approvals can cause authorities to approve successfully while the payer cannot construct a certificate. | Bundle type suppressed | Stage-funnel conversion, authority signatures vs collector receptions |
| H4 | Mobility can restore progress around malicious relays only if alternative *ordered, capacity-feasible* request and response paths exist before the deadline. | Mobility × adversary severity | Successful quorum weight, feasibility-oracle comparisons and interaction |

**Hypothesis acceptance:** No configuration is assumed to support a desired result. Non-monotonic or null effects must be reported. A zero-success run with genuine insufficient connectivity can be valid experimental evidence. An attack that was configured but never triggered does **not** support a Byzantine-resilience conclusion.

## 2. System and threat model used by the experiments

### 2.1 Protocol participants and certification

Let `U` be users, `A_e` the authority committee in epoch `e`, and `V` the mobile/wireless nodes. Users and authorities may forward DTN bundles. A user creates a signed `TransferOrder(O)`; authorities validate it using authenticated account state and return `SignedTransferOrder` approvals; the payer/collector produces a certificate `C(O)` once the signatures of distinct authorities satisfy the weighted threshold. The smart contract is outside the opportunistic network and provides funding and later settlement. **The experiment's main liveness outcome is certificate creation, not recipient acceptance and not blockchain settlement.**

For committee `A_e`, let `w_a^e > 0`, `W_e = Σ_{a∈A_e} w_a^e`, and `q_e` be the actual epoch threshold. Byzantine **authority** weight `B_e` is bounded by `F_e`. The safety and correctness assumptions discussed in the manuscript use:

\[
  2q_e > W_e+F_e, \qquad q_e\le W_e-F_e.
\]

For equal-weight eight-authority deployments with `q_e > 2W_e/3`, six approvals are needed. For dynamic or unequal weights, **never replace the actual signer-weight calculation with a fixed number of signatures**. Freeze epoch weights in the primary study to avoid weight-adaptation confounding; store the exact epoch descriptor and threshold used for each order.

Correct authorities do not sign conflicting orders with the same `(payer, sequence)` and require verifiable balance, funding, and predecessor evidence. Byzantine **transit relays** need not be authorities and do not count toward `B_e` merely because they are malicious. An unbounded number of malicious user relays could prevent all progress, so the paper does not claim unconditional delivery when temporal paths depend on them.

### 2.2 Temporal topology and physical versus behavioral availability

Model the network as a time-varying directed graph `G=(V,E,T,rho,zeta)` with intermittent contacts. `rho_phy((i,j),t)=1` means a physical contact is possible, not that bundle `m` was forwarded. A Byzantine relay can suppress `m` over an otherwise available contact; non-Byzantine radio loss can also cause failure. The analysis should distinguish:

1. **Physical/geometric presence:** nominal link availability (`rho_phy`) and directional radio/contact constraints.
2. **Usable hop:** contact lasts long enough, sufficient capacity and transport opportunities are present; observed one-hop transfer success.
3. **Forwarding behavior:** the DTN policy chooses a next hop; Byzantine policy may block, delay, or selectively filter a bundle.
4. **Protocol prerequisite (controlled):** correct authorities begin with the authenticated account information needed for the issued valid orders and process them normally; this prerequisite is not experimentally varied.
5. **Return:** the signed approval reaches the certificate collector in time.

A feasible time-respecting path must respect the order of contacts, store-carry-forward buffering, hop transmission time, relay behavior for observed executions, and bundle TTL. The forward and reverse paths are independent; asymmetric channels are possible. The mere existence of a path in a union of snapshots is **not** sufficient to prove causal transport by a deadline.

### 2.3 Failure and adversary interventions

Use independently controlled interventions:

- **Benign mobility:** mobility-induced disconnections and short contacts without intentional malicious filtering.
- **Benign packet loss:** randomized channel/iptables impairment with measured actual drops, distinct from a malicious relay policy.
- **Byzantine relay omission:** an intermediate user/relay suppresses selected transit bundles even though it physically participates in the network.
- **Byzantine relay delay:** a relay holds selected transit bundles for a configured interval, possibly causing deadline/TTL expiry.
- **Optional authority omissions:** Byzantine authority refuses to approve, analyzed separately from Byzantine relays and subject to the weighted authority fault bound.

The main study should use Byzantine **relays** and correct authorities, to expose a liveness failure caused by communication alone. Treat attacker placement as random or graph-aware based on a stated snapshot; do not call a relay “strategic” without recording why that node was selected and whether relevant traffic traversed it. In the principal interpretation, the Byzantine actor does not forge valid signatures or bypass the authority's local validation logic.

## 3. Experimental platform and baseline configuration

### 3.1 Implementation stack

- **Emulator:** Mininet-WiFi. Verify actual installed version, Python version, and host kernel at execution time.
- **Medium:** IEEE 802.11s mesh (`--medium mesh`) for the primary paper setting. Verify actual SSID assignments and routing connectivity; do not assert multiple SSID domains until implemented and tested.
- **Propagation:** intended `logNormalShadowing`, with realized `wmediumd` interference and independent directed losses where the current branch supports them. Verify configuration in running Mininet before reporting these features as active.
- **Mobility:** Random Direction with bounded velocity and deterministic seed; persist positions or contact traces to enable paired attack/control comparisons.
- **Forwarding:** Spray-and-Wait primary, with implementation's actual binary-copy budget and direct-destination rule. Existing routing docs say eight initial copies at the time inspected; verify runtime configuration. Epidemic and PRoPHET are optional follow-up routing comparisons.
- **Payment workload:** valid, pre-funded signed payments at a calibrated, non-saturating open-loop arrival rate; record order IDs, creation times, funding evidence, and per-payer sequence numbers. Avoid accidentally running out of funded balance.
- **Existing code:** `scripts/run_meshpay_benchmark_matrix.py` supports `--clients`, `--authorities`, `--speeds`, `--ranges`, `--area-width`, `--area-height`, `--seed`, `--routing`, `--payment-rate`, and `--attack` choices currently including `none`, `packetloss`, `load`, `packetloss-load`, `authority-isolation`. A new Byzantine-relay attack must be implemented and verified before CLI examples can invoke it.

### 3.2 Reference parameters and sensitivity ranges

The following are **proposed experimental-design settings**, not retrospectively measured values. Final values must be justified after the E0 calibration, and the actual `manifest.json` must be treated as authoritative.

| Parameter | Main reference or proposed range | Rationale / control |
|:--|:--|:--|
| Network area | Start with calibrated compact/clustered deployment, e.g. 180 × 180 m², **or** two clusters placed within the manuscript's 1000 × 1000 m² world | Need useful benign quorum baseline; large-area uniform network is sparse |
| Large-area sensitivity | 1000 × 1000 m² | Retain as intentionally sparse stress case, not sole baseline |
| Correct authority committee | 8 | Match previous planned scale; vary only in sensitivity |
| Physical user/relay stations | Initially 12–30 for topology calibration; then 50 users if machine capacity and connectivity allow | Isolate feasibility from scalability |
| Authority weights | Equal, frozen within experimental epochs for primary figures | Six approvals needed for eight equal weights; log `q_e` |
| Radio ranges | Desired heterogeneous 20–30 m | Must implement and verify per-node range; otherwise say homogeneous `--ranges` sweep |
| Mobility model | Random Direction | Persist seed, trajectories, and contact observations |
| Speed bands | Static; 0.5–2; 3–5; 8–12; 15–20 m/s | Covers long vs short contacts; check plausibility and contact duration |
| Radio propagation/interference | Intended `logNormalShadowing` + `wmediumd`; channel/SSID held constant in matched pairs | Verify with environment and actual code |
| Routing | Spray-and-Wait primary | Keep initial copy count and TTL fixed |
| Bundle TTL | Proposed 600 s or a documented horizon-aligned choice | Must not expire before claimed unlimited “eventual” window |
| Payment deadline `T` | 60, 120, 300 s (relative to creation) | Separate bounded usability from unbounded theoretical liveness |
| Offered payment rate | Calibrate e.g. 0.2, 0.5, 1, 2 payments/s | Choose a non-saturating primary rate; do not assume 10 payments/s is safe |
| Replication budget | Implementation's confirmed default | Fix across attack/control, sweep only as sensitivity |
| Pre/attack/post/drain | e.g. 60/180/120/300 s | Attack effect and recovery require explicit observation tail |
| Byzantine relay count | 0, 1, 2; optionally higher after calibration | Place on transit paths; separate from Byzantine authority bound |
| Selective-drop probability | 0, 0.25, 0.5, 0.75, 1.0 | Deterministic separate RNG for each attacked run |
| Selective delay | 0, 2, 5, 15 s | Must compare to contact and deadline scales |
| Preliminary repetitions | 5 paired seeds | Calibration and failure discovery |
| Final repetitions | Target 30–50 independent seeds/configuration | 95% CI across independent *runs*, not nested payments |

**Density warning:** A uniform placement of 60 nodes in 1000 × 1000 m² at 25 m radius has expected instantaneous degree roughly `(59×π×25²)/1,000,000 ≈ 0.12`, ignoring boundaries. This environment is intentionally sparse, and cannot serve as the only condition for determining Byzantine effects. A compact baseline or clustered topology with controlled bridge relays is necessary to make no-attack quorum success possible and reproducible. Use a physical-contact trace to determine actual degree; do not claim this approximation is the measured value.

### 3.3 Controlled topologies

**Topology C — Compact reference:** Enough correct-hop opportunities for benign payments to complete. Random Direction mobility with pinned authority locations or fully mobile authorities, **specified explicitly**. Select one as the main model rather than silently mixing them.

**Topology B — Bridge:** Two clusters with a small bridging relay set. Distribute correct authority weight so a payer needs at least one approval from the other cluster; for eight equal weights and six-vote quorum, a practical arrangement is four correct authorities near the payer and four in the other cluster. Set one transit relay as a candidate vertex cut under a static snapshot. The attack and honest controls have identical positions and contacts; only forwarding policy changes.

**Topology R — Redundant bridge:** Add a node-disjoint alternate route or a mobility-driven temporal bypass, preserving the overall area and workload. Use it to test whether alternative paths restore request and response delivery before deadlines.

**Topology S — Sparse stress:** Large uniform area plus low range; intended to quantify mobility-induced physical limitations with no attack, not to claim Byzantine vulnerability.

A graph's static vertex connectivity is an **analytical snapshot statistic**. It is not interchangeable with two-way causal temporal reachability over `[t_0,T]`.

### 3.4 Workload and execution phases

For each run:

```
configuration → process/wireless startup → router warmup → pre-attack
                → attack window → post-attack → stop new payments
                → DTN drain/settlement-observation → validation
```

Record the exact launch and stop timestamps, warmup, offered payment schedule, and seed. **Per-payment deadline** is measured from `created_at`, not globally from run start. A payment created shortly before the run ends must have its requested 120-second observation horizon available or must be marked censored. Do not compare time-to-quorum percentiles when different conditions have different observation tails. If the attack window ends, process in-flight payments and record recovery separately.

### 3.5 Calibration / pilot acceptance

Before full experiments, establish a reference with: (i) real contact exchanges, (ii) valid request/approval signatures, (iii) enough correct authority weight, (iv) a measurable fraction of successful certificates, (v) no unintentional saturation or balance exhaustion, and (vi) no attack policy active. Choose final reference topology and rate based on these observations, then freeze them in the experimental protocol and configuration manifests.

## 4. Outcome measures and analytic definitions

### 4.1 Primary measure: deadline-bounded certification probability

For each valid submitted order `O`, let `created(O)` be the issue timestamp and `certified(O)` the first verified certificate-creation timestamp, if any. For a fixed `T` (seconds), define:

\[
P_q(T)=\frac{\#\{O\in\mathcal O_{valid}: \, certified(O)-created(O)\le T\}}{\#\mathcal O_{valid}}.
\]

Use only orders with sufficient observable horizon or account for right-censoring. Do not count invalid/underfunded orders as ordinary liveness failures; explicitly report their number and reason. Report number of eligible orders and number of independent seeds. Include denominators, not just percentages.

### 4.2 Time to quorum (TTQ)

\[
TTQ(O)=certified(O)-created(O),\quad\text{if certified.}
\]

Report median, p90/p95 of confirmed orders **together with** the completion fraction; otherwise a highly failing run may misleadingly show a low latency among the few successes. Primary time-to-event analysis should use Kaplan–Meier survival with right-censoring at run end or deadline. State whether a hard application timeout implies terminal failure (competing risk/expiry) rather than ordinary censoring.

### 4.3 Cumulative correct signed-approval weight

Let `tau_a(O)` be the first arrival time at the collector of a **valid** signature on order `O` from distinct correct authority `a`; infinity if absent. Define:

\[
R_e(O,t)=\sum_{\substack{a\in A_e\setminus\mathcal B_e\\tau_a(O)\le t}} w_a^e,
\qquad
D_e(O,t)=\max\{0,q_e-R_e(O,t)\}.
\]

`R_e` is **observed correct approval weight**, not a graph-theoretic forecast. `D_e` is the residual quorum deficit in correct authority weight. Also calculate **actual collector signer weight** from verified approvals including any Byzantine signers (separately), since a certificate could be formed with a Byzantine signature in some execution. Never treat duplicate signatures as distinct weight.

If the attack model has no Byzantine authorities, all actual legitimate approvals are from correct authorities and this distinction disappears.

### 4.4 Temporal reachability and request–response feasibility

Construct an offline, time-expanded contact graph from measured link/contact intervals. A contact transition `(v_i,t_i) → (v_j,t_j)` is possible only when (a) the directed link is usable for the modeled bundle for sufficient duration/capacity; (b) `t_j≥t_i` respects transmission time; and (c) intermediate nodes can buffer until the next contact. Time and TTL/deadline are constraints.

For each order and authority, an **idealized physical two-way feasibility indicator** `phi_a(O,T)=1` only if a valid request (plus required evidence at or before processing) can arrive at `a`, followed by a corresponding signed response that can return to the collector by `created(O)+T`, respecting causality. Compute an *upper bound* using an ideal store-carry-forward scheduler with perfect knowledge of future contact opportunities; clearly label this as a counterfactual best-case bound, not an available router or a proven capacity guarantee. If full byte-level capacity simulation is infeasible, report a simpler contact-topology feasibility estimate with explicit limitations, and do not call it capacity feasible.

For E0–E4, initialize correct authorities with valid pre-funded state and verify that the issued orders are eligible. Account evidence is **not an experimental variable**. The feasibility oracle is communication-focused and must not be described as a proof of authority readiness.

\[
P_e(O,T)=\sum_{a\in A_e\setminus\mathcal B_e}\phi_a(O,T) w_a^e.
\]

**Use separate curve labels:** `physically feasible correct weight` `P_e` and `actually received correct weight` `R_e`. If an ideal feasibility estimate includes no observed contention, it may be optimistic. If it assumes packet opportunities from nominal range only, it can overstate realizable reachability. Explain each assumption.

### 4.5 Diagnostic network and application measurements

- **Contact:** observed start/end, duration distribution, inter-contact time, directional success, number of successful exchanges and abandoned exchanges, contact opportunity per node.
- **Mobility:** position samples, speed, residence time per cluster, contact degree over time, actual variation from nominal speed bounds.
- **Protocol funnel:** created order → injected → delivered to authority → authority validated → signed → approval delivered to collector → certificate created → recipient accepted (**separate**).
- **Routing:** message-type delivery ratio, hop count, replication, buffer occupancy, bundle TTL expiration, forwarding attempts and retries, per-run network bytes, TX/RX overhead per certified order.
- **Attack:** target relay identity, placement criterion, selected transit message count, intentional drop count and ratio, intentional added delay, effective attacks vs configured attacks; restoration and post-attack backlog.
- **Application controls (not a standalone experiment):** confirm payments are valid and pre-funded; exclude underfunded or invalid orders from the valid-order liveness cohort and record exclusion reasons. Do not inject missing evidence or delays.
- **Safety checks:** no conflicting certified orders per payer/sequence in sampled runs; signature validity; correct threshold and signer deduplication.

### 4.6 Statistical analysis

Primary inference unit: independent run seed. Multiple payments within a run share topology, traffic, radio, and attack realization, and must not be treated as independent replicates. For each seed, compute metrics per scenario; compare matched benign and Byzantine cases using a **paired difference** and 95% CI (nonparametric bootstrap over seed IDs or another justified paired method). For curves, show per-seed aggregate curves/intervals or explicitly model nested data. Pre-register the primary metric `P_q(120 s)` (change only after pilot, documenting why); use 60 and 300 s as sensitivity horizons. Provide number of scheduled, passed, failed, and invalid runs, and any exclusions. Do not tune publication figures to produce particular hypotheses.

## 5. Experiment E0 — Baseline and topology/workload calibration

**Aim.** Establish a reproducible reference where benign correct users can obtain certificates before deadlines and where load does not dominate failures. Compare uniform large-area, compact random, clustered bridge, and redundant bridge scenarios.

**Independent variables.** Topology class; radio range/heterogeneity (if implemented); spatial density; offered payment rate; small set of speed bands; optional authority mobility/pinning.

**Controls.** No intentional attacks; same authority weights; same routing replication budget and bundle TTL; same initial balances/funding. First test `static` compact topology, then one mobile configuration.

**Outcomes.** Successful directed contacts, physical temporal feasibility, liveness funnel, `P_q(T)`, TTQ survival, queue/buffer pressure, CPU/run completion, observed packet loss.

**Pass gate.** Event/log completeness, legitimate certificates, and a baseline with meaningful payment completion are observed; topology assertions match intended design. An intentionally sparse case is valid even with zero completions; it cannot be selected as the sole reference for E2–E4.

**Decision.** Freeze a primary topology, primary offered load, and `T=120 s` (or document altered value). Store `calibration_selection.md` and its baseline run IDs.

## 6. Experiment E1 — Mobility-induced short contacts

**Aim.** Assess whether contact opportunities and duration allow the *entire two-way* certification chain before deadline, without Byzantine behavior.

**Design.** Sweep `static`, `0.5–2`, `3–5`, `8–12`, `15–20 m/s` (if the model/host supports these bands). For each speed, run the same topology class, weights, buffer/TTL, and payment schedule. Use paired seeds or replayable recorded mobility traces. Avoid inferring a fixed monotonic relationship between speed and liveness. Match total observation times.

**Metrics.** `P_q(60/120/300)`, TTQ Kaplan–Meier, mean/median/p10/p90 contact duration, delivered requests vs returned approvals, contact-based physical two-way feasibility, expired bundles.

**Figures.** F1 certification probability versus speed with 95% CI; F2 TTQ survival curves for selected speeds; optionally contact-duration CDF alongside the outcome.

**Validation tests after each E1 run.** Assert no Byzantine injection, speed and contact traces exist, bounded geometry and valid contact intervals, actual forwarding over allowed contacts, no timestamps decreasing in one causal chain, fixed epoch threshold. Run E1 synthetic fixtures with deliberately too-short and long-enough contacts; do not assert that every fast scenario must fail.

**Interpretation.** A decline in `P_q` with shorter usable contacts supports the importance of temporal feasibility. If high speed improves results by creating additional contacts, report that observation, not a failure of the experiment.

## 7. Experiment E2 — Strategic Byzantine relays and effective partitioning

**Aim.** Demonstrate liveness degradation caused by malicious transit withholding despite the existence of a safe, correct authority quorum.

**Design.** Start with a static or slowly varying two-cluster bridge topology with a small number of connecting relays. Put four of eight equal-weight authorities near the payer and four beyond the bridge. Six are required for a certificate, so approvals across the bridge are necessary. Compare:

- `B0`: all nodes honest;
- `B1`: one randomly selected user/relay drops selected transit bundles;
- `B2`: one bridge/cut relay drops selected transit bundles;
- `B3`: two colluding relays block the bridge/alternate paths (if needed and topology supports this);
- `B4`: duplicate E2 on a redundant bridge where an honest alternate path exists.

Attack only relay forwarding; keep authorities correct and weights frozen. Match identical physical topology and workload; physically removing the relay is a separate *link-cut control*, not the Byzantine treatment. Record attacker placement basis and whether selected relay actually carried relevant benign traffic.

**Metrics.** `P_q(120)`, TTQ survival, per-payment final `R_e(O,120)`, quorum deficit, actual successful/blocked transit bundle counts, physical/observed reachability, phase funnel.

**Figures.** F3 grouped or line comparison for random vs strategic placement as attacker count changes, showing 95% CI and invalid attacks; F4 time series of **actual collected correct approval weight** for representative, pre-specified orders, with horizontal `q_e` line and attack interval shading.

**Validation tests after each E2 run.** Verify true bridge/cut (under declared physical graph condition), benign path connectivity, selected relay is not an authority, transit-message suppression occurred as specified, attack cleanup, distinct signer weights and valid certificates. Compare no-attack run to prove the attack, not the topology, caused the observed change. For an extreme cut with no alternative usable path, the expected structural result is insufficient correct approvals; validate using raw traces rather than asserting a predetermined certification rate.

**Scientific distinction.** The thesis' static `f`-Byzantine partitionability is useful for the *construction of the controlled bridge*. It does not establish a general temporal-path theorem in an asynchronous mobile DTN.

## 8. Experiment E3 — Request suppression versus approval suppression

**Aim.** Identify where the certification workflow fails under selective Byzantine message behavior.

**Design.** Use E2 bridge topology (and a follow-up mobile topology). Keep target relay placement and total offered workload fixed. Compare `honest`, `drop_transfer_order`, `drop_signed_transfer_order`, `probabilistic_drop(p)`, and `delay(d)`. Include a matched ordinary packet-loss condition for a non-malicious control; severity comparisons should report actual attempted/suppressed transfer counts, since nominal drop probabilities are not equivalent across packet types.

**Metrics.** Payment stage funnel, per-stage conversion, authority signing count, approvals arriving at collector, `R_e(O,T)`, TTQ, bundle-level selective drop counts and delays.

**Figures.** F5 stage-funnel rates (with denominators) or grouped bars for request vs approval suppression. Optional paired `authority signed` versus `collector received` plot to demonstrate a return-path failure.

**Validation tests after each E3 run.** Unit/integration tests establish type-selective policy (request suppression must not suppress approval messages and vice versa), unique bundle IDs, deduplicated signatures, policy activation, correct attribution of delay, preserved unrelated traffic, and stage monotonicity (a certificate cannot be logged before its constituent approvals reach the collector). The `SignedTransferOrder` suppression outcome is valid even when the authority signed many requests; the absence of certificates is an observed *return* failure.

## 9. Experiment E4 — Mobility × Byzantine interference

**Aim.** Determine when mobility creates alternate usable temporal paths around Byzantine relays and when shortened contact windows outweigh this benefit.

**Design.** Factorial study with speed bands selected from E1; attacker count/policy from E2/E3. At minimum: static/low/medium/high speed × no attacker/one attacker/two attackers. For additional resolution, sweep packet selectivity `p=0,0.25,0.5,0.75,1` or delay `d=0,2,5,15`. Use same authority weights, payment workload, routing policy, time windows, and initial buffers. Compare paired physical mobility traces whenever possible; if the attack changes actual motion or medium, report that interaction explicitly.

**Metrics.** `P_q(120)`, TTQ survival, pre/during/post cohort certification probability, actual `R_e`, physical two-way temporal feasibility, share of requests taking an alternate path, first certification after attack cessation, backlog at restoration, time to recover (if enough nonzero observations exist).

**Figures.** F6 heatmap: x-axis speed band, y-axis malicious forwarding probability or count, cell: mean `P_q(120)` over valid seeds (annotate N and CI separately). F7 optional pre/during/post line chart of `R_e` or completed certificate rate and attack shading. No extrapolated regions are proof of liveness guarantees.

**Validation tests after each E4 run.** Check paired seed schedule, traffic and weights unchanged; contact traces valid; attack on/off records and restoration; no stale policies; positive observations after attack window; no artificial cert creation after run end; deadlines available. A run with no physically possible bypass is a valid negative case; do not claim that mobility was expected to restore progress without temporal evidence.

## 10. Trace and artifact schema

Each run should contain a self-contained directory, for example:

```text
results/conditional_liveness/<experiment>/<scenario>/seed_<id>/
├── manifest.json                  # run ID, Git SHA, host versions, all seeds, scenario, assumptions
├── benchmark_config.json          # normalized actual config, not just requested CLI args
├── payment.log                    # append-only JSONL payment stage events
├── dtn_events.jsonl               # bundle forwarding/delivery/expiry and attack decisions
├── contact_events.jsonl           # observed directed contacts, duration/quality
├── attack_metadata.json           # targets, type, activation, observed traffic, cleanup
├── epoch_descriptors.json         # authoritative weights, q_e, epoch IDs
├── reachability_diagnostic.json   # oracle assumptions/results, optional but preferred
├── summary.json                   # aggregated observed outcomes
├── validation_report.json         # PASS/FAIL/INVALID with reasons
└── failure_diagnosis.md           # only when a run failed or invalid
```

### 10.1 Required event fields

Every event: `schema_version`, `run_id`, unique `event_id`, `event`, `time` (monotonic source or normalized common timeline), `node`, `node_role`, `scenario_id`, and `seed`. Payment events should carry `order_id`, `payer`, `sequence`, `epoch`, and `message_type` when applicable. Approval events carry `authority`, `authority_weight`, verified `signature_id/hash`, and `collector`. Contact events carry `peer`, direction, `started_at`, `ended_at`, capacity/quality if measurable. Attack events carry `policy`, attacker, victim/message, configured probability/delay, decision, and observed action. Do not log private keys.

### 10.2 Correct metric reconstruction

The validation script must reconstruct from raw events:

1. All valid order creation events in the designated cohort, with unique order identifiers.
2. All verified authority signature/approval receptions, distinct by `(order_id,authority,epoch)`.
3. First confirmed certificate events with signer sets and exact signer-weight sums.
4. Deadline outcome per order, including unsuccessful and censored attempts.
5. Stage funnel counts by order, not by repeated network copies.
6. Observed intentional drops versus benign contact/radio failures; exclude invalid orders with an auditable reason.
7. Run-level results plus seed-level result rows for statistical inference.

If a required event is not instrumented, mark the dependent metric unavailable and the related claim unsupported; do not substitute arbitrary zeros.

## 11. Quality assurance: run validators and experiment-specific gates

**A hard requirement:** A scientific experiment is complete only after its **run-specific tests/validators pass**. These run validators do not replace the software unit/integration test suite. Run validation **after each run**, prior to adding that run to a figure, table, or aggregate dataset.

### 11.1 Test layers

| Layer | Trigger | Minimum check |
|:--|:--|:--|
| Unit | Every change; before root emulation | Quorum math/strict bounds; dedup; attack policy; config validation; temporal-path fixtures; censoring |
| Integration (no root) | Every refactor/feature commit | In-memory DTN exchange; staged signed approval; malicious suppression; event parsing; aggregation |
| Mininet-WiFi smoke | Each newly implemented scenario | Actual network starts, usable contacts, a full payment lifecycle when benign, trace output generated, cleanup |
| Per-run scientific validation | **Immediately after every run** | Trace consistency, actual attack activation, params, weights, signatures, window, metrics, no artifacts missing |
| Paired experiment validation | After both matched runs | Same intended mobility/workload/weights; no-attack vs attack comparison is meaningful |
| Aggregate validation | After all scheduled seeds | All included runs PASS; explicitly count exclusions; paired CI calculations from independent seeds |

### 11.2 Universal PASS/FAIL/INVALID criteria

**PASS:** the scenario executed as declared, artifacts/logs are complete, invariants hold, attack/control manipulation occurred (when specified), and all relevant sanity checks passed. PASS does **not** mean that the hypothesis was confirmed or payments succeeded.

**FAIL:** observed protocol/implementation invariant violated; e.g. invalid certificate accepted, contradictory payer-sequence certificates, wrong effective quorum, late approval counted as on-time, or attack cleanup failed.

**INVALID:** scenario not realized or evidence missing; e.g. no actual contact in a supposed bridge control, strategic attacker never handles transit bundles, mobility speed/radio range not applied, insufficient observation tail, missing log events, emulator crashed before completion. An invalid experimental outcome is not a scientific negative result.

### 11.3 Automated validator specification

Implement an entry point such as:

```bash
python3 scripts/validate_meshpay_experiment.py \
  --run-dir results/conditional_liveness/E2/B2/seed_20 \
  --strict
```

New CLI is **proposed**, not yet available. Required output fields:

```json
{
  "schema_version": 1,
  "run_id": "E2-B2-seed20",
  "validation_status": "PASS",
  "checks": {
    "artifact_completeness": "PASS",
    "actual_config_matches_manifest": "PASS",
    "signature_and_quorum_invariants": "PASS",
    "contact_trace_consistency": "PASS",
    "byzantine_policy_triggered": "PASS",
    "censoring_and_denominator": "PASS",
    "attack_cleanup": "PASS"
  },
  "invalid_reason": null,
  "failed_assertions": [],
  "experiment_results_are_not_inferred_from_validation": true
}
```

This JSON is a **schema example**, not a claim of a completed run. It must be generated from actual artifacts.

### 11.4 Specific deterministic test fixtures

| Fixture | Expected assertion |
|:--|:--|
| 8 equal-authority weights, threshold > 2/3 | 5 votes invalid, 6 valid; duplicate authority must not increase weight |
| Unequal weights | Certificate valid **only** when signed distinct weight ≥ actual `q_e` |
| Two orders same `(payer,sequence)` | Correct authority does not approve both; test conflict detection |
| No temporal forward path | Ideal physical request–response feasibility false |
| Forward path exists, no return path | Correct approval may be emitted, certificate not reachable by deadline |
| Contact shorter than transmission requirement | Hop unavailable for complete bundle transfer under full-message contact assumption |
| Two successive contacts | Time-respecting two-hop path possible even if no instantaneous end-to-end path exists |
| Byzantine relay on unique cut | Targeted transit bundles suppressed; no implicit physical link deletion |
| Malicious policy on non-transit local bundle | Does not suppress local creation/delivery if policy is explicitly transit-only |
| Drop request only | Approvals and unrelated bundle types not accidentally filtered |
| Drop approval only | Authorities may sign, collector does not receive targeted approvals |
| Bundle TTL expired | Cannot contribute a late signature to on-time certification; expiry logged |
| Run ends before deadline | Proper right-censoring or invalid for fixed-horizon numerator, not counted as ordinary failure without stated rule |
| Attack never triggers | Intended attack treatment marked INVALID, not resilient |
| After attack cleanup | No stale relay fault policies or iptables rules |

### 11.5 Regression and implementation tests

Preserve and execute repository tests, including the pre-existing `tests/test_authority_isolation*.py` and `tests/test_dtn_exchange_performance.py` suites. Add explicit tests for `refactor equivalence` of normalized config/metrics outputs, seed reproduction, policy filtering, contact metrics, signers and weights, per-run validator, plot input selection, and actual Mininet cleanup. Never weaken an assertion to pass a test without explaining the intentional change.

### 11.6 Experimental integrity and failures

Keep all failed/invalid-run artifacts with diagnostics. A script should stop the dependent matrix stage when a required baseline gate fails; a full noncritical batch can continue collecting data but must quarantine invalid runs from aggregation and show counts. Never silently rerun with different hidden parameters. Every corrected run receives a new run ID with provenance and links to the invalid predecessor.

## 12. Figures and tables for the scientific paper

| Figure | X-axis / grouping | Y-axis | Scientific claim supported | Critical controls |
|:--|:--|:--|:--|:--|
| F1: Mobility vs certification | Speed band | `P_q(120s)` ± 95% CI | Mobility-induced temporal contact constraints | Same workload/weights/topology family |
| F2: Completion survival | Time since payment creation | Probability quorum *not yet* reached | Unfinished payment outcomes retained | Right-censoring, same observation tails |
| F3: Byzantine relay placement | Number of malicious relays; random vs strategic | `P_q(120s)` | Topological position matters | Actual bridge and transit exposure |
| F4: Cumulative quorum weight | Time since order creation | `R_e(O,t)` plus `q_e` threshold | Correct authority weight exists but approvals do not arrive | Pre-declared order choice; raw signature events |
| F5: Protocol stage funnel | Created, delivered, signed, returned, certified | Fraction of eligible orders | Where selective suppression breaks completion | Request vs response separation |
| F6: Combined heatmap | Speed × attack severity | Mean `P_q(120s)` | Interaction of mobility and adversary | Paired seeds and same traffic |
| F7: Attack recovery (optional) | Relative time / pre-during-post | Completion rate, backlog, reachable correct weight | Conditional recovery, not instant restoration | Attack start/stop confirmed |

**Table 1:** Actual emulation parameters and versions, including propagation model, physical interface/SSID/channel configuration, `wmediumd`, area, speed, range, authority weights and quorum, offered load, TTL, buffers, attack modes, seeds, timing windows.

**Table 2:** Scenario-level mean `P_q(120s)`, CI, median TTQ (with censoring context), actual attack suppression count, physical two-way feasibility summary, and pass/invalid-run counts. For H2, include **paired** difference vs control and interval.

**Figure generation:** Save source plotting scripts and machine-readable CSV/JSON. Use no externally generated or synthetic curves as experimental results. For paper-ready graphs, explicitly note confidence interval type and number of independent seeds in captions. All legend labels should name the tested interventions, not conjectured mechanisms.

## 13. Threats to validity and limits of inference

1. **Connectivity realism:** 20–30 m range in large square deployments is sparse; deliberately clustered baselines are controlled stress networks rather than unbiased real-world city mobility traces.
2. **Wireless modeling:** Mininet-WiFi, wmediumd, shadowing, and TCP assumptions do not automatically reproduce real interference, Bluetooth, physical propagation, or device energy limits. Report which emulator models were actually active.
3. **Attacker model:** Strategic placement in a known topology is a worst-case controlled attack; future-contact-aware placement would be an omniscient adversary and must be labeled.
4. **Temporal feasibility model:** Offline oracle based on idealized contact traces may overestimate what limited-copy Spray-and-Wait can deliver with contention, buffer limits, and opportunistic scheduling.
5. **Non-synchrony:** Real emulation clocks are used to measure, not to give protocol participants a globally synchronized clock.
6. **Deadline vs eventual liveness:** `P_q(120s)` measures bounded operational completion, not whether the order would *eventually* complete under infinite patience.
7. **Safety:** Passing observed certificate-consistency checks is not a mathematical proof; the paper's quorum-intersection theorem relies on explicit signature, persistent binding, epoch and fault-bound assumptions.
8. **Statistical dependence:** Payments in one seed are correlated. Repeated runs and paired seed-level analysis are required.
9. **Weight changes:** Adaptive weights can confound a communication study; freeze or separately model epochs and document each order's descriptor.
10. **Treatment confounding:** Endpoint packet drops, physical link cuts, and malicious transit filtering are different faults; do not collapse them into one “Byzantine loss” category. Account evidence is held valid rather than experimentally manipulated.
11. **Reproducibility:** Host and kernel scheduling can introduce drift despite identical seeds. Keep observed contact traces, CPU load, code SHA, validation reports, and actual run configs.
12. **Different SSIDs:** Multiple SSIDs alone do not imply cross-domain forwarding. If used, explicitly implement or demonstrate inter-domain relay paths and verify matching medium/channel settings.

## 14. Implementation/refactoring plan and exit criteria

**Phase A — Audit:** Run existing tests, inspect actual code/manuscript gap, calibrate topology; output audit. **Exit:** a documented no-attack benchmark and known limitations.

**Phase B — Refactor before new features:** Split configuration, scenario building, attack lifecycle, event collection, metric normalization and plotting while retaining CLI/backward compatibility. **Exit:** existing tests and an equivalence smoke scenario PASS.

**Phase C — Instrument:** Implement precise contacts, forwarding/approval events, per-epoch weight snapshots, and offline temporal feasibility diagnostics. **Exit:** deterministic fixture tests and no-attack trace validation PASS.

**Phase D — Attacker:** Add message-selective malicious transit policies with replayable seeds and controlled topology selection. **Exit:** policy unit tests, transport integration, actual attack activation and cleanup smoke checks PASS.

**Phase E — Calibrate and execute scenarios:** E0 → E1 → E2 → E3 → E4. **Exit per run:** its `validation_report.json` is PASS; invalid scenarios quarantined, bugs documented and rerun with provenance.

**Phase F — Aggregate and interpret:** Only PASS runs, paired seeds, 95% CIs, all required raw logs and figures. **Exit:** documented per-hypothesis evidence plus null/negative findings, limitations, and paper-ready methods/results sections with truthful measured values.

### Suggested repository deliverables

```text
docs/experiment_implementation_audit.md
docs/refactor_report.md
docs/EXPERIMENT_PROGRESS.md
docs/MESHPAY_CONDITIONAL_LIVENESS_EVALUATION.md
attacks/byzantine_relay.py                # proposed
meshpay/benchmark/scenarios.py           # proposed
meshpay/benchmark/events.py              # proposed
meshpay/benchmark/temporal_oracle.py     # proposed
meshpay/benchmark/validation.py          # proposed
scripts/validate_meshpay_experiment.py   # proposed
scripts/run_conditional_liveness.py      # proposed
scripts/plot_conditional_liveness.py     # proposed
tests/test_byzantine_relay.py             # proposed
tests/test_temporal_oracle.py             # proposed
tests/test_experiment_validation.py      # proposed
tests/test_refactor_regression.py         # proposed
results/conditional_liveness/            # generated, immutable per run
```

Files marked *proposed* are a suggested architecture, not a statement about existing repository files. Adapt to existing abstractions rather than adding duplicate packages.

## 15. Minimum defensible manuscript contribution

The paper's empirical message should be precise: **quorum intersection protects conflicting-certificate safety under stated authority assumptions, but it does not ensure that correct approval weight can be collected in a Byzantine time-varying network.** We empirically examine two distinct obstacles and their interaction: (1) mobility creates/shortens temporal contacts and (2) Byzantine transit relays can suppress messages even when physical contacts exist. The experiments directly observe certification probability and correct approvals returning to the collector. Correct authority account evidence is prepared as a control, not manipulated; this evaluation does **not** experimentally establish the effect of missing funding or predecessor certificates. The formal model retains application-level validation assumptions, but our emulation isolates communication-induced liveness limitations.

### Paper-ready experimental goals paragraph (adapt after parameters are verified)

> We evaluate the conditional liveness of MeshPay under mobility and Byzantine relay interference using Mininet-WiFi and store-carry-forward DTN routing. The experiments separate failures caused by short or infrequent wireless contacts from those caused by intermediate nodes that deliberately suppress payment requests or authority approvals. For each scenario, we measure deadline-bounded certificate completion, time to weighted quorum, and the correct approval weight received by the payer. We additionally trace the request, authority-validation, and response stages to identify the source of incomplete quorums. Every experiment uses recorded parameters and seeded mobility/workload configurations, and is subjected to automated configuration, trace, safety-invariant, and attack-effectiveness checks before its results are included in the analysis.

*Do not fill a Results section with numbers until measured runs have passed scientific validation.*
