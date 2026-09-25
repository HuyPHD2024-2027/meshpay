# MeshPay Byzantine Evaluation — Presentation Script & Slide Deck

**Topic**: Impact of Network Packet Loss & Authority Isolation on Payment Throughput and Latency  
**Author**: Huy Doan  
**LaTeX Beamer Source**: [`figures/presentation/slides_byzantine_evaluation.tex`](file:///home/huydq/PHD2024-2027/meshpay/figures/presentation/slides_byzantine_evaluation.tex)

---

## Structure of the Presentation

| Slide # | Title | Content Focus | Target Timing |
|---|---|---|---|
| **Title** | Title & Overview | Context & Problem Setting | 30 s |
| **Slide 1** | Setup: Packet Loss & Byzantine Authority Behaviours | Physical setup, 5 BFT authorities, epidemic DTN, 4 behaviours | 2 min |
| **Slide 2** | Figure 1: Throughput vs. Packet Loss | TPS trends, 50% congestive collapse vs 75% recovery, attack penalty | 2.5 min |
| **Slide 3** | Figure 2: Quorum Latency vs. Packet Loss | Median latency, timing attack amplification, 50% peak vs 75% throttling | 2 min |
| **Slide 4** | Setup: Authority Isolation Rate & User Attacks | $F_e$ isolation voting weight, 33% BFT cliff, Double Spend vs Protocol Flood | 2 min |
| **Slide 5** | Figure 3: Throughput vs. Authority Isolation Rate | Monotonic degradation from 10 TPS, flood queue saturation, 33% collapse | 2.5 min |
| **Slide 6** | Figure 4: Quorum Latency vs. Authority Isolation Rate | 2 s baseline, super-linear growth, 90 s timeout boundary, retry vicious cycle | 2.5 min |
| **Slide 7** | Summary & Key Protocol Takeaways | Synthesis matrix, adaptive retransmission, proactive threshold alerting | 1.5 min |

---

## PART 1: Group Fig 1 & Fig 2 (Packet Loss & Byzantine Authorities)

### Slide 1: Setup & Byzantine Authority Behaviours

#### Visual Elements / Bullet Points
- **Network & Protocol Baseline**:
  - 5 BFT Authorities with equal voting weight ($w_i = 0.20$).
  - Fast-path quorum requirement: $\ge 3/5$ signatures ($>50\%$ weight).
  - Routing: Epidemic Delay-Tolerant Network (DTN) gossip over wireless ad-hoc mesh (IEEE 802.11).
  - Workload: 10 TPS offered load, 600 s total evaluation window (240 s baseline pre-attack $\to$ 120 s active attack $\to$ 240 s recovery).
- **Physical Meaning of Packet Loss**:
  - Emulated via kernel-level `iptables DROP` rules targeted on 2 of the 5 authority nodes.
  - Models harsh wireless propagation, fading, and selective jamming ($0\%, 25\%, 50\%, 75\%$).
  - Remaining nodes operate with standard mesh communication.
- **Four Byzantine Authority Behaviours**:
  - **Honest (Baseline)**: Authorities follow protocol faithfully, issuing signatures immediately upon valid order reception.
  - **Silent (Omission Fault)**: Node ceases emitting or forwarding messages (simulates crash or DoS isolation). Remaining 4 authorities must cover the quorum.
  - **Delay (Timing Fault)**: Adversary holds back its vote until near the 90 s settlement timeout, stretching quorum latency.
  - **Equivocating (Safety / Fork Fault)**: Malicious authority signs two conflicting payment orders. Protocol must detect this fork and invoke dispute resolution.

#### Detailed Presentation Script
> *"Good morning / afternoon everyone. Today I'm presenting an empirical evaluation of Byzantine Fault Tolerance in wireless mesh payment systems, specifically looking at MeshPay under adversarial conditions.*
>
> *Let us begin with our first experimental group: network packet loss combined with Byzantine authority behaviours. In our setup, we have five authority nodes. Each holds an equal 20 percent voting weight. To finalize and confirm a payment, the client must collect at least three valid signatures—giving us a 60 percent quorum.*
>
> *Unlike server-based blockchains, our nodes communicate over an epidemic DTN routing layer on wireless mesh links. Nodes gossip payment transactions to every peer they encounter. In this part of the study, we introduce packet loss on two authority nodes using iptables drop rules, varying the loss rate across 0, 25, 50, and 75 percent.*
>
> *Simultaneously, we evaluate four distinct authority behaviors:*
> 1. *Honest: our baseline, where all nodes validate and sign immediately.*
> 2. *Silent: an authority goes dark—representing a crash or communication blackout. The remaining four must reach the quorum alone.*
> 3. *Delay: an authority deliberately withholds its signature until near the settlement timeout. This tests liveness resilience without breaking cryptographic safety.*
> 4. *Equivocating: the most dangerous Byzantine attack, where an authority signs two conflicting orders for the same account. The mesh must detect this fork and reject the invalid state.*
>
> *Now, let us examine how throughput responds to these combined stresses."*

---

### Slide 2: Figure 1 — Throughput vs. Packet Loss

#### Visual Elements / Bullet Points
- **Plot Shown**: [`figure01_throughput_vs_loss.pdf`](file:///home/huydq/PHD2024-2027/meshpay/figures/byzantine_publication_measured/figure01_throughput_vs_loss.pdf)
- **Key Empirical Observations**:
  - **0% Loss**: Honest baseline reaches full 10 TPS. Delay sits at ~8.8 TPS, Silent at ~8.5 TPS, and Equivocating drops to ~8.1 TPS due to fork-detection overhead.
  - **25% Loss**: Monotonic drop across all curves (Honest ~8.2 TPS, Equivocating ~5.8 TPS).
  - **50% Loss (Congestive Collapse)**: TPS reaches an absolute nadir across all behaviors (Honest ~4.6 TPS, Equivocating ~1.8 TPS).
  - **75% Loss (Non-Monotonic Recovery)**: Honest TPS rebounds from 4.6 back up to 5.8 TPS; Silent and Delay also show partial recovery.
- **Core Mechanism (50% vs 75%)**:
  - At 50% loss, epidemic retransmissions are triggered continuously, flooding wireless channel buffers with redundant packets that fail to complete.
  - At 75% loss, extreme link degradation effectively rate-limits the epidemic broadcast storm, clearing contention for transactions in the pre/post-attack windows.

#### Detailed Presentation Script
> *"Looking at Figure 1, we plot confirmed transactions per second against packet loss.*
>
> *At zero percent loss, the honest baseline delivers 10 TPS. Byzantine behaviors immediately exact an overhead: Equivocating drops throughput to 8.1 TPS because authorities spend communication rounds validating dispute proofs. Silent sits at 8.5 TPS, and Delay at 8.8 TPS.*
>
> *As loss increases to 25 percent, throughput declines across all lines. But look at what happens at 50 percent packet loss: this is the most critical and surprising result of the paper. Throughput drops to its absolute lowest point for all four lines—honest TPS falls to 4.6, and equivocating collapses to under 2 TPS.*
>
> *Why does 50 percent loss hurt more than 75 percent? In an epidemic routing protocol, 50 percent packet loss triggers massive repeated retransmissions. Nodes keep resending unacknowledged bundles, leading to buffer bloat and wireless medium saturation. The network suffers congestive collapse.*
>
> *When we push packet loss to 75 percent, throughput actually improves back up to 5.8 TPS for the honest system! At 75 percent loss, links are so impaired that the broadcast storm is self-throttled. The wireless channel clears up, allowing transactions created before and after the attack window to confirm without drowning in retransmission traffic.*
>
> *This reveals a crucial design finding: moderate packet loss is functionally worse than severe loss in DTN mesh payments because of uncontrolled retransmission loops."*

---

### Slide 3: Figure 2 — Quorum Latency vs. Packet Loss

#### Visual Elements / Bullet Points
- **Plot Shown**: [`figure02_latency_vs_loss.pdf`](file:///home/huydq/PHD2024-2027/meshpay/figures/byzantine_publication_measured/figure02_latency_vs_loss.pdf)
- **Key Empirical Observations**:
  - **0% Loss**: Honest baseline latency is ~5 s. Equivocating is ~7 s; Delay is elevated to ~10 s due to intentional hold-back.
  - **50% Loss Peak**: Latency peaks dramatically across all modes—Honest hits ~24 s, Silent ~27 s, Delay ~29 s, and Equivocating reaches a severe ~32 s.
  - **75% Loss Throttling**: Latency improves significantly (Honest drops from 24 s down to 16 s; Equivocating drops from 32 s to 22 s), mirroring the TPS recovery.
  - **Delay Attack Amplification**: The intentional delay by an adversarial authority multiplies when combined with retransmission queuing delays.
- **Design Implication**:
  - Implementing adaptive hop-count and retransmission backoff limits is essential to avoid the 50% loss latency explosion.

#### Detailed Presentation Script
> *"Figure 2 shows the Kaplan-Meier median quorum confirmation latency—measuring the elapsed time from when a user submits a payment until the third authority signature is assembled.*
>
> *Notice how cleanly Figure 2 complements Figure 1. At zero percent loss, honest latency is about 5 seconds. The Delay behavior is already at 10 seconds because the adversary intentionally delays its signature. Equivocating requires 7 seconds.*
>
> *At 50 percent loss, latency explodes. Honest latency jumps from 5 seconds to 24 seconds. The Delay attack reaches 29 seconds, and Equivocating reaches 32 seconds. Under these conditions, the client is forced to wait for multiple gossip hops across an already congested mesh.*
>
> *For the Delay attack, this creates a compounding penalty: the authority holds back its vote, the client's timeout timer ticks down, intermediate nodes flood the channel with duplicate bundles, and by the time the delayed signature is emitted, the return path is clogged with stale traffic.*
>
> *Again, at 75 percent loss, we see latency decrease back down to 16 seconds for honest nodes and 22 seconds for equivocating nodes. Once the channel contention subsides, packets that do make it through travel with far lower queueing delay.*
>
> *The protocol implication here is direct: mesh payment networks must incorporate congestion-aware backoff. Without it, moderate wireless interference will cause multi-tens-of-seconds latency spikes."*

---

## PART 2: Group Fig 3 & Fig 4 (Authority Isolation & Byzantine Users)

### Slide 4: Setup & Byzantine User Attacks under Authority Isolation

#### Visual Elements / Bullet Points
- **Concept of Authority Isolation Rate ($F_e$)**:
  - Represents the percentage of total authority voting weight that is isolated, unreachable, or compromised:
    $$F_e \in \{0\%,\; 10\%,\; 25\%,\; 33\%\}$$
  - In a 5-authority system ($w_i = 20\%$):
    - $0\%$: 5 active authorities (full resilience).
    - $10\%$: Partial degradation (simulating asymmetric mesh partitioning).
    - $25\%$: 1+ authorities isolated (tight quorum margins).
    - $33\%$: 2 of 5 authorities completely unreachable ($40\%$ weight lost).
- **The Theoretical 33% BFT Boundary**:
  - Classic BFT requires $f < n/3$. At $33\%$, the remaining honest authorities ($3/5 = 60\%$) can only reach quorum under pristine zero-loss conditions. Under active attack, this is a deterministic failure cliff.
- **Two Byzantine User Attacks**:
  - **Double Spend**: Adversary generates two validly signed payments spending the same UTXO/balance to two different recipients, exploiting slow gossip propagation.
  - **Protocol Flood (Targeted Load)**: Adversarial nodes bombard authorities with high-rate malformed orders, exhausting CPU verification budgets and node buffer space.

#### Detailed Presentation Script
> *"Now let us transition to Part 2: how does MeshPay perform when authorities themselves become progressively isolated, while malicious users launch attacks?*
>
> *In this scenario, we vary the Authority Isolation Rate, denoted as F_e, across 0, 10, 25, and 33 percent of total voting weight. In our 5-authority cluster, reaching 33 percent means two full authorities are isolated or actively hostile.*
>
> *Why is 33 percent the critical threshold? Under Byzantine fault tolerance, safety and liveness can only be guaranteed when less than one-third of the weight is faulty. At 33 percent isolation, the surviving authorities must achieve a 100 percent consensus among themselves without a single packet drop. It is the theoretical cliff edge.*
>
> *Against this isolation spectrum, we test two distinct user-level attacks:*
> *First, Double Spending: a rogue client emits two conflicting transactions to different mesh sectors, hoping that isolated authorities will sign different branches.*
> *Second, Protocol Flooding: attackers blast authorities with invalid payment requests. Because signature verification requires CPU cycles and FIFO buffer space, this flood attempts to starve legitimate users.*
>
> *Let us look at how throughput and latency behave as isolation deepens."*

---

### Slide 5: Figure 3 — Throughput vs. Authority Isolation Rate

#### Visual Elements / Bullet Points
- **Plot Shown**: [`figure03_authority_isolation_tps.pdf`](file:///home/huydq/PHD2024-2027/meshpay/figures/byzantine_publication_measured/figure03_authority_isolation_tps.pdf)
- **Key Empirical Observations**:
  - Both curves start at an identical **10.0 TPS at 0% isolation** (clean baseline).
  - **Monotonic Decline**: As isolation increases, TPS drops continuously as quorum collection paths lengthen.
  - **Divergence at 10% & 25%**:
    - **Double Spend**: Retains higher throughput (8.0 TPS at 10%, 5.0 TPS at 25%).
    - **Protocol Flood**: Drops more sharply (7.2 TPS at 10%, 3.8 TPS at 25%).
  - **33% Quorum Cliff**: At 33% isolation, both curves drop to near-zero (Double Spend ~0.4 TPS, Flood ~0.0 TPS).
- **Core Mechanism**:
  - Protocol Flooding forces surviving authorities to waste verification capacity on bogus packets, causing queue drops of honest transactions.
  - Double Spend attacks require dispute logic, but honest non-conflicting payments can still proceed whenever authorities are reachable.

#### Detailed Presentation Script
> *"Figure 3 shows confirmed throughput as the authority isolation rate increases from 0 up to 33 percent.*
>
> *Notice that both curves start together at exactly 10 TPS when zero percent of authorities are isolated. All five authorities are available, and the protocol easily filters both attack types.*
>
> *As isolation increases to 10 and 25 percent, throughput degrades monotonically, but Protocol Flood degrades significantly faster than Double Spend.*
> *At 25 percent isolation, Double Spend sustains 5.0 TPS, whereas Protocol Flood drops to 3.8 TPS.*
>
> *Why does Protocol Flood cause more damage? Because every flood packet forces the surviving authorities to perform cryptographic signature checks before discarding them. As authorities become isolated, the remaining authorities bear the full brunt of this verification queue, pushing legitimate transactions out of memory.*
>
> *Under Double Spend, only the attacker's specific UTXO is tied up in equivocation dispute. Other users' unrelated payments continue to process, provided enough signers are reached.*
>
> *Finally, observe the 33 percent boundary. This is not a gentle slope—it is a sharp cliff. At 33 percent isolation, protocol flood TPS drops completely to zero, and double spend TPS drops to 0.4. The system has reached its mathematical tolerance limit.*
>
> *The operational takeaway: mesh payment networks must trigger defensive partitioning long before reaching 33 percent isolation—ideally raising operator alerts at 20 to 25 percent."*

---

### Slide 6: Figure 4 — Quorum Latency vs. Authority Isolation Rate

#### Visual Elements / Bullet Points
- **Plot Shown**: [`figure04_authority_isolation_latency.pdf`](file:///home/huydq/PHD2024-2027/meshpay/figures/byzantine_publication_measured/figure04_authority_isolation_latency.pdf)
- **Key Empirical Observations**:
  - Both curves start at **2.0 s at 0% isolation** (consistent with 0% loss baseline).
  - **Super-Linear (Convex) Growth**:
    - Latency increases moderately to ~8–10 s at 10% isolation.
    - Latency accelerates to **30 s (Flood)** and **38 s (Double Spend)** at 25% isolation.
  - **Convergence to 90 s Settlement Timeout**:
    - At 33% isolation, both attacks drive median confirmation latency directly into the 90 s protocol abort timeout.
- **The Double-Spend Exploit Window**:
  - When latency approaches 90 s, users perceive their payment as stalled or failed.
  - If a user retries or re-allocates funds, an attacker can exploit the slow-moving quorum to execute double-spend arbitrage.

#### Detailed Presentation Script
> *"Now let us examine Figure 4: the quorum latency under increasing authority isolation.*
>
> *Both curves start cleanly at 2.0 seconds at zero percent isolation—reflecting fast, direct signature collection across a fully connected authority set.*
>
> *As isolation rises to 10 percent, latency increases to 8 seconds for Protocol Flood and 10 seconds for Double Spend. Double Spend latency is slightly higher here because the protocol must execute a two-phase dispute round to ensure both branches are not signed.*
>
> *Between 10 and 25 percent, the curves become strongly convex. Latency jumps from under 10 seconds all the way to 30 seconds for Protocol Flood and 38 seconds for Double Spend. With fewer authorities available, gossiped transactions must travel multi-hop paths to locate the few responsive signers.*
>
> *At 33 percent isolation, both lines converge directly toward the 90-second protocol timeout. At this point, payments are failing to collect quorums before the deadline.*
>
> *Why is this 90-second convergence so critical from a security standpoint? In mobile payments, if a user waits 90 seconds, their client interface assumes the transaction has failed. The user or merchant may attempt a fallback or resubmission. This creates what we term the 'double-spend exploit window'—where an ambiguous transaction state can be exploited by an adversary who holds both pre-signed branches.*
>
> *This super-linear latency spike proves that authority health degradation does not scale gracefully—it accelerates rapidly as the quorum boundary is approached."*

---

### Slide 7: Summary & Protocol Design Recommendations

#### Summary Comparison Matrix
| Scenario | Worst-Case Point | Impact on TPS | Impact on Latency | Root Mechanism |
|---|---|---|---|---|
| **Packet Loss (Figs 1 & 2)** | **50% Loss** | Drops to 1.8–4.6 TPS | Spikes to 24–32 s | Epidemic retransmission storm causes buffer bloat & congestive collapse |
| **Authority Isolation (Figs 3 & 4)** | **33% Isolation** | Collapses to $\approx 0$ TPS | Spikes to $>90$ s (Timeout) | Quorum loss cliff; Protocol Flood saturates CPU queues; Double Spend creates ambiguity |

#### Actionable Design Takeaways
1. **Adaptive Retransmission Limiting**: Introduce hop-count decay and local duplicate suppression to eliminate the congestive collapse at 50% loss.
2. **Early Quorum Health Alerts**: Implement continuous heartbeat monitoring on authority voting weight with a hard circuit-breaker at 25% isolation, well before the 33% BFT cliff.
3. **Queue Prioritization for Proofs**: Prioritize dispute-resolution proofs over new incoming payment orders to prevent Protocol Flood from starving safety mechanisms.

#### Detailed Concluding Script
> *"To conclude our evaluation across all four figures:*
>
> *In Group 1, we showed that Byzantine behaviors compound network packet loss, with the crucial discovery that 50 percent loss is more damaging than 75 percent loss. Unchecked epidemic retransmissions cause congestive collapse at moderate loss, whereas extreme loss throttles the storm.*
>
> *In Group 2, we demonstrated that authority isolation creates a hard cliff at 33 percent voting weight. Protocol Flooding degrades throughput faster through queue exhaustion, while Double Spending induces severe latency that pushes transactions into the dangerous 90-second timeout window.*
>
> *From these insights, we recommend two key protocol mechanisms: adaptive retransmission limits to prevent DTN congestion collapse, and proactive authority health monitoring with circuit breakers set at 25 percent isolation.*
>
> *Thank you, and I welcome any questions."*

---

## Instructions for Compiling and Presenting

1. **LaTeX Beamer File**:
   Located at `figures/presentation/slides_byzantine_evaluation.tex`.
2. **Compiling**:
   ```bash
   cd /home/huydq/PHD2024-2027/meshpay/figures/presentation
   pdflatex slides_byzantine_evaluation.tex
   pdflatex slides_byzantine_evaluation.tex
   ```
3. **Presenter Tools**:
   To present with dual screens showing slides to the audience and the speaker script to yourself:
   - Use `pympress slides_byzantine_evaluation.pdf` or `pdfpc slides_byzantine_evaluation.pdf`.
   - Or uncomment line 41 (`\setbeameroption{show notes on second screen=right}`) in the `.tex` file to generate a dual-pane PDF.
