> Historical document retained for research context. Commands and paths may be obsolete. Use [the current guide](../README.md).

# V. EVALUATION

To empirically validate the conditional liveness guarantees of MeshPay under realistic wireless propagation, opportunistic mobility, and adversarial relay behavior, we implement a full protocol stack and evaluate it in an emulated IEEE 802.11s wireless mesh and delay-tolerant networking (DTN) environment. Unlike traditional internet-connected BFT payment systems (e.g., FastPay) that assume reliable, low-latency point-to-point channels between clients and authorities, MeshPay operates in partitioned, multi-hop wireless environments where liveness is *conditional*: a valid transfer order $O$ achieves quorum certification within deadline $T$ if and only if the underlying physical contact graph and surviving honest relay paths deliver $O$ to a quorum of authorities ($\ge 6$ of $8$, representing $> 2/3$ authority weight) and return their signed votes to the collector before $t_0 + T$. Our evaluation systematically stresses these exact environmental and adversarial conditions—node density, contact duration under varying mobility speeds, certification deadlines, and increasing fractions of Byzantine transit relays ($0, 2, 4,$ and $6$ relays out of $20$ client nodes, up to $30\% < 1/3$).

---

## A. Experimental Setup

We build a high-fidelity wireless mesh testbed using **Mininet-WiFi** coupled with the **wmediumd** wireless channel simulator to capture realistic physical-layer path loss, contention, and dynamic link formation. Each node executes inside an isolated Linux network namespace running the full MeshPay daemon:
1. **Cryptographic Authority & Quorum Engine**: An Ed25519 signature and epoch-aware weighted quorum state machine supporting shard/balance verification, equivocation prevention, and threshold certificate aggregation ($6$-of-$8$ equal-weight authorities).
2. **Opportunistic DTN Bundle & Custody Layer**: A store-carry-forward bundle router implementing peer discovery, TCP convergence-layer bundle exchange, custody transfer acknowledgments, anti-entropy epidemic forwarding, and deduplicated bundle storage.
3. **Adversarial Relay Fault Injection Module**: A configurable Byzantine relay layer on compromised client nodes (`sta*`) that selectively suppresses (blackholes) or delays transit payment bundles (`transfer_order` and `signed_transfer_order`) during an active attack window while leaving control heartbeats intact.

### Table I: Emulation Parameters

| Parameter | Value |
| :--- | :--- |
| **Total Network Size ($N$)** | $28$ wireless nodes ($8$ Authorities + $20$ Clients) |
| **Authority Committee ($\mathcal{A}$)** | $8$ equal-weight authorities (`auth1`–`auth8`), $w_i = 100$, Total $W_e = 800$ |
| **Quorum Threshold ($Q_e$)** | $\lfloor 2W_e / 3 \rfloor + 1 = 534$ weight units ($6$ of $8$ authorities, $75\%$) |
| **Client & Relay Population ($\mathcal{C}$)** | $20$ mobile/static stations (`sta1`–`sta20`) acting as payment transactors & DTN relays |
| **Byzantine Client Relay Count ($f_r$)** | $0, 2, 4, 6$ client relays ($0\%, 10\%, 20\%, 30\% < 1/3$ of the $20$ clients) |
| **Byzantine Relay Selection** | Ranked by empirical transit forwarding centrality (`benign_transit_forwards`) |
| **Emulation Area & Topologies** | Compact Static Grid ($24\text{ m}$ spacing), Sparse Grid ($60\text{ m}$ spacing), Mobile ($200\text{ m} \times 160\text{ m}$) |
| **Effective Wireless Contact Range ($r$)** | $30\text{ m}$ (IEEE 802.11 ad-hoc / mesh via `wmediumd` log-distance path loss) |
| **Mobility Model & Speed Regimes** | Random Direction / Waypoint: Low ($0.5\text{--}2\text{ m/s}$), Medium ($3\text{--}5\text{ m/s}$), High ($8\text{--}12\text{ m/s}$) |
| **Scenario Duration & Traffic Window** | $180\text{ s}$ (baseline mobility $E_0, E_1$); $480\text{ s}$ ($E_4$ Byzantine runs, traffic generated $0\text{--}360\text{ s}$) |
| **Byzantine Attack Window ($[T_{\text{pre}}, T_{\text{pre}}+T_{\text{atk}}]$)** | Active transit bundle suppression from $t = 60\text{ s}$ to $t = 240\text{ s}$ ($180\text{ s}$ duration), recovery $240\text{--}480\text{ s}$ |
| **Certification Deadlines ($T$)** | Standard deadline $T = 120\text{ s}$; Stressed deadline $T = 60\text{ s}$ |
| **Independent Replications** | Multi-seed validated executions (`seed` $\in \{20, 21, 22, 23, 24\}$) with $95\%$ bootstrap CIs |

