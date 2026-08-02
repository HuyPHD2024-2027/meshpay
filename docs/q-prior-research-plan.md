# Q-PRIOR Research and Implementation Plan

## Working title

**Q-PRIOR: Quorum-Pivotal Opportunistic Routing for Authenticated Threshold Tasks in Delay-Tolerant Networks**

## 1. Research objective

Design, implement, and evaluate a DTN routing protocol that allocates contact capacity according to the marginal probability of completing an authenticated weighted threshold task, rather than the probability of delivering an individual bundle.

MeshPay will be the primary implementation and security-sensitive case study. The protocol and formal model must remain general enough to support other threshold-completion applications, such as threshold signatures, k-of-n approvals, sensor-attestation collection, erasure-coded retrieval, and intermittently connected quorum storage.

The central thesis is:

> Conventional DTN routing optimizes individual message delivery. Q-PRIOR optimizes the marginal probability of completing an authenticated weighted threshold object over temporal request-response paths.

## 2. Novelty boundary

### Established ideas that Q-PRIOR builds upon

- Epidemic routing provides redundancy through uncontrolled replication.
- Spray-and-Wait bounds the number of replicas.
- PRoPHET estimates destination-specific delivery predictability.
- RAPID treats DTN routing as resource allocation and ranks packets by marginal utility per resource.
- DTN multicast routes messages toward multiple destinations.
- Classical quorumcast connects a source to at least a required subset of destinations.
- Byzantine quorum systems define intersecting subsets sufficient for safe operation.

### Proposed original contribution

Q-PRIOR combines these areas through a new first-class objective:

1. Progress belongs to a task composed of multiple authenticated contributions, not to one bundle.
2. Contributors may have different voting weights.
3. The usefulness of a contributor changes as contributions are collected.
4. A useful action requires both request delivery and response return to a collector.
5. Forwarding and replication are selected by incremental threshold-completion probability per unit of contact capacity.
6. Completion state cancels or suppresses obsolete transmissions.

The paper must not claim that marginal-utility routing, adaptive replication, fair scheduling, congestion awareness, or custody acknowledgement are independently new. Their role is to support the threshold-completion objective.

Before claiming that Q-PRIOR is the first such protocol, conduct a systematic literature review covering application-aware DTN routing, DTN anycast and multicast, manycast/quorumcast, workflow and task-completion routing, threshold-signature communication, Byzantine quorum systems, and utility-based DTN scheduling.

## 3. General problem formulation

Define an authenticated threshold task as:

$$
\mathcal{T}_x = (\mathcal A_x, \{w_a\}, Q_x, S_x, c_x, d_x, \tau_x),
$$

where:

- $\mathcal A_x$ is the eligible contributor set;
- $w_a$ is contributor $a$'s weight;
- $Q_x$ is the completion threshold;
- $S_x$ is the set of contributions verified by the collector;
- $c_x$ is the contribution collector;
- $d_x$ is the final result recipient, if different from the collector;
- $\tau_x$ is the remaining deadline.

The task completes when:

$$
\sum_{a\in S_x} w_a > Q_x.
$$

The formal optimization problem is **Online Weighted Round-Trip Quorum Routing in Temporal Networks**:

> Given stochastic or scheduled temporal contacts, finite contact capacity, finite buffers, task deadlines, weighted contributors, and authenticated progress, choose forwarding and replication actions that maximize threshold-task completion while controlling transmission cost.

The classical static, unweighted, one-way quorumcast problem should be used for the complexity relationship, but a formal reduction must be written rather than merely asserting NP-hardness.

## 4. Minimal Q-PRIOR protocol

The first implementation should contain only the mechanisms required to test the central hypothesis.

### 4.1 Authenticated task descriptor

Create a generic descriptor independent of MeshPay transaction classes:

```text
task_id
task_type
committee_epoch
collector
final_recipient
contributors_and_weights
threshold
verified_contributor_bitmap
verified_weight
progress_version
proof_references
creation_time
deadline
replication_budget
```

The descriptor must distinguish immutable authenticated fields from mutable local routing state. A progress digest alone is insufficient because a router needs to know which contributors remain missing.

Progress received from another node may influence scheduling only when supported by actual authenticated contributions or a verifiable collector summary. Stale state is allowed, but routing decisions must remain conservative.

### 4.2 Round-trip contribution probability

For relay $i$, contributor $a$, collector $c$, and remaining time $\tau$, estimate:

$$
p_{i,a,c}(\tau) =
\Pr[\text{request reaches }a \land
\text{authenticated response reaches }c
\text{ before }\tau].
$$

