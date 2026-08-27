# MeshPay Safety, Liveness, and Routing Verification Plan

## 1. Purpose

This document defines a research plan for combining formal verification with MeshPay emulation evidence. It covers the payment protocol, weighted Byzantine quorum logic, authority isolation, and the following DTN routing protocols:

- Epidemic;
- Spray-and-Wait;
- PRoPHET;
- Q-PRIOR, the proposed quorum-pivotal routing protocol.

The intended research claim is not that emulation proves correctness or that formal verification predicts real throughput. The two methods answer different questions:

| Method | Question answered |
|---|---|
| Formal specification and model checking | Can a bad state or non-progress execution exist under the stated model and assumptions? |
| Trace conformance checking | Did an implementation execution follow a behavior allowed by the formal model? |
| Emulation | How often, how quickly, and at what network cost does the implementation make progress under realistic resource constraints? |

The central methodology is:

> Formally verify protocol safety for every routing schedule, formally characterize routing-specific conditional liveness, and use emulation traces to validate model fidelity and quantify performance and recovery.

## 2. Research objectives

1. Specify MeshPay's weighted payment-certificate protocol independently of any routing algorithm.
2. Verify that routing cannot violate payment safety when cryptographic validation and authority-signing rules remain unchanged.
3. Identify the exact temporal-connectivity, fairness, capacity, TTL, and buffer assumptions required for liveness under each routing protocol.
4. Formally distinguish quorum impossibility from routing or congestion failure.
5. Verify Q-PRIOR-specific resource bounds, progress-state integrity, replication, fairness, and recovery behavior.
6. Connect formal actions and state variables to actual MeshPay events and completed emulation artifacts.
7. Use formal counterexamples to generate implementation tests and emulation scenarios.
8. Produce a reproducible verification and experimental artifact suitable for a journal submission.

## 3. Verification philosophy

### 3.1 Safety is routing-independent under explicit assumptions

Routing may delay, duplicate, reorder, replicate, or drop messages. It must not be able to:

- forge payer signatures;
- forge correct-authority votes;
- change the transfer covered by a signature;
- change a vote's epoch, weight, or committee snapshot without invalidating it;
- cause a correct authority to sign two conflicting orders for the same payer sequence.

Under those assumptions, all routing protocols should refine the same payment safety specification. Routing affects which safe outcome is reached and when, not which certificates are valid.

### 3.2 Liveness is conditional and routing-specific

No DTN routing protocol can provide unconditional payment completion under arbitrary partitions, finite TTLs, finite buffers, unlimited offered load, or permanently unfair scheduling.

Every liveness theorem must state its assumptions explicitly:

- correct responsive authority weight;
- time-respecting request paths to authorities;
- time-respecting response paths to the collector;
- contact capacity before bundle expiry;
- buffer availability or a safe admission bound;
- routing and process fairness;
- offered admitted load below long-run service capacity;
- recovery duration sufficient to serve the retained backlog.

### 3.3 Formal verification and emulation must remain separate evidence

Formal model checking explores all behaviors of a finite abstraction. It does not prove that the Python implementation, operating system, TCP stack, wireless model, or attack scripts exactly implement that abstraction.

Emulation demonstrates implementation behavior for sampled configurations and seeds. It cannot prove universal safety or liveness.

The journal should report the two forms of evidence separately and connect them through trace conformance and model-based tests.

## 4. Proposed verification toolchain

### 4.1 Primary tool: TLA+ and TLC