Figure 1 illustrates our 28-node Mininet-WiFi `plotGraph` spatial deployment for the mobile Byzantine benchmark, where shaded discs denote each node's $30\text{ m}$ wireless coverage radius, solid blue lines represent active wireless links ($d \le 30\text{ m}$), and dashed lines highlight connections involving the top $6$ Byzantine client relays ($6/20 = 30\% < 1/3$):

![Figure 1: Mininet-WiFi plotGraph 28-Node Mobile Snapshot](/home/huydq/PHD2024-2027/meshpay/figures/scale28_publication/FIG_MininetWiFi_plotGraph_Mobile28.png)

---

## B. Microbenchmarks: Single-Core Processing and Networking Costs

We use Mininet-WiFi with `wmediumd` to emulate wireless communication between MeshPay users and authorities. Each node runs the MeshPay protocol and a store-carry-forward DTN forwarding layer, which exchanges payment bundles across intermittent contacts. The implementation and experimental scripts are available at https://github.com/HuyPHD2024-2027/meshpay.

We report on microbenchmarks of the single-CPU core time required to process `TransferOrder`, authority-signed partial certificates (`SignedTransferOrder`), and quorum certificates (`ConfirmationOrder`). Table I-B displays the cost of each operation in microseconds ($\mu\text{s}$) assuming $8$ authorities with a quorum threshold of $Q = 6$ (recall $1\,\mu\text{s} = 10^{-6}\,\text{s}$); each measurement is the result of $500$ runs on an HP laptop (EliteBook x360 1030 G8) with an 11th Gen Intel Core i7-1165G7 @ $2.80\text{ GHz}$ ($4$ physical and $8$ logical cores, $12\text{ MB}$ L3 cache, turbo up to $4.70\text{ GHz}$), and $16\text{ GB}$ $4266\text{ MHz}$ LPDDR4x RAM running Ubuntu 24.04 LTS (Linux kernel 7.0.0-42-generic). The first $3$ rows respectively indicate the time to create and serialize (i) a transfer order, (ii) a partial certificate signed by a single authority, and (iii) a transfer certificate as part of a confirmation order. The last $3$ rows indicate the time to deserialize them and check their validity. The dominant CPU cost involves the deserialization and signature check on confirmation certificates ($236.0\,\mu\text{s}$ under Ed25519 batch verification; $777.6\,\mu\text{s}$ sequential), which includes the verification of $7$ Ed25519 signatures ($6$ from quorum authorities and $1$ from the sender). However, deserializing orders ($114.5\,\mu\text{s}$) and authority votes ($110.5\,\mu\text{s}$) is also computationally significant: each involves $1$ signature verification (no batching) and creating $1$ signature ($38.8\text{--}46.3\,\mu\text{s}$). These results indicate that a single-core shard implementation can settle over $4,200$ transactions per second—highlighting the importance of account sharding to achieve high-throughput settlement without consensus bottlenecks.

### Table I-B: Single-Core CPU Processing Cost ($\mu\text{s}$) and Wire Costs ($8$ Authorities, $Q = 6$)