The first estimator should be transparent and lightweight. Candidate inputs are:

- encounter frequency and inter-contact time;
- contact duration and observed goodput;
- custody-transfer success and failure;
- authenticated response-return observations;
- buffer-drop history;
- remaining deadline.

Use an EWMA or Beta reliability model with a lower-confidence estimate. Do not assume that request and response delivery are independent without explicitly labeling the result an approximation.

Federated encounter learning is a later estimator replacement and ablation, not part of Q-PRIOR's initial novelty claim.

### 4.3 Threshold-completion probability

For small committees, calculate estimated completion probability with a weighted dynamic program over missing contributors.

Because contributor outcomes can share relays and contacts, denote the result by $\widehat P_x^Q$. Investigate correlation penalties or bounds based on shared path/contact groups.

### 4.4 Marginal action utility

For a feasible forwarding or replication action $e=(j,a)$, calculate:

$$
\Delta \widehat P_x^Q(e) =
\widehat P_x^Q(\text{state after }e)
- \widehat P_x^Q(\text{current state}).
$$

Rank actions initially using:

$$
U_x(e) =
\frac{\Delta \widehat P_x^Q(e) C_e D_e H_x}
{\operatorname{expectedBytes}(e)},
$$

where $C_e$ is estimator confidence, $D_e$ is path diversity, and $H_x$ is bounded deadline urgency.

Keep the first scoring function small and interpretable. Add congestion and attack-specific terms only through controlled ablations.

### 4.5 Budgeted replication

Do not use a single-copy-success formula as the main allocation rule. Allocate copies to relay-contributor actions according to marginal threshold gain:

$$
\max_{E'\subseteq E} \widehat P_x^Q(E')
\quad\text{subject to}\quad
\sum_{e\in E'} cost(e) \le B_x.
$$

Implement a greedy marginal-gain-per-byte heuristic first. Retain a strict per-task replication limit and hop limit so resource consumption is bounded.

### 4.6 Completion cancellation

After threshold completion, distribute authenticated completion summaries or tombstones to suppress obsolete request and response copies. Cancellation is eventual rather than instantaneous in a DTN. Tombstones require their own lifetime and storage bound.

## 5. Attack-resilience extensions

Implement these only after the minimal protocol has demonstrated a benefit over quorum-oblivious routing.

### Targeted load

- Authenticate the task origin before admission.
- Apply bounded admission per registered payer or credential.
- Schedule origins with deficit round-robin.
- Rank by Q-PRIOR utility within each origin's allocation.
- Reserve some contact capacity for authenticated responses and completed objects.

Do not claim Sybil resistance unless payer identities are tied to an externally scarce credential or admission resource.

### Packet loss and malicious forwarding

- Keep custody until acknowledgement.
- Use lower-confidence reliability estimates.
- Maintain non-zero exploration.
- Prefer weakly correlated relays.
- Distinguish custody acceptance from authenticated useful progress.
- Evaluate random, bursty, correlated, grayhole, and selective-response loss.

### Authority isolation

Use three operational modes:

- **Normal:** estimated threshold remains reachable and congestion is low.
- **Stressed:** estimated threshold remains reachable but loss or congestion is high.
- **Estimated-quorum-unavailable:** current evidence does not support completion before the deadline.

The last mode should bound admission and replication, retain a fair bounded backlog, preserve contributions, and continue low-rate exploration. It must not claim that quorum is objectively impossible based only on local reachability estimates.

## 6. Correctness and analysis work

### Safety preservation

Prove that Q-PRIOR is a refinement of the underlying certificate protocol: forwarding may duplicate, reorder, delay, or discard bundles, but it cannot create a valid authority contribution. Consequently, unchanged signing and certificate-validation rules preserve MeshPay safety.

This is a routing-safety preservation theorem, not a new Byzantine consensus theorem.

### Conditional liveness

Avoid defining liveness only through instantaneous reachable voting weight. State it using:

- correct contributors whose combined weight exceeds the threshold;
- time-respecting request and response paths;
- sufficient cumulative contact capacity before expiration;
- admitted load below long-run service capacity;
- recurring fair service for every admitted task;
- non-zero exploration.

### Bounded resource consumption

Prove a bound using maximum replicas, hop limit, bundle lifetime, and preservation storage. Include control-state and tombstone overhead in the bound.

### Approximation analysis

Study:

- error introduced by stale progress summaries;
- error from assuming independent contributor outcomes;
- correlation penalties based on shared relays or contact communities;
- greedy allocation relative to an offline optimal solution on small traces.

## 7. MeshPay implementation plan

Preserve Epidemic, Spray-and-Wait, and PRoPHET as unchanged baselines. Implement Q-PRIOR as a new router using the shared DTN transport and exchange layer.

### Phase A: State and instrumentation

1. Define a generic `ThresholdTaskDescriptor` and serialization format.
2. Implement a MeshPay adapter that converts committee snapshots, transfer orders, votes, and confirmations into task descriptors and progress updates.
3. Add stable task and logical-item metadata to bundles.
4. Record every utility input, decision, custody result, progress update, and cancellation event.
5. Add offline analysis that reconstructs the Q-PRIOR decision for a completed benchmark.

### Phase B: Deterministic scoring core

1. Implement weighted threshold probability dynamic programming.
2. Implement contributor pivotality and marginal-gain tests.
3. Add a deterministic/mock probability provider for unit tests.
4. Test equal, heterogeneous, already-complete, impossible, stale-state, and epoch-mismatch cases.

### Phase C: Router integration

1. Add `dtn/qprior.py` as a separate routing protocol.
2. Reuse existing discovery, exchange, backoff, byte limits, and stores.
3. Add per-contact Q-PRIOR action selection.
4. Add replication-token custody semantics.
5. Add progress summaries and completion tombstones.
6. Add configuration and benchmark-matrix support for `q-prior`.

### Phase D: Batch compatibility

Current MeshPay batching can place multiple logical payments inside one physical bundle while exposing only the first item's outer routing hints. Resolve this before performance claims by either:

- batching only logical items with compatible task state and priority; or
- including compact routing metadata for every inner item and supporting partial selection/repacking.

Measure both physical bundle reduction and logical task progress. Do not treat lower bundle injection alone as improved service capacity.

### Phase E: Reliability and diversity

1. Add locally observed request-return estimates.
2. Add Beta lower-confidence reliability.
3. Add bounded exploration.
4. Add simple path/contact-group diversity.
5. Compare predicted completion probability with observed completion.

### Phase F: Attack extensions

1. Add authenticated-origin deficit round-robin.
2. Add reserved response/certificate capacity.
3. Add estimated-quorum-unavailable preservation mode.
4. Add burst loss, grayhole, and selective-response attack models.

## 8. Evaluation plan

Use two complementary evaluation tiers.

### Tier 1: MeshPay emulation

Purpose: validate integration, certificate behavior, attack response, and real implementation overhead.

Start with 7 equal-weight authorities because it provides a clear threshold boundary:

- one isolated leaves $6/7$ reachable;
- two isolated leave $5/7 > 2/3$;
- three isolated leave $4/7 < 2/3$.

Then evaluate heterogeneous authority weights.

Use only transport-valid baselines with successful authority delivery and non-zero confirmation. Separate offered, admitted, signed, confirmed, and accepted throughput.

### Tier 2: General temporal-DTN evaluation

Purpose: demonstrate that Q-PRIOR is a general routing contribution rather than a MeshPay-specific scheduler.

Use a simulator or trace-driven harness with:

- pedestrian/community contacts;
- vehicular contacts;
- scheduled contacts;
- sparse temporal connectivity;
- correlated partitions and regional loss;
- larger networks and 7–20 contributors.

Include at least one non-payment authenticated threshold workload.

### Baselines

- Epidemic;
- Spray-and-Wait;
- PRoPHET;
- MaxProp, if implemented faithfully;
- RAPID;
- weight-only priority;
- deficit-only priority;
- quorum-oblivious RAPID with the same estimator, buffers, scheduler, and byte limits;
- Q-PRIOR.

Quorum-oblivious RAPID is the most important conceptual baseline because it isolates threshold-completion utility from ordinary resource control.

### Attack matrix

- random loss;
- bursty Gilbert-Elliott loss;
- correlated regional loss/jamming;
- grayhole relays;
- selective dropping of authenticated responses;
- valid targeted payment load;
- authority isolation below and above the threshold boundary;
- combined load and isolation;
- equal and concentrated authority weights.

### Primary metrics

Task-level metrics:

- threshold completion ratio;
- time to threshold;
- deadline success;
- recovery time;
- restored-backlog completion;
- useful authenticated contributions per completed task.

Network metrics:

- bytes and transmissions per completed task;
- duplicate and obsolete transmission ratios;
- buffer drops;
- control and tombstone overhead;
- contact-capacity utilization;
- energy proxy.

Security and fairness metrics:

- honest completion throughput during attack;
- attacker-to-honest resource ratio;
- Jain fairness between authenticated origins;
- traffic wasted toward isolated contributors;
- grayhole detection and recovery time;
- false isolation/preservation-mode rate.

Use Kaplan-Meier curves or restricted mean time to threshold for run-end and deadline-censored tasks. Do not report latency calculated only from the small subset of successful tasks.

### Statistical procedure

- Use at least 20 paired seeds where affordable.
- Reuse identical mobility, loss, workload, and attack seeds across protocols.
- Report bootstrap 95% confidence intervals and effect sizes.
- Report median and tail latency.
- Publish configuration, raw events, analysis scripts, and exclusions.

## 9. Ablation plan

Evaluate Q-PRIOR:

- without weighted pivotality;
- without transaction-wide progress;
- with one-way rather than round-trip estimates;
- without adaptive replication;
- without diversity;
- using estimator mean rather than lower confidence;
- without completion tombstones;
- without fair scheduling;
- without preservation mode;
- using EWMA versus federated encounter prediction;
- using equal cardinality versus weighted thresholds.

Each ablation must be connected to a specific hypothesis and metric.

## 10. Research questions

- **RQ1:** Does threshold-completion utility reduce time to threshold and bytes per completed task compared with per-bundle routing utility?
- **RQ2:** How much benefit comes from weighted pivotality compared with weight-only and deficit-only routing?
- **RQ3:** How robust is Q-PRIOR to stale or incomplete distributed progress state?
- **RQ4:** Can budgeted diverse replication preserve completion under correlated loss without Epidemic-level overhead?
- **RQ5:** Does authenticated fair scheduling protect honest threshold tasks under valid targeted load?
- **RQ6:** Does preservation mode reduce wasted traffic and accelerate recovery after contributor connectivity returns?
- **RQ7:** Does the protocol generalize from MeshPay certificates to other authenticated threshold tasks?

## 11. Publication milestones

### Milestone 1: Literature and formal model

Deliverables:

- systematic related-work matrix;
- formal task and temporal-network model;
- precise objective and constraints;
- complexity reduction;
- safety, liveness, and resource-bound statements.

Exit condition: the novelty claim is clearly separated from RAPID, DTN multicast, classical quorumcast, and Byzantine quorum construction.

### Milestone 2: Q-PRIOR core prototype

Deliverables:

- generic task descriptor;
- MeshPay adapter;
- weighted probability and marginal-utility engine;
- new Q-PRIOR router;
- deterministic unit and integration tests;
- complete decision instrumentation.

Exit condition: controlled tests show that Q-PRIOR selects a missing pivotal contribution over an already represented or low-value contribution.

### Milestone 3: Valid no-attack comparison

Deliverables:

- matched, transport-valid runs;
- load-capacity curves;
- quorum-oblivious RAPID and simple heuristic baselines;
- task completion, latency, and byte-cost results.

Exit condition: Q-PRIOR provides a statistically supported benefit attributable to threshold-aware utility rather than unequal resource controls.

### Milestone 4: Attack-resilience evaluation

Deliverables:

- packet-loss, targeted-load, grayhole, and isolation experiments;
- recovery and backlog analysis;
- fairness and wasted-resource measurements;
- complete ablation study.

Exit condition: claims are stated relative to the correct temporal-capacity and quorum-reachability boundaries.

### Milestone 5: Generality and journal submission

Deliverables:

- trace-driven or simulator-scale results;
- non-payment threshold workload;
- reproducibility package;
- manuscript with limitations and threat-to-validity sections.

Exit condition: the contribution is demonstrated as a general DTN routing abstraction with MeshPay as the principal case study.

## 12. Claims to avoid until demonstrated

- “The first quorum-aware DTN protocol” without a completed systematic search.
- “Optimal routing” when using approximate probabilities and greedy allocation.
- “Quorum is impossible” based solely on local reachability estimates.
- “Byzantine-resilient routing” based only on random `iptables` loss.
- “Sybil-resistant fairness” without a scarce authenticated identity mechanism.
- “Recovered after attack” when throughput returns but the attack backlog does not drain.
- “Improved capacity” based only on fewer physical bundles.
- General DTN claims based only on a static full-range mesh emulation.

## 13. Immediate next actions

1. Build the systematic related-work matrix and finalize terminology.
2. Write the formal temporal threshold-task problem and assumptions.
3. Specify the authenticated progress descriptor and trust model.
4. Implement and test the weighted completion-probability engine independently of routing.
5. Define the quorum-oblivious RAPID, weight-only, and deficit-only baselines.
6. Add Q-PRIOR as a separate router without altering existing routing semantics.
7. Run small deterministic scenarios before attack experiments.
8. Validate in MeshPay, then extend to trace-driven general DTN evaluation.
