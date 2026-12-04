# MeshPay project context

## Research objective

MeshPay investigates secure peer-to-peer cryptocurrency payments when Internet connectivity is unavailable or intermittent. Devices exchange payment objects through local wireless contacts and delay-tolerant store-carry-forward routing. A committee of authorities validates transfers, while a client forms a confirmation only after collecting a strict weighted quorum. On-chain connectivity is intended for funding and later settlement, not for each offline payment.

The research has three connected layers:

1. **Payment protocol:** `TransferOrder -> SignedTransferOrder -> ConfirmationOrder -> recipient acceptance`.
2. **Opportunistic network:** Mininet-WiFi, DTN bundles, intermittent contacts, and Epidemic, Spray-and-Wait, or PRoPHET forwarding.
3. **Security and resilience:** weighted-quorum safety, conditional liveness, Byzantine actors, and external communication meshpay.attacks.

MeshPay is a research prototype. Its deterministic development signatures, run-scoped performance-weighted authority registry, emulated wireless network, and incomplete on-chain settlement must not be described as production deployment evidence.

## Evidence sources

The following documents are research inputs, not interchangeable evidence:

- Historical Git snapshot (`2eef050`): `docs/references/research-proposal.pdf`: original thesis motivation, opportunistic networking, blockchain integration, and federated reinforcement-learning direction.
- Historical Git snapshot (`2eef050`): `docs/references/historical-meshpay-draft.pdf`: historical MeshPay protocol/evaluation draft, including weighted voting and preliminary Byzantine-authority discussion.
- Historical Git snapshot (`2eef050`): `docs/references/blockchain-meshpay.attacks.pdf`: communication-attack methodology covering load, failure, loss, stopping, and isolation attacks against blockchain systems.
- Historical Git snapshot (`2eef050`): `docs/references/fastpay.pdf`: FastPay protocol and Byzantine-fault model underpinning MeshPay's authority-based payment design.
- Historical Git snapshot (`2eef050`): `docs/references/phd-symposium-proposal.pdf`: MeshPay architecture, offline-payment motivation, and planned real-device validation.
- Repository source, tests, and raw benchmark artifacts are authoritative for what is currently implemented and measured.

Claims in slides or papers must be traced to `benchmark_config.json`, `benchmark.json`, `payment.log`, `network_raw.jsonl`, `attack_metadata.json`, and the exact run directory. Figures without valid raw artifacts are drafts, not measured evidence.

## Current implementation state

### Implemented

- Mininet-WiFi client and authority stations.
- DTN bundle exchange with Epidemic, Spray-and-Wait, and PRoPHET routing.
- Virtual accounts and open-loop payment generation.
- Authority verification of balances, sequence numbers, transfer signatures, and pending orders.
- Signed authority votes containing epoch, weight, total weight, and committee digest.
- Strict weighted quorum: accepted voting weight satisfies `3 * signed_weight > 2 * total_weight`.
- Packet-loss, authority-isolation, and targeted-load attack controllers.
- Payment-funnel, phase/cohort, interface-traffic, attack-installation, cleanup, and recovery artifacts.
- Deterministically selected Byzantine client and authority subclasses through one compact `--byzantine-config` JSON option.
- Byzantine user profiles for double-spend/equivocation, replay, invalid signature, overspend, confirmation withholding, and bounded flood traffic.
- Phase-aware Byzantine attempt/outcome events and honest-authority transfer rejection reasons.
- Byzantine authority profiles for silence, selective withholding, delay, equivocation, invalid signing, stale epochs, and corrupt vote fields.
- A non-terminating safety oracle that separates the $F_e < W_e/3$ assumption from observed conflicting valid confirmations.
- Deterministic actor-aware attack targeting for honest-only, Byzantine-only, and mixed compositions, including separate targeted-load sources and destination authorities.
- Fingerprinted matrix specifications with strict resume matching and actor-class-aware traffic/malicious-payload metrics.

### Not yet implemented

- Multiple simultaneous profiles/collusion groups within one actor role.
- Rejection-reason telemetry for malformed confirmation fields beyond the implemented Byzantine authority-vote cases.
- A complete measured Byzantine experiment matrix and figures (the staged matrix design is implemented; Task 06/07 provide validated runs).
- Production cryptography, production settlement, durable crash recovery, or a physical Android/Raspberry-Pi testbed.