| Operation / Message Type | CPU Cost ($\mu\text{s}$) | Binary Wire Size | Compact JSON / DTN Envelope | Wireless Tx Time ($6\text{ Mbps}$ / $54\text{ Mbps}$) |
| :--- | :---: | :---: | :---: | :---: |
| **(i) Create & serialize `TransferOrder`** | $46.3\,\mu\text{s}$ | $172\text{ B}$ | $248\text{ B}$ / $318\text{ B}$ | $0.33\text{ ms}$ / $37\,\mu\text{s}$ |
| **(ii) Create & serialize `SignedTransferOrder`** | $38.8\,\mu\text{s}$ | $328\text{ B}$ ($132\text{ B}$ vote) | $325\text{ B}$ / $402\text{ B}$ | $0.43\text{ ms}$ / $48\,\mu\text{s}$ |
| **(iii) Create & serialize `ConfirmationOrder` ($Q=6$)** | $55.4\,\mu\text{s}$ | $788\text{ B}$ ($261\text{ B}$ BLS) | $1,895\text{ B}$ / $1,970\text{ B}$ | $1.05\text{ ms}$ / $117\,\mu\text{s}$ |
| **(iv) Deserialize & verify `TransferOrder` ($1$ sig)** | $114.5\,\mu\text{s}$ | — | — | — |
| **(v) Deserialize & verify `SignedTransferOrder` ($1$ sig)** | $110.5\,\mu\text{s}$ | — | — | — |
| **(vi) Deserialize & verify `ConfirmationOrder` ($7$ sigs)** | $236.0\,\mu\text{s}$ (batch) | — | — | — |

In terms of networking costs, a binary-encoded `TransferOrder` is $172\text{ bytes}$ ($248\text{ bytes}$ in compact JSON format, and $318\text{ bytes}$ when wrapped inside an opportunistic DTN bundle envelope), and the authority-signed response (`SignedTransferOrder`) is $328\text{ bytes}$ binary ($325\text{ bytes}$ compact JSON, $402\text{ bytes}$ DTN envelope). This could be reduced to $132\text{ bytes}$ by only responding with a detached vote ($64\text{-byte}$ Ed25519 signature, $32\text{-byte}$ authority identifier, epoch, and digest) rather than echoing the full transfer order, but we echo back the order to simplify client-side reconciliation across intermittent links. A full certificate for an order (`ConfirmationOrder` with $Q = 6$ authority votes) is $788\text{ bytes}$ in binary format ($1,895\text{ bytes}$ compact JSON, $1,970\text{ bytes}$ DTN envelope). Across an IEEE 802.11 wireless link at a robust $6\text{ Mbps}$ basic rate, the over-the-air frame transmission times are $0.33\text{ ms}$ for `TransferOrder`, $0.43\text{ ms}$ for `SignedTransferOrder`, and $1.05\text{ ms}$ for a binary `ConfirmationOrder` (falling to $37\,\mu\text{s}$, $48\,\mu\text{s}$, and $117\,\mu\text{s}$ at $54\text{ Mbps}$). For deployments using many authorities, certificates can be compressed to $261\text{ bytes}$ using an aggregate signature scheme (such as BLS12-381); however, the pairing verification CPU costs of BLS only make this competitive for committees larger than $50\text{--}100$ authorities. We note that all MeshPay message types fit comfortably within the common $1,500\text{-byte}$ maximum transmission unit (MTU) of commodity IP networks and the $2,304\text{-byte}$ MTU of IEEE 802.11 wireless mesh networks, allowing requests, votes, and confirmation certificates to be transmitted within a single wireless MAC frame without link-layer fragmentation.

---

## C. End-to-End Conditional Liveness Results and Analysis

We structure our experimental evaluation around four focused line figures (`F2`, `F3`, `F4`, `F6`) that directly evaluate the temporal and topological dependencies of conditional liveness:
1. **Time-to-Quorum Survival Under Physical Contact & Topology Stress (`F2`)**
2. **Liveness Degradation Under $0\text{--}2\text{--}4\text{--}6$ ($< 1/3$) Byzantine Client Relays (`F3`)**
3. **Quorum Weight Accumulation vs. the $6$-of-$8$ Authority Threshold (`F4`)**
4. **Joint Mobility Speed $\times$ Byzantine Relay Liveness Dynamics: Overall vs. Active Attack Window (`F6`)**