Use TLA+ to define the distributed state machines, routing nondeterminism, temporal properties, and fairness assumptions. Use TLC for explicit-state checking of both safety and liveness on finite configurations. TLA+ is designed for concurrent and distributed systems, and TLC supports safety and liveness checking ([TLA+ tools](https://lamport.azurewebsites.net/tla/tools.html), [Specifying Systems](https://lamport.azurewebsites.net/tla/book.html)).

TLA+ is the primary tool because MeshPay liveness depends on temporal behavior: messages may remain pending for many steps, contacts appear and disappear, and fairness determines whether enabled actions eventually execute.

### 4.2 Supplementary tool: Apalache

Use Apalache for symbolic bounded checking and inductive-invariant work when TLC encounters state explosion. Apalache translates TLA+ verification conditions to SMT, but bounded checking covers only executions up to the selected bound. Absence of a bounded counterexample is not an unbounded liveness proof ([Apalache documentation](https://apalache-mc.org/docs/apalache/index.html), [symbolic model checking](https://apalache-mc.org/docs/tutorials/symbmc.html)).

Recommended division:

- TLC: safety, deadlock, and liveness under fairness on small finite models;
- Apalache: larger weighted configurations, bounded attack traces, and inductive safety invariants;
- TLAPS only if a journal reviewer or state explosion requires a machine-checked general proof beyond finite model checking.

### 4.3 Optional cryptographic layer: Tamarin

The initial TLA+ model should treat signatures as unforgeable symbolic objects. If the paper makes claims about replay, impersonation, key compromise, or adversarial protocol messages, add a separate Tamarin model. Tamarin models protocol roles and adversarial knowledge using multiset rewriting and can reason over arbitrarily interleaved protocol sessions ([Tamarin manual](https://tamarin-prover.com/manual/master/book/001_introduction.html)).

Do not model cryptographic primitives in both TLA+ and Tamarin at full detail. Use:

- Tamarin for authentication, replay, and symbolic adversary claims;
- TLA+ for payment state, weighted quorum, routing, isolation, and temporal liveness.

### 4.4 Implementation bridge

Add a Python trace normalizer and property monitor that:

1. reads `payment.log`, router event logs, `authority_reachability.jsonl`, and benchmark metadata;
2. maps implementation events to formal actions;
3. reconstructs abstract states;
4. checks executable invariants on every trace prefix;
5. emits a TLC-compatible trace where practical.

TLC trace validation can relate recorded implementation states to specification states, providing a useful conformance bridge ([TLA+ trace validation](https://docs.tlapl.us/using%3Atlc%3Atrace_validation)).

## 5. Scope and trust model

### 5.1 Participants

- payers;
- recipients;
- authorities;
- certificate collectors;
- DTN relays;
- an adversarial environment controlling contacts and message scheduling.

### 5.2 Authority faults

Model correct and Byzantine authorities separately.

A correct authority:

- validates payer signature, balance, and sequence;
- signs at most one order for a payer sequence;
- binds its vote to the transfer, authority identity, epoch, weight, total weight, and committee digest;
- applies only valid quorum certificates.

A Byzantine authority may sign conflicting or arbitrary orders. Its combined voting weight must remain strictly below one third of the relevant epoch's total voting weight for the main safety theorem.

### 5.3 Relay faults

A Byzantine or faulty relay may:

- delay, duplicate, reorder, replay, or drop bundles;
- accept custody and then drop a bundle;
- provide false mutable routing hints;
- selectively suppress requests, responses, or confirmations.

It may not forge payer or correct-authority signatures. Q-PRIOR must never treat an unauthenticated progress hint as a valid vote.

### 5.4 Isolation and packet loss

Authority isolation is a change in temporal communication availability, not automatically a Byzantine authority fault. Keep these quantities distinct:

$$
W_B(e) = \text{Byzantine authority weight in epoch }e,
$$

$$
W_R(t,e) = \text{correct responsive authority weight temporally reachable at time }t.
$$

Safety assumption:

$$
3W_B(e) < W(e).
$$

Fresh-task quorum feasibility requires more than:

$$
3W_R(t,e) > 2W(e).
$$

It also requires time-respecting request-and-response paths and sufficient service capacity before expiry.

The merged authority-isolation controller currently records weighted reachable power but also enforces a cardinality constraint on the number of isolated authorities. Formalization must distinguish the weighted Byzantine fault bound from the cardinality experiment guard; they are not equivalent for heterogeneous weights.

## 6. Layered formal specification

Create a new repository area:

```text
formal/
  README.md
  tla/
    MeshPayTypes.tla
    WeightedQuorum.tla
    MeshPayCore.tla
    DTNNetwork.tla
    AuthorityIsolation.tla
    RoutingPolicy.tla
    EpidemicRouting.tla
    SprayAndWaitRouting.tla
    ProphetRouting.tla
    QPriorRouting.tla
    MeshPayProperties.tla
    models/
  traces/
    normalize_meshpay_trace.py
    check_trace_invariants.py
  tamarin/
    MeshPayAuthentication.spthy
  tests/
```

### 6.1 `MeshPayTypes.tla`

Define finite abstract sets and records:

- accounts;
- authorities;
- nodes;
- orders;
- epochs;
- weights;
- bundles;
- payment phases;
- routing modes.

Cryptographic objects should be represented by constructors and validity predicates rather than real cryptographic operations.

### 6.2 `WeightedQuorum.tla`

Define:

- immutable epoch snapshots;
- authority membership and weight lookup;
- distinct valid signers;
- strict weighted quorum;
- Byzantine weight bound;
- quorum intersection within an epoch;
- allowed epoch transitions.

The model must examine cross-epoch safety. Two certificates built from different weight snapshots do not automatically have a weighted intersection. The verification must establish which MeshPay state rule prevents a correct authority from signing conflicting same-sequence orders across epoch changes, or identify the need for an explicit epoch-transition protocol.

### 6.3 `MeshPayCore.tla`

Model the payment phases:

1. payer creates and signs `TransferOrder`;
2. request reaches an authority;
3. authority validates and signs;
4. `SignedTransferOrder` reaches the collector;
5. collector verifies distinct weighted votes;
6. collector creates `ConfirmationOrder`;
7. confirmation reaches recipient and authorities;
8. local states apply the confirmed transfer.

Represent duplicate, replayed, delayed, and reordered messages explicitly.

### 6.4 `DTNNetwork.tla`

Define the common network abstraction independently of routing:

- time-varying contact relation;
- per-contact capacity;
- node buffers;
- bundle creation and expiry;
- send, receive, store, forward, drop, and prune actions;
- duplicate suppression;
- custody metadata;
- attack-controlled contact loss;
- restoration.

Use a logical clock or discrete contact rounds. Do not attempt to duplicate Linux, TCP, or Mininet internals in the formal model.

### 6.5 Routing modules

Each routing protocol instantiates only candidate selection, replication state, and scheduling. Payment validation stays in `MeshPayCore.tla`.

This separation enables the routing-transparency theorem:

> Every execution produced by a routing module projects to a behavior allowed by the abstract MeshPay safety specification.

## 7. Safety properties

### S1. Certificate validity

Every created or accepted confirmation contains:

- votes from distinct authorities;
- valid authority signatures for the same transfer;
- one committee epoch and digest;
- recorded weights matching that immutable snapshot;
- strict total vote weight greater than two thirds.

### S2. No conflicting certificates

Two distinct transfers with the same payer and sequence number cannot both obtain valid certificates.

This is the primary Byzantine payment safety property.

### S3. Correct-authority non-equivocation

A correct authority never signs two different transfers for the same payer sequence, including across retries, duplicates, and epoch transitions.

### S4. Sequence monotonicity

For each correct authority and payer, the applied sequence number never decreases. An applied confirmation must have a sequence greater than the authority's previous applied sequence.

### S5. Balance safety

For every correct authority state:

- a payer cannot spend more than the locally validated available balance;
- applying a valid transfer preserves sender-plus-recipient value, excluding explicitly modeled fees or mint/burn operations;
- a duplicate confirmation does not debit or credit twice.

Because different nodes may temporarily disagree before reconciliation, do not assert instantaneous global balance equality.

### S6. Epoch integrity

A vote is counted only against its exact immutable epoch snapshot. A mixed-epoch or altered-weight certificate is invalid.

### S7. Routing transparency

No action belonging only to Epidemic, Spray-and-Wait, PRoPHET, or Q-PRIOR changes:

- account balance;
- account sequence;
- authority signing history;
- verified vote set;
- certificate validity.

### S8. Q-PRIOR progress integrity

- unauthenticated `known_vote` or progress hints never contribute weight;
- stale progress may change utility but cannot create a certificate;
- only actual verified votes change verified quorum progress;
- completion tombstones suppress routing state but cannot invalidate an already valid certificate.

### S9. Replication and deduplication safety

Message replication and replay cannot cause multiple economic applications of the same order. Bundle identity and payment identity must remain separate in the model.

### S10. Isolation non-interference with safety

Starting or ending authority isolation changes network reachability only. It cannot change committee membership, voting weights, recorded signatures, or certificate validity.

## 8. Liveness and impossibility properties

### L0. Below-threshold impossibility

For a fresh payment that has no previously collected votes from unavailable authorities, if the total weight of authorities capable of returning new valid votes is at most two thirds, then the payment cannot form a new valid certificate from those authorities alone.

This property must be cohort-aware. A payment that collected pivotal votes before isolation may still complete during isolation.

### L1. Request arrival

If a request remains unexpired, an authority is connected by a recurring time-respecting route, sufficient contact capacity is offered, and the routing policy schedules the request fairly, the authority eventually receives it.

### L2. Vote return

If a correct authority signs, the collector is connected by a recurring time-respecting return route, capacity is sufficient, and signed responses receive fair service, the collector eventually verifies the vote.

### L3. Certificate completion

If correct responsive authorities whose combined weight exceeds two thirds have feasible request-return paths before expiry, and the admitted workload is below service capacity, the payment eventually obtains a certificate.

### L4. Confirmation delivery

If a certificate is created and the recipient and required authorities remain temporally reachable with fair service, the confirmation is eventually delivered and applied once.

### L5. Restoration recovery

After isolation is removed, every retained unexpired admitted payment eventually completes if:

- sufficient correct authority weight becomes temporally reachable;
- post-restoration capacity exceeds continuing admitted load by enough to drain the backlog;
- routing gives the backlog recurring service;
- no required bundle or progress proof was irreversibly dropped.

Throughput returning to its pre-attack value is not sufficient to prove this property. Backlog must converge toward zero.

### L6. Fair admitted service

Under an explicit fair scheduler, no admitted authenticated payer remains continuously enabled but permanently unscheduled.

This property is primarily relevant to Q-PRIOR's proposed per-payer deficit round-robin extension.

### L7. Preservation-mode exit

If Q-PRIOR enters estimated-quorum-unavailable mode and qualifying authority beacons or authenticated progress become observable again, continued exploration eventually causes the node to leave preservation mode.

### L8. Bounded graceful degradation

When quorum completion is temporarily unavailable, Q-PRIOR respects configured bounds on:

- admitted preservation backlog;
- replicas per task;
- hop count;
- tombstone state;
- probe rate.

This is a safety/resource-bound property, not payment liveness.

## 9. Routing-specific verification obligations

### 9.1 Epidemic

Verify:

- a node never intentionally sends a peer a bundle already present in that peer's advertised inventory;
- replication does not affect payment safety;
- eventual delivery under recurring temporal connectivity, unexpired bundles, sufficient buffers, and fair exchanges;
- expected failure of bounded-resource claims unless explicit buffer, TTL, and admission limits are modeled.

Epidemic is the broadest reachability baseline but may lose liveness under congestion because flooding consumes the capacity required by signed responses.

### 9.2 Spray-and-Wait

Verify:

- copy-token conservation;
- every transmitted relay copy receives a positive token count;
- total logical copies never exceed the initial copy budget, except direct-delivery representations explicitly allowed by the model;
- direct delivery remains enabled when a carrier meets the destination;
- conditional liveness only when at least one copy carrier eventually meets or can directly reach the destination.

Do not claim liveness under generic temporal connectivity if the fixed sprayed carriers can permanently miss the destination.

### 9.3 PRoPHET

Verify:

- predictability values remain within their specified range;
- aging and transitive updates respect the formal equations;
- replication does not exceed its configured budget;
- forwarding occurs only for direct delivery or the required predictability improvement;
- payment safety remains independent of predictability claims.

Search explicitly for a liveness counterexample in which a message is stuck at a local predictability maximum although a time-respecting path exists. If found, report PRoPHET liveness as conditional on a monotone-improvement path or add a separately evaluated exploration mechanism.

### 9.4 Q-PRIOR

Verify:

- quorum probability uses only authenticated verified progress for certificate state;
- routing hints affect utility but not certificate validity;
- already represented authorities have zero new vote value unless a retransmission is required for custody/reliability;
- marginal utility is recomputed after progress changes;
- copy-token splitting is atomic with successful custody transfer;
- replication, hop, backlog, and tombstone bounds hold;
- completed tasks suppress obsolete request and response copies without suppressing the completed certificate;
- authenticated-origin scheduling is fair under the stated scheduler assumptions;
- non-zero exploration prevents permanent exclusion caused only by an incorrect reachability estimate;
- preservation mode continues bounded probes and exits after sufficient evidence returns.

For Q-PRIOR, separate three claims:

1. **Safety:** quorum-aware routing cannot create an invalid certificate.
2. **Conditional liveness:** qualifying temporal paths, capacity, fairness, and exploration eventually complete admitted tasks.
3. **Performance hypothesis:** Q-PRIOR completes certificates faster or with fewer bytes than quorum-oblivious routing. Only emulation or simulation can support the third claim.

## 10. Fairness assumptions

Liveness results are meaningless without precise fairness assumptions. TLA+ distinguishes state-machine behavior from fairness requirements, and TLC can check liveness under those assumptions ([TLA+ safety, liveness, and fairness](https://lamport.azurewebsites.net/tla/safety-liveness.pdf)).

Define fairness at the smallest defensible level:

- weak fairness for a continuously enabled local protocol action;
- recurring-contact assumptions for communication actions;
- scheduler fairness across admitted payers or queues;
- no fairness assumption for a permanently isolated or Byzantine relay;
- no assumption that an offered contact has unlimited capacity.

Avoid a global assumption such as “every message is eventually delivered,” because it would assume the main liveness result rather than prove it.

## 11. Finite model configurations

Start with small models that expose quorum intersections and routing failures.

### Model A: Core safety

- 2 payers;
- 2 recipients;
- 4 authorities;
- 1 Byzantine authority;
- 2 conflicting orders at one sequence;
- duplicate and reordered messages;
- 1–2 epochs.

### Model B: Weighted quorum

- 4 or 5 authorities;
- equal and heterogeneous integer weights;
- Byzantine weight below and at the one-third boundary;
- mixed-epoch attempts;
- duplicate votes and forged metadata.

### Model C: Routing

- 4–7 nodes;
- one payer/collector;
- 3–4 authorities;
- short contact schedule;
- small buffers and TTL;
- one payment at first, then two competing payments.

### Model D: Isolation and recovery

- reachable authority weight above, equal to, and below two thirds;
- votes collected before and during isolation;
- isolation restoration;
- backlog with and without spare recovery capacity.

### Model E: Q-PRIOR

- one missing pivotal authority;
- stale and accurate progress summaries;
- correlated relay choices;
- limited replication tokens;
- two authenticated payers competing for one contact;
- preservation mode followed by restored reachability.

Run symmetry reduction where identities are behaviorally equivalent. Increase model sizes only after the minimal counterexamples and invariants are stable.

## 12. Specification-to-code traceability

Maintain a table in `formal/README.md` that is reviewed whenever relevant Python code changes.

| Formal concept | Current implementation location |
|---|---|
| Authority validates and signs one pending transfer | `meshpay/offline/nodes/authority.py::handle_transfer` |
| Authority validates confirmation and advances sequence | `meshpay/offline/nodes/authority.py::_validate_confirmation`, `handle_confirmation` |
| Collector gathers votes and creates certificate | `meshpay/offline/nodes/client.py::handle_signed_transfer` |
| Recipient verifies and accepts certificate | `meshpay/offline/nodes/client.py::handle_confirmation` |
| Vote authentication and strict weighted quorum | `meshpay/offline/quorum.py` |
| Immutable epoch snapshot and rollover | `meshpay/offline/weighted_quorum.py` |
| Bundle expiry, duplicate tracking, and confirmation pruning | `dtn/bundle.py`, `dtn/store.py` |
| Epidemic candidate selection | `dtn/epidemic.py` |
| Spray-and-Wait copy state | `dtn/spray_and_wait.py` |
| PRoPHET predictability and replication budget | `dtn/prophet.py` |
| Authority selection, reachability, cut, and restoration | `attacks/authority_isolation.py`, `attacks/controller.py` |
| Q-PRIOR task and progress semantics | Proposed `dtn/qprior.py` and MeshPay adapter |

The formal specification should follow intended protocol semantics, not blindly copy implementation behavior. Any difference must be classified as:

- abstraction;
- implementation defect;
- specification defect;
- intentionally unsupported behavior.

## 13. Trace-conformance design

### 13.1 Canonical abstract events

Normalize implementation events to:

```text
CreateOrder(order, payer, sequence)
DeliverRequest(order, authority)
SignVote(order, authority, epoch)
ReturnVote(order, authority, collector)
CreateCertificate(order, epoch, signers)
DeliverCertificate(order, node)
ApplyCertificate(order, node)
ContactUp(i, j)
ContactDown(i, j)
DropBundle(bundle, reason)
ExpireBundle(bundle)
StartIsolation(authorities)
EndIsolation(authorities)
EnterPreservation(node)
ExitPreservation(node)
```

### 13.2 Trace sources

- `payment.log` for the payment funnel;
- `benchmark.json` and `benchmark_config.json` for run boundaries and assumptions;
- `authority_reachability.jsonl` for weighted reachability;
- `network_raw.jsonl` for observed interface traffic;
- router logs for forwarding, contact, custody, backoff, and Q-PRIOR decisions;
- `attack_metadata.json` for installed and cleaned attack state.

### 13.3 Runtime invariants

Check on every completed run:

- no certificate appears before sufficient distinct valid-weight votes in the trace abstraction;
- no payer sequence has two distinct accepted certificates;
- accepted certificates were previously created or validly reconstructed;
- applied sequences are monotonic per node;
- isolation changes reachability but not weights or committee digest within an epoch;
- Q-PRIOR never increments verified progress from an unsupported hint;
- copy-token and replication limits hold for Spray-and-Wait and Q-PRIOR;
- event timestamps and phase labels are internally consistent.

A runtime invariant violation is evidence of an implementation/specification mismatch. A successful finite trace check is not a universal proof.

## 14. Counterexample-driven testing

For every TLC or Apalache counterexample:

1. minimize the trace and identify the violated assumption or transition;
2. classify it as a protocol bug, routing limitation, model bug, or expected impossibility;
3. translate it into a deterministic Python unit/integration test;
4. where feasible, convert its contact sequence into an emulation scenario;
5. retain the counterexample and regression test as a paper artifact.

Important counterexamples to search for deliberately:

- conflicting certificates across epoch rollover;
- confirmation accepted with duplicate signer weight;
- a pre-isolation pivotal vote allowing completion below the current reachable threshold;
- signed responses starved behind requests;
- recovery throughput restored but backlog never decreasing;
- Spray-and-Wait copies placed on permanently unhelpful carriers;
- PRoPHET local maximum;
- Q-PRIOR stale progress causing waste but not unsafe confirmation;
- Q-PRIOR preservation mode never exiting;
- TTL expiration breaking a claimed liveness theorem.

## 15. Emulation campaign

### 15.1 Purpose

Use emulation to test whether formal assumptions are realistic and quantify behavior not represented by nondeterministic formal transitions:

- throughput;
- latency and time to quorum;
- packet and byte cost;
- buffer pressure;
- attack recovery time;
- backlog drain;
- estimator accuracy;
- fairness.

### 15.2 Existing authority-isolation evidence

Treat the retained 6 TPS authority-isolation run as the initial implementation case study:

```text
logs/benchmarks/auth_isolation_transport_v2_6tps
results/auth_isolation_transport_v2_6tps_figures
```

Before using it, validate each run from `benchmark_config.json`, `benchmark.json`, `payment.log`, reachability samples, and attack cleanup evidence. Do not infer safety merely because a run completed, or liveness merely because post-attack TPS increased.

### 15.3 Matched protocol matrix

For each routing protocol, use matched:

- topology and mobility/contact seed;
- payment workload and payer population;
- committee and weight epoch;
- buffer, TTL, and contact-capacity settings;
- attack target and timing;
- observation and drain window.

Protocols:

- Epidemic;
- Spray-and-Wait;
- PRoPHET;
- Q-PRIOR;
- quorum-oblivious Q-PRIOR/RAPID-style utility baseline, if implemented.

Scenarios:

- no attack;
- isolation with reachable weight above two thirds;
- exact threshold boundary;
- reachable weight below threshold;
- packet loss;
- targeted valid-payment load;
- combined isolation and load;
- relay grayhole/selective signed-response loss.

### 15.4 Metrics tied to formal properties

| Formal concern | Emulation observation |
|---|---|
| Certificate validity | signer set, epoch, digest, collected weight |
| No conflicting certificates | order, payer, sequence, certificate identity |
| Request liveness | request delivery to each authority |
| Vote-return liveness | authority signing versus signed return to collector |
| Certificate liveness | confirmation creation and censored time to quorum |
| Recipient liveness | confirmation acceptance |
| Isolation boundary | reachable voting power and cohort completion |
| Recovery | time to first confirmation, sustained TPS recovery, backlog drain |
| Fairness | per-payer service and Jain fairness |
| Resource bounds | replicas, forwards, bytes, drops, tombstones, buffer occupancy |
| Q-PRIOR estimator | predicted versus observed contribution/completion probability |

Use Kaplan-Meier or restricted-mean time-to-quorum analysis for unconfirmed/censored payments. Keep confirmation and recipient acceptance separate.

### 15.5 Evidence classification

Every paper table or figure should be labeled as one of:

- formally verified invariant;
- model-checked conditional liveness result;
- formal counterexample/impossibility result;
- trace-conformance result;
- measured emulation result;
- simulation result;
- analytical approximation.

Never present a synthetic curve or one successful trace as formal or empirical proof of general liveness.

## 16. Research questions

- **FV-RQ1:** Does the MeshPay weighted certificate state machine preserve non-conflicting payment safety under arbitrary DTN reordering, duplication, delay, and loss?
- **FV-RQ2:** Are epoch rollover and dynamic voting weights sufficient to preserve same-sequence safety across epochs?
- **FV-RQ3:** What are the weakest temporal-connectivity and scheduling assumptions under which each routing protocol provides payment completion?
- **FV-RQ4:** Can the formal model generate minimal explanations for observed signed-return starvation and post-isolation recovery failure?
- **FV-RQ5:** Does Q-PRIOR preserve MeshPay safety while adding bounded replication, authenticated progress, and fair service?
- **FV-RQ6:** Under which conditions does Q-PRIOR provide stronger conditional liveness than Epidemic, Spray-and-Wait, or PRoPHET?
- **FV-RQ7:** Do implementation traces conform to the verified abstraction, and where do operating-system and resource effects violate its assumptions?
- **FV-RQ8:** Do emulation measurements support Q-PRIOR's performance hypothesis without confusing performance evidence with correctness proof?

## 17. Planned paper contributions

1. A layered formal model of weighted Byzantine payment-certificate collection over a temporal DTN.
2. A routing-transparency result showing that DTN forwarding cannot violate MeshPay certificate safety under explicit cryptographic and authority assumptions.
3. Routing-specific conditional-liveness characterizations and counterexamples for Epidemic, Spray-and-Wait, PRoPHET, and Q-PRIOR.
4. A formal separation of Byzantine voting weight, reachable voting weight, and temporal service capacity during authority isolation.
5. Formal safety and resource-bound verification of Q-PRIOR's authenticated progress, replication, fairness, and preservation mechanisms.
6. A trace-conformance pipeline connecting formal actions to MeshPay emulation events.
7. A paired experimental evaluation of confirmation, time to quorum, resource cost, fairness, and recovery under attacks.

## 18. Execution milestones

### Milestone 0: Claim and assumption ledger

Deliverables:

- glossary of safety, liveness, recovery, confirmation, and acceptance;
- explicit trust and fault model;
- property-to-assumption matrix;
- code-to-spec traceability skeleton.

Exit condition: every proposed theorem and empirical hypothesis has named assumptions and evidence type.

### Milestone 1: Core executable specification

Deliverables:

- `MeshPayTypes.tla`;
- `WeightedQuorum.tla`;
- `MeshPayCore.tla`;
- small TLC models;
- expected counterexample tests with intentionally weakened quorum/signature rules.

Exit condition: TLC verifies S1–S6 for the selected finite configurations and detects seeded violations.

### Milestone 2: Epoch and Byzantine analysis

Deliverables:

- cross-epoch model;
- Byzantine authority actions;
- within-epoch and cross-epoch safety results;
- specification or implementation corrections if counterexamples are found;
- optional Tamarin authentication model.

Exit condition: the paper can state precisely whether safety is epoch-local or cross-epoch and why.

### Milestone 3: Common DTN and isolation model

Deliverables:

- temporal contact and capacity model;
- expiry, buffer, duplication, and pruning behavior;
- isolation/start/restoration actions;
- L0 impossibility checks;
- cohort-aware isolation scenarios.

Exit condition: the model distinguishes quorum impossibility from missing temporal paths and overload.

### Milestone 4: Existing routing protocols

Deliverables:

- Epidemic, Spray-and-Wait, and PRoPHET modules;
- copy/replication invariants;
- routing-specific liveness assumptions;
- minimal liveness counterexamples.

Exit condition: each protocol has a defensible conditional theorem or an explicit counterexample showing why a stronger claim is false.

### Milestone 5: Q-PRIOR design verification

Deliverables:

- Q-PRIOR formal module before or alongside implementation;
- progress-integrity properties;
- marginal-action abstraction;
- replication-token invariants;
- fair scheduling;
- preservation mode and exit property;
- Q-PRIOR counterexample regression suite.

Exit condition: Q-PRIOR's protocol design is model-checked before performance claims are made.

### Milestone 6: Implementation conformance

Deliverables:

- canonical event schema;
- trace normalizer;
- runtime invariant checker;
- TLC trace-validation experiment;
- CI job for unit-size formal models and trace checks.

Exit condition: a completed emulation trace can be mapped to the formal abstraction, or every unmapped behavior is documented.

### Milestone 7: Paired emulation evaluation

Deliverables:

- validated 6 TPS authority-isolation case study;
- matched routing and attack matrix;
- survival, throughput, backlog, fairness, and resource results;
- formal-counterexample replay scenarios;
- statistical analysis across paired seeds.

Exit condition: measured claims are supported by artifacts and do not exceed the verified assumptions.

### Milestone 8: Reproducibility and journal package

Deliverables:

- pinned TLA+/TLC, Apalache, and optional Tamarin versions;
- all specifications, model configurations, scripts, and counterexamples;
- CI commands and expected results;
- raw and normalized traces;
- emulation configuration and analysis scripts;
- artifact README and claim-evidence table.

Exit condition: an independent reviewer can rerun small formal checks without root and can reproduce emulation analysis from retained artifacts.

## 19. CI strategy

Use three verification tiers:

### Per commit

- syntax and type checks;
- small TLC safety models;
- deterministic Python trace-invariant tests;
- routing copy/token invariants.

Target: minutes.

### Nightly

- larger TLC state spaces;
- selected liveness checks;
- Apalache bounded and inductive-invariant checks;
- counterexample-to-test replay.

Target: less than a few hours.

### Release/paper artifact

- complete configuration matrix;
- optional TLAPS/Tamarin proofs;
- trace conformance for every reported emulation run;
- checksum and manifest generation.

Record explored states, distinct states, depth/bound, assumptions, fairness settings, tool version, result, runtime, and counterexample path for every formal run.

## 20. Main risks and mitigations

| Risk | Mitigation |
|---|---|
| State explosion | Start small, exploit symmetry, separate layers, use Apalache, and prove selected inductive invariants |
| Over-strong fairness makes liveness trivial | State fairness per action and include countermodels with assumptions removed |
| Formal model diverges from Python | Maintain traceability, executable trace checks, and counterexample replay |
| Dynamic epochs break simple quorum intersection | Model epoch rollover explicitly before claiming cross-epoch safety |
| Routing detail overwhelms payment verification | Verify shared payment safety once, then instantiate small routing-policy modules |
| Emulation cannot reproduce formal contact sequence | Build a deterministic contact-plan harness before relying only on mobility |
| Performance is mistaken for correctness | Use the evidence classification and claim-evidence table |
| Q-PRIOR model assumes trusted progress | Model forged/stale hints and require cryptographic proof for verified progress |
| Recovery claim ignores backlog | Require both sustained service recovery and backlog convergence |

## 21. Immediate next actions

1. Create `formal/README.md` with the claim, assumption, and code-traceability tables.
2. Write `WeightedQuorum.tla` and check strict weighted quorum, duplicate signer rejection, and within-epoch intersection.
3. Write the minimal `MeshPayCore.tla` for one payer, two conflicting orders, four authorities, and one Byzantine authority.
4. Model epoch rollover and actively search for a cross-epoch conflicting-certificate counterexample.
5. Add `DTNNetwork.tla` with nondeterministic delay, duplication, drop, expiry, and contact restoration.
6. Verify routing-independent safety before adding routing-specific liveness.
7. Implement the three existing routing modules and record their minimal liveness assumptions/counterexamples.
8. Specify Q-PRIOR before implementation stabilizes so formal counterexamples can influence the design.
9. Build a trace normalizer for the retained 6 TPS authority-isolation artifacts.
10. Check trace safety invariants and compare formal funnel states with observed request, signing, signed-return, confirmation, and acceptance events.

## 22. Definition of completion

This research program is complete when:

- MeshPay core safety properties have been checked under arbitrary modeled routing schedules and Byzantine weight below one third;
- cross-epoch safety is either verified under explicit rules or its limitation is documented and corrected;
- each routing protocol has precise conditional-liveness assumptions and minimal failure counterexamples;
- Q-PRIOR safety, progress integrity, resource bounds, fairness, and preservation recovery have been model-checked;
- reported emulation traces pass the executable conformance invariants;
- formal results and measured performance results are reported as distinct evidence;
- all claims, assumptions, counterexamples, configurations, and artifacts are reproducible.