Existing `Authority` and `Client` objects implement honest protocol behavior. Network isolation is a communication fault; it does not by itself make an authority Byzantine. Existing figures labelled “Byzantine authority” must be relabelled as isolation/fault figures unless the underlying run actually enabled Byzantine behavior.

## Byzantine threat model

Let $A$ be the authority committee, $W_e$ its total voting weight in epoch $e$, $F_e$ the Byzantine authority weight, and $q_e$ the strict certificate threshold. Let $U$ be users, with $B_U \subseteq U$ Byzantine users.

### Byzantine authorities

A Byzantine authority may:

- remain silent or selectively withhold votes;
- delay valid responses;
- sign conflicting transfers for the same payer and sequence;
- sign an invalid or overspending transfer;
- replay a vote from an old epoch;
- advertise forged authority identity, voting weight, total weight, or committee digest;
- send malformed/corrupt signed-transfer objects;
- collude with other Byzantine authorities or users.

The implementation must distinguish an attempted behavior from its effect. For example, an invalid vote that is correctly rejected is security evidence, not a successful attack.

### Byzantine users

A Byzantine user may:

- equivocate by creating conflicting transfers for the same sequence;
- replay a transfer or confirmation;
- submit invalid signatures, invalid amounts, self-payments, or overspending orders;
- withhold a confirmation after collecting votes;
- generate high-rate valid or invalid traffic to consume DTN, authority, or buffer capacity;
- coordinate target selection or timing with other Byzantine actors.

Byzantine users do not contribute authority voting weight. Therefore, “more than one third Byzantine users” is **not** the $W_e/3$ Byzantine fault threshold. Increasing Byzantine users may degrade liveness through load, contention, and state pressure, but it cannot by itself produce a valid conflicting weighted certificate if signature verification holds and Byzantine authority weight remains within the safety assumption.

### Threshold interpretation

- The relevant Byzantine safety bound is authority **weight**, not authority count and not user count.
- With strict quorum above $2W_e/3$, quorum intersection is guaranteed to contain correct weight only under the stated bound on Byzantine authority weight, conventionally $F_e < W_e/3$.
- If $F_e \ge W_e/3$, the assumed safety guarantee no longer follows. This does not mean every run will exhibit a safety violation; the experiment must actively schedule conflicting Byzantine votes to test whether conflicting certificates can be formed.
- Liveness can fail below the safety bound when too much correct authority weight is unreachable, silent, overloaded, or unable to return signed transfers over temporal paths.

## Required Byzantine behavior architecture

Place explicit Byzantine implementations under `meshpay/payments/byzantine_nodes/`. Keep `meshpay/payments/nodes/client.py` and `authority.py` as the honest reference implementations, adding only narrow extension hooks where necessary. Use composable profiles rather than scattered Byzantine conditionals in honest nodes:

- `honest`: unchanged current behavior.
- Authority profiles: `silent`, `selective_withhold`, `delay`, `equivocate`, `sign_invalid`, `stale_epoch`, and `corrupt_vote`.
- User profiles: `double_spend`, `replay`, `invalid_signature`, `overspend`, `withhold_confirmation`, and `flood`.
- `mixed`: deterministic assignment of multiple profiles, recorded per actor.

Every Byzantine decision must be deterministic from the run seed and emit an event with actor name, actor role, behavior, target/order ID, attempted action, validation outcome, and reason. Task 03 implements this for Byzantine user transfer actions; authority behavior outcomes remain Task 04 work. Honest validation logic remains the reference path and must not be weakened to make attacks observable.

## Research questions

- **RQ1:** How do payment confirmation, acceptance, latency, backlog, and overhead change as the Byzantine-user fraction increases?
- **RQ2:** Does crossing one third of users have any protocol-safety significance, or only capacity/liveness significance?
- **RQ3:** How do omission and equivocation differ as Byzantine authority weight moves from zero to below, near, and above $W_e/3$?
- **RQ4:** Under packet loss, authority isolation, and targeted load, how does impact differ when targets are honest actors, Byzantine actors, or a deterministic mixture?
- **RQ5:** Which stage of the payment funnel fails first, and is the cause validation rejection, insufficient reachable voting weight, signed-return starvation, recipient-delivery failure, or general overload?

## Experimental design

### Independent variables