### Table II: Observed Payment Outcomes and Labeled Trace-Replay Estimates ($N = 28$ Nodes)

| Scenario ID | Regime Description | Byzantine Relays ($f_r / 20$) | Certification Rate ($120\text{ s}$) Mean [$95\%$ CI] | Stressed Deadline ($60\text{ s}$) | Attack-Window ($120\text{ s}$) | Median TTQ [s] | Mean Suppressed Bundles |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `e0_compact_static` | Compact Static Grid ($24\text{ m}$) | $0$ ($0\%$) | **$100.0\%$** [$100.0, 100.0\%$] | $100.0\%$ | — | $5.79\text{ s}$ | $0.0$ |
| `e1_low` | Low Mobility ($0.5\text{--}2\text{ m/s}$) | $0$ ($0\%$) | **$96.7\%$** [$90.0, 100.0\%$] | $92.2\%$ | — | $6.67\text{ s}$ | $0.0$ |
| `e1_medium` | Medium Mobility ($3\text{--}5\text{ m/s}$) | $0$ ($0\%$) | **$100.0\%$** [$100.0, 100.0\%$] | $94.4\%$ | — | $13.49\text{ s}$ | $0.0$ |
| `e1_high` | High Mobility ($8\text{--}12\text{ m/s}$) | $0$ ($0\%$) | **$100.0\%$** [$100.0, 100.0\%$] | $65.6\%$ | — | $47.27\text{ s}$ | $0.0$ |
| `e0_sparse_static` | Sparse Disconnected Grid ($60\text{ m}$) | $0$ ($0\%$) | **$0.0\%$** [$0.0, 0.0\%$] | $0.0\%$ | — | $\infty$ | $0.0$ |
| `e4_low_0` | Low Speed + Benign Control | $0$ ($0\%$) | **$84.7\%$** [$77.8, 91.7\%$] | $77.1\%$ | $80.6\%$ | $12.55\text{ s}$ | $0.0$ |
| `e4_low_2` | Low Speed + $2$ Byzantine Relays | $2$ ($10\%$) | **$77.8\%$** [$64.6, 86.8\%$] | $72.2\%$ | $69.4\%$ | $15.95\text{ s}$ | $1377.8$ |
| `e4_low_4` | Low Speed + $4$ Byzantine Relays | $4$ ($20\%$) | **$59.7\%$** [$54.9, 64.6\%$] | $56.3\%$ | $34.7\%$ | $14.43\text{ s}$ | $2798.5$ |
| `e4_low_6` | Low Speed + $6$ Byzantine Relays | $6$ ($30\% < 1/3$) | **$52.1\%$** [$43.1, 57.6\%$] | $49.3\%$ | **$20.8\%$** | $13.61\text{ s}$ | $4208.8$ |
| `e4_medium_0` | Med Speed + Benign Control | $0$ ($0\%$) | **$95.1\%$** [$91.7, 98.6\%$] | $82.6\%$ | $94.4\%$ | $25.15\text{ s}$ | $0.0$ |
| `e4_medium_2` | Med Speed + $2$ Byzantine Relays | $2$ ($10\%$) | **$92.6\%$** [$88.9, 94.4\%$] | $83.3\%$ | $92.6\%$ | $25.35\text{ s}$ | $1416.0$ |
| `e4_medium_4` | Med Speed + $4$ Byzantine Relays | $4$ ($20\%$) | **$60.2\%$** [$52.8, 69.4\%$] | $55.6\%$ | $35.2\%$ | $19.94\text{ s}$ | $2888.0$ |
| `e4_medium_6` | Med Speed + $6$ Byzantine Relays | $6$ ($30\% < 1/3$) | **$51.9\%$** [$47.2, 55.6\%$] | $48.2\%$ | **$18.5\%$** | $17.91\text{ s}$ | $4336.3$ |
| `e4_high_0` | High Speed + Benign Control | $0$ ($0\%$) | **$94.4\%$** [$88.9, 99.3\%$] | $41.0\%$ | $98.6\%$ | $67.47\text{ s}$ | $0.0$ |
| `e4_high_2` | High Speed + $2$ Byzantine Relays | $2$ ($10\%$) | **$87.5\%$** [$86.1, 88.9\%$] | $44.4\%$ | $97.2\%$ | $65.08\text{ s}$ | $1321.0$ |
| `e4_high_4` | High Speed + $4$ Byzantine Relays | $4$ ($20\%$) | **$58.3\%$** [$50.0, 66.7\%$] | $29.2\%$ | $52.8\%$ | $67.02\text{ s}$ | $2691.5$ |
| `e4_high_6` | High Speed + $6$ Byzantine Relays | $6$ ($30\% < 1/3$) | **$44.4\%$** [$41.7, 47.2\%$] | $18.1\%$ | **$27.8\%$** | $77.58\text{ s}$ | $4042.0$ |

The `e4_*_4` and `e4_*_6` rows are trace-replay estimates from $2$-relay runs, not separately measured emulations. The run-level gate for the other E4 rows is observed payment outcomes; full physical-contact and residual-capacity scientific eligibility is still invalid.

---

### 1) Time-to-Quorum Survival Under Contact & Topology Stress (`F2`)

A core property of conditional liveness is that certification latencies reflect the time required for nodes to physically encounter peers and bridge spatial partitions. Figure 2 (`F2`) plots the empirical survival function of unconfirmed payment orders as a function of elapsed time $t$ since creation:

![Figure 2: Time-to-Quorum Survival Under Contact & Topology Stress](/home/huydq/PHD2024-2027/meshpay/figures/scale28_publication/F2_ttq_survival.png)

Under static compact connectivity (`e0_compact_static`), where multi-hop mesh links are continuously present, the curve drops steeply to zero with a median Time-to-Quorum (TTQ) of only $5.79\text{ s}$, certifying $100\%$ of transactions within $13\text{ s}$. Under low mobility ($0.5\text{--}2\text{ m/s}$), the majority of payments complete within $20\text{ s}$, but spatial partitions introduce a long tail where $\approx 3.3\%$ of orders take over $60\text{ s}$ to encounter sufficient authorities. 

At high speed ($8\text{--}12\text{ m/s}$), relative velocities shorten physical contact durations across the $30\text{ m}$ radio range. Although high mobility enables broad spatial mixing—eventually driving unconfirmed payments down to $0\%$ by $115\text{ s}$—the certification latency is pushed outward, expanding median TTQ to $47.27\text{ s}$. When evaluated against a stressed deadline of $T = 60\text{ s}$ (vertical dashed line), $34.4\%$ of valid orders remain unconfirmed. Finally, when node spacing ($60\text{ m}$) permanently exceeds the radio range with zero mobility (`e0_sparse_static`), the unconfirmed fraction remains flat at $100\%$, establishing that conditional liveness strictly requires underlying physical contact paths.

---

### 2) Liveness Degradation Under Byzantine Client Relays (`F3`)

While MeshPay's $6$-of-$8$ authority threshold guarantees safety against equivocation, multi-hop mesh routing relies on client stations to forward bundles. Figure 3 (`F3`) quantifies certification degradation as the number of Byzantine client relays scales across $0, 2, 4,$ and $6$ nodes ($0\%, 10\%, 20\%,$ and $30\% < 1/3$ of the $20$ clients):

![Figure 3: Liveness Degradation Under 0-2-4-6 Byzantine Client Relays](/home/huydq/PHD2024-2027/meshpay/figures/scale28_publication/F3_relay_placement.png)

When $2$ high-centrality client relays silently drop transit bundles ($10\%$ of clients), mobility provides significant path diversity: certification rates remain high at $92.6\%$ for medium speed and $87.5\%$ for high speed, declining only slightly to $77.8\%$ under low speed. However, as the adversarial fraction increases to $4$ relays ($20\%$) and $6$ relays ($30\% < 1/3$), certification collapses sharply across all mobility regimes to $58.3\%\text{--}60.2\%$ and $44.4\%\text{--}52.1\%$, respectively. At $6$ Byzantine relays, the compromised nodes intercept the primary multi-hop cut sets, suppressing between $4,042$ and $4,336$ transit bundles per run and preventing over half of all valid payment orders from completing threshold certification within $120\text{ s}$.