- Routing: Epidemic, Spray-and-Wait, PRoPHET; learning routers only after their baselines are validated.
- Byzantine-user fraction: `0, 0.10, 0.25, 0.34, 0.50, 0.75` of logical users.
- Byzantine authority weight: `0`, below one third, closest representable value below one third, first representable value at/above one third, and one half. Record actual weight, count, actor names, epoch, and committee digest.
- Byzantine behavior profile and activation phase.
- Network attack: none, packet loss, authority isolation, or targeted load.
- Target composition: honest-only, Byzantine-only, or mixed. If a requested class has too few actors, the run is invalid rather than silently retargeted.
- Replicates: one seed for smoke tests, five independent seeds for final statistics.

The one-third boundary should not be inferred from integer actor count when weights are unequal. The matrix runner must resolve and save the actual Byzantine authority weight before execution.

### Controlled variables

Use one validated transport profile per study and keep topology, radio range, medium, mobility, workload, TTL, buffers, attack phases, settle time, and routing configuration matched. Before an attack sweep, require a matching no-attack run with authority receipt and non-zero confirmations. Use separate output roots for different offered rates and configurations.

### Factorial targeting matrix

For each network attack, compare:

| Target composition | Meaning | Primary causal question |
|---|---|---|
| Honest-only | Attack affects only honest actors | Can Byzantine actors exploit loss of honest capacity or quorum weight? |
| Byzantine-only | Attack affects only Byzantine actors | Does suppressing malicious capacity improve liveness, or does it remove weight needed for quorum? |
| Mixed | Matched mixture of honest and Byzantine actors | How do network faults and internal faults interact? |

Authority isolation naturally targets authorities. Packet loss may target users, authorities, or both and must record role-specific targets. Targeted load must record both malicious traffic sources and destination authorities; “target actor” and “traffic generator” are separate variables.

## Metrics and safety outcomes

Keep the following separate:

- created, confirmed, and accepted payments and their TPS;
- confirmation rate versus recipient acceptance rate;
- time to quorum versus end-to-end acceptance latency;
- before/during/after/settle cohorts and censoring;
- authority receipt, authority signing, signed-return delivery, confirmation creation, and recipient delivery;
- attempted and rejected Byzantine actions by reason;
- unique conflicting orders, conflicting votes, candidate certificates, and valid conflicting certificates;
- reachable honest weight, reachable Byzantine weight, total signed weight, and distance from quorum;
- application goodput, routing-control traffic, learning traffic, and total interface traffic;
- queue occupancy, drops, backlog at restoration, tail completed throughput, and recovery time.

A safety violation is not “zero confirmations” or “high latency.” It requires two conflicting valid confirmation certificates for the same payer and sequence, or another precisely defined invariant violation. Liveness failure must be reported separately.

## Figure plan

Regenerate figures only from validated Byzantine-aware runs:

1. Confirmation and acceptance versus Byzantine-user fraction.
2. Time to quorum, end-to-end latency, and final backlog versus Byzantine-user fraction.
3. Valid/invalid action and rejection-reason breakdown by user behavior.
4. Safety/liveness outcomes versus Byzantine authority weight, with the $W_e/3$ and strict quorum boundaries annotated.
5. Conflicting-vote attempts versus valid conflicting certificates.
6. For each network attack, a three-column honest-only/Byzantine-only/mixed comparison.
7. Phase timelines for confirmed TPS, acceptance TPS, reachable weight, backlog, and network traffic.
8. Payment-funnel comparison showing the first failing stage.
9. Communication overhead and target traffic share by actor class.
10. A run-validity and coverage table listing every router, seed, Byzantine profile, target class, and missing/invalid run.

All plots must show seed-level replicates or uncertainty intervals. Negative and invalid runs remain visible. Existing non-Byzantine figures must not be relabelled as Byzantine results.

## Presentation corrections

- Replace “Byzantine Authorities Weight Over Time” with “Isolated Authority Weight Over Time” for existing isolation-only evidence.
- State explicitly that Byzantine user population has no one-third voting threshold.
- Separate “safety bound exceeded” from “safety violation observed.”
- Replace “the routing layer must be quorum-aware” with a narrower conclusion: the payment protocol and workload scheduler must protect critical progress, while baseline DTN routing remains payload-agnostic.
- Mark all proposed Byzantine figures as future work until the corresponding raw runs exist.

## Execution and evidence workflow

The ordered work is defined in `context/byzantine/task.md`. Each task writes exactly one record to `context/byzantine/result/<task-name>.md`, even when blocked or failed. Implementation and unit-test success do not count as emulation evidence. Privileged Mininet-WiFi runs are executed separately, and every plotted point must be traceable to raw artifacts and configuration metadata.