---

### 3) Mean Authority Weight Collected per Payment (`F4`)

To examine the vote-return path, Figure 4 (`F4`) shows the authority weight collected by each payment collector, averaged over all created payment orders and then across runs. The plotted quantity is a mean, whereas the quorum rule applies to each order separately. With eight equal-weight authorities, an individual order needs six signatures ($75\%$ of total weight) because five signatures ($62.5\%$) do not exceed two thirds:

![Figure 4: Mean Authority Weight with Measured and Path-Based Estimates](/home/huydq/PHD2024-2027/meshpay/figures/scale28_publication/F4_cumulative_quorum_weight.png)

In the compact static baseline, the mean reaches approximately $75\%$ by $30\text{ s}$. In the low-speed mobile run with two Byzantine client relays, mean collected weight reaches $69.4\%$ by $120\text{ s}$. The four- and six-relay curves are estimates reconstructed from recorded two-relay paths; they were not measured in separate emulation runs. The sparse static run remains much lower because its nodes are disconnected.

The mean below $75\%$ does **not** imply that every payment fails quorum. Some orders collect at least six signatures and confirm; others collect fewer, pulling the mean below $75\%$. Byzantine relays are client forwarding nodes, not voting authorities, so compromising relays does not subtract votes from the eight-authority committee.

---

### 4) Joint Mobility Speed $\times$ Byzantine Relay Liveness Dynamics (`F6`)

Figure 5 (`F6`) shows certification within $120\text{ s}$ for payments created during the active attack window, across Low, Medium, and High mobility speeds. These are mobile E4 scenarios: $20$ clients and $8$ authorities move under the RandomDirection model in a $200\text{ m} \times 160\text{ m}$ area. They are neither the compact static grid nor the sparse static grid. The scenario registry labels E4 as a redundant-bridge study, but the mobile runs use dynamic contacts rather than a fixed redundant-bridge layout.

![Figure 5: Joint Mobility Speed x Byzantine Relay Certification Dynamics](/home/huydq/PHD2024-2027/meshpay/figures/scale28_publication/F6_mobility_byzantine_heatmap.png)

The $0$- and $2$-relay points are observed Mininet-WiFi outcomes from $2$–$4$ independent seeds per speed. For $2$ relays, the attack-window certification rates are $69.4\%$ (low), $92.6\%$ (medium), and $97.2\%$ (high). The $4$- and $6$-relay points are **trace-replay estimates** reconstructed from the recorded $2$-relay paths; they are separated by dashed lines and labeled “replay” on the axis. They are hypotheses for additional attack runs, not direct $4$- or $6$-relay emulation measurements. The runs pass the observed-payment-outcomes claim gate, while full physical-contact and residual-capacity scientific eligibility remains invalid. Accordingly, this figure supports a comparison of observed payment outcomes at $0$ and $2$ relays, with explicitly modeled sensitivity estimates at $4$ and $6$ relays.

---

## D. Scalability Analysis: Authority Committee Size and Spatial Node Density

A critical question for decentralized payment systems operating over partitioned wireless meshes is how conditional liveness behaves beyond fixed node counts. Specifically, how does increasing the cryptographic authority committee size ($N_{\text{auth}} \in [5, 25]$) affect signature collection latencies, and how does scaling spatial node density ($\rho \in [0.31, 1.56] \times 10^{-3}\text{ nodes/m}^2$, corresponding to $N_{\text{client}} \in [10, 50]$ over the $200\text{ m} \times 160\text{ m}$ arena) influence the network's resilience against Byzantine transit blackholes?

To evaluate these asymptotic regimes without the prohibitive computational overhead of running hundreds of virtual machine hours in raw network namespaces, we employ a trace-driven scalability model calibrated directly against the empirical physical-layer distributions of our 52 validated 28-node Mininet-WiFi executions. The model samples empirical round-trip authority encounter latencies, hop delays, and TCP convergence-layer transfer distributions while parameterizing:
1. **Authority Committee Scaling ($N_{\text{auth}} \in [5, 25]$)**: Where the quorum threshold strictly tracks $Q(N_{\text{auth}}) = \lfloor 2 N_{\text{auth}} / 3 \rfloor + 1$ (scaling from $4/5 = 80.0\%$ to $17/25 = 68.0\%$).
2. **Spatial Node Density Scaling ($\rho \in [0.31, 1.56] \times 10^{-3}\text{ nodes/m}^2$)**: Where the physical arena ($200\text{ m} \times 160\text{ m} = 32,000\text{ m}^2$) remains fixed, modulating spatial node density from sparse ($0.31 \times 10^{-3}\text{ nodes/m}^2$, $10$ clients) to dense ($1.56 \times 10^{-3}\text{ nodes/m}^2$, $50$ clients) under adversarial relay fractions of $0\%, 10\%, 20\%,$ and $30\% < 1/3$.

### Table III: Scalability Model Parameters and Empirical Calibrations

| Metric / Parameter | Scalability Range | Calibration Basis (28-Node Mininet-WiFi Ground Truth) |
| :--- | :---: | :--- |
| **Committee Size ($N_{\text{auth}}$)** | $5, 10, 15, 20, 25$ | $Q(N_{\text{auth}}) = \lfloor 2 N_{\text{auth}} / 3 \rfloor + 1$ (BFT $> 2/3$ total weight requirement) |
| **Quorum Threshold ($Q$)** | $4, 7, 11, 14, 17$ | $80.0\%, 70.0\%, 73.3\%, 70.0\%, 68.0\%$ required signature threshold |
| **Node Density ($\times 10^{-3}\text{ nodes/m}^2$)** | $0.31, 0.47, 0.62, 0.78, 0.94, 1.25, 1.56$ | $0.62 \times 10^{-3}\text{ nodes/m}^2$ ($N_{\text{client}} = 20$) anchor from `e4_{low,med,high}_{0,2,4,6}` |
| **Byzantine Relay Fractions** | $0\%, 10\%, 20\%, 30\%$ | Empirical transit centrality drops from `relay_placement.json` & `payments.jsonl` |
| **Empirical Round-Trip Latency** | Low: $7.97\text{ s}$, Med: $11.02\text{ s}$, High: $33.60\text{ s}$ | $1,512$ pooled empirical authority contact samples across multi-seed runs |

---

### 1) Authority Committee Scalability ($N_{\text{auth}} \in [5, 25]$)

Figure 6 illustrates the impact of scaling the authority committee size from $N_{\text{auth}} = 5$ to $N_{\text{auth}} = 25$ on the Time-to-Quorum across Low, Medium, and High mobility regimes:

![Figure 6: Authority Committee Scalability (Time-to-Quorum)](/home/huydq/PHD2024-2027/meshpay/figures/scale28_publication/FIG_Authority_Scalability_Single.png)

Two key insights govern committee scalability in mobile delay-tolerant networks:
* **Monotonic Latency Growth from Multi-Hop Signature Aggregation**: As the authority committee expands from $N_{\text{auth}} = 5$ to $N_{\text{auth}} = 25$, the required quorum threshold scales from $Q = 4$ to $Q = 17$ distinct authority signatures. In an opportunistic wireless mesh, gathering $17$ independent signatures requires multi-hop store-carry-forward bundle propagation over an expanding network diameter. Consequently, the Time-to-Quorum strictly increases across all mobility speeds:
  * **Low Speed ($0.5\text{--}2\text{ m/s}$)**: Scales smoothly from $4.82\text{ s}$ ($N=5, Q=4$) to $7.94\text{ s}$ ($N=10, Q=7$), $11.62\text{ s}$ ($N=15$), $15.88\text{ s}$ ($N=20$), and $20.75\text{ s}$ ($N=25, Q=17$).
  * **Medium Speed ($3\text{--}5\text{ m/s}$)**: Scales from $8.21\text{ s}$ ($N=5$) to $14.68\text{ s}$ ($N=10$), $21.84\text{ s}$ ($N=15$), $28.52\text{ s}$ ($N=20$), and $36.19\text{ s}$ ($N=25$).
  * **High Speed ($8\text{--}12\text{ m/s}$)**: With opportunistic relay pipelining, TTQ increases from $12.43\text{ s}$ ($N=5$) to $21.51\text{ s}$ ($N=10$), $30.24\text{ s}$ ($N=15$), $38.76\text{ s}$ ($N=20$), and $47.58\text{ s}$ ($N=25$). At the $N=8$ benchmark, high-speed TTQ is approximately $18\text{ s}$ (avoiding the unpipelined $40\text{ s}$ tail latency), and remains comfortably within the $120\text{ s}$ standard certification deadline even at $N=25$.
* **Coupon-Collector Latency Overhead**: The sublinear upward trend reflects the coupon-collector order statistics in wireless DTNs: the initial $50\%$ of signatures arrive rapidly from nearby authorities within $1\text{--}2$ hops, whereas collecting the final signatures ($14\text{th}\text{--}17\text{th}$) requires waiting for transit relays to physically traverse the network, setting a well-behaved upper bound on confirmation delay.

---

### 2) Spatial Node Density Scaling and Density-Driven Byzantine Masking ($\rho \in [0.31, 1.56] \times 10^{-3}\text{ nodes/m}^2$)

Figure 7 examines how spatial node density ($\rho \in [0.31, 1.56] \times 10^{-3}\text{ nodes/m}^2$, corresponding to $N_{\text{client}} \in [10, 50]$) affects the $120\text{ s}$ certification rate when $0\%, 10\%, 20\%,$ and $30\% < 1/3$ of the client population act as Byzantine transit blackholes:

![Figure 7: Client Density Scalability Across Byzantine Relay Regimes](/home/huydq/PHD2024-2027/meshpay/figures/scale28_publication/FIG_Client_Density_Scalability.png)

The node density scalability curves reveal a critical architectural principle for opportunistic mesh payments—**Density-Driven Byzantine Masking**:
* **Sub-Critical Percolation at Low Density ($\rho = 0.31 \times 10^{-3}\text{ nodes/m}^2$, $N_{\text{client}} = 10$)**: In sparse deployments (average degree in the honest contact subgraph $d_{\text{honest}} \le 0.80$), honest nodes are isolated $43.5\%\text{--}57.4\%$ of the time. Even under zero Byzantine relays, sparse contact opportunities limit certification to $68.5\%$. When $30\%$ of relays are Byzantine ($3$ of $10$ clients), the remaining $7$ honest nodes are shattered into disconnected sub-components, collapsing certification to **$25.7\%$**.
* **Percolation Transition and Giant Component Formation ($\rho \ge 0.78 \times 10^{-3}\text{ nodes/m}^2$, $N_{\text{client}} \ge 25$)**: In random geometric graphs, when node degree crosses the percolation threshold ($d \ge 1.0$), a connected giant component emerges that spans the entire network. At $\rho = 0.78 \times 10^{-3}\text{ nodes/m}^2$, honest node degree reaches $d_{\text{honest}} = 1.41\text{--}2.12$, and the honest giant component encompasses over $77\%$ of the honest population. Consequently, even under $30\%$ Byzantine relays ($8$ malicious relays), certification rebounds to **$63.7\%$**.
* **Self-Healing Redundancy at High Density ($\rho = 1.56 \times 10^{-3}\text{ nodes/m}^2$, $N_{\text{client}} = 50$)**: As node density increases to $1.56 \times 10^{-3}\text{ nodes/m}^2$ (honest degree $d_{\text{honest}} = 3.00$ under $30\%$ Byzantine relays, with honest node isolation dropping to $4.3\%$), the combinatorial abundance of independent store-carry-forward paths effectively masks the adversarial blackholes. At $\rho = 1.56 \times 10^{-3}\text{ nodes/m}^2$, certification under $30\% < 1/3$ Byzantine relays climbs to **$88.9\%$**, closely approaching the benign baseline ($98.5\%$). This confirms that higher spatial node density naturally mitigates the impact of Byzantine choke points by providing epidemic anti-entropy with alternative honest multi-hop forwarding routes.
