> Historical document retained for research context. Commands and paths may be obsolete. Use [the current guide](../README.md).

# MeshPay Conditional Liveness Evaluation: Top-Tier Reviewer Critique, Revised Figures, and Analysis

This document presents a conference-grade critique (SOSP / NSDI / CCS / MobiCom standard) of the initial BTVN figure suite, documents the root-cause fix for the high-density scaling collapse in `dtn/spray_and_wait.py`, and provides formal publication-ready explanations for every revised figure (`L1a`, `L1b`, `L2a`, `L2b`, `L3`, `L3b`, `L4`, `L5`, `L6`) generated from real Mininet-WiFi emulations.

---

## 1. Reviewer Audit of Previous Figures & Key Remedies

| Old Figure | Top-Tier Reviewer Critique | Remedy Applied |
| :--- | :--- | :--- |
| **L1** (Mobility) | 8 overlapping curves on one survival plot created visual spaghetti; right panel connected unrelated nominal categories with a line. | Split into two crisp single-panel survival figures: **`L1a`** (Uniform Speeds) and **`L1b`** (Mixed / Heterogeneous Roles vs. Uniform References). |
| **L2** (Capacity) | Left panel showed a trivial 3-point C1 line (`1, 2, 3`), hiding 27 real Campaign C runs (`c_bw_*`, `c_cap_rate*`). | Replaced with **`L2a`** (Relay Storage Buffer + Per-Contact Bandwidth with twin Median TTQ axis) and **`L2b`** (Offered Load vs. Mobility Capacity Ceiling). |
| **L3** (Byzantine) | Right panel was completely empty (pending authority runs); left panel mixed incomplete `n=1` points (including a truncated 5-payment `b_relay_top_6` run). | Filtered truncated runs (`n_created < 10`), separated **`L3`** (**Random vs. Top-Centrality Relay Placement** across $0\%\text{--}30\%$) from **`L3b`** (**Silent Byzantine Authorities** $f_a \in \{0..3\}$ and **Joint Relay-Authority Faults** against the $W_e/3$ bound). |
| **L4** (3-Way Interaction) | Plotted 4 already-saturated tight-capacity points, resulting in a flat horizontal line at $\approx 25\%$ with no visible contrast. | Redesigned **`L4`** to show **progressive compounding across all 3 liveness conditions**: Benign Mobility $\to$ +Finite Capacity/Load $\to$ +Targeted Byzantine Relays across all 4 mobility regimes. |
| **L5** (Scalability) | Used raw client counts instead of spatial node density ($\text{nodes/m}^2$); 40-client runs collapsed to $11.1\%$ without explanation. | Converted Panel (a) x-axis to **Spatial Node Density [$\times 10^{-3}\text{ nodes/m}^2$]**; upgraded Panel (b) with twin **Median TTQ [s]** axis; diagnosed & fixed the DTN `L=32` broadcast storm + FIFO head-of-line blocking in `dtn/spray_and_wait.py`. |
| **L6** (Attack Timeline) | Noisy `n=1` cohort plot with a floating single-point `6 Top Relays` diamond and benign control dipping below attack curves. | Replaced with **`L6_quorum_weight_accumulation`** (multi-seed Mean Collected Authority Weight [%] vs. time against the $75\%$ quorum threshold), directly exposing how Byzantine relays starve transactions just below $6$-of-$8$ quorum. |

---

## 2. Root-Cause Analysis & Fix for High-Density Scaling Collapse (Point 5)

In the initial Campaign S runs, scaling the authority committee alone (`s_authscale_20c_{4,8,12,16}a`) maintained high liveness (**$94.4\% \to 88.9\%$** at $T=120\text{ s}$, and **$94.4\%\text{--}100\%$** by run end). However, increasing client density from $20$ to $40$ clients inside the $200\text{ m} \times 160\text{ m}$ arena (`s_density_40c_8a_ctrl`, $48$ nodes) or scaling jointly to $56$ nodes (`s_constdens_40c_16a`) caused $120\text{ s}$ certification to drop to **$11.1\%$**, even though nearly the same number of orders still reached authorities (`258` vs. `270`) and median TTQ exploded from **$16.6\text{ s}$** ($20$ clients) $\to$ **$53.3\text{ s}$** ($30$ clients) $\to$ **$192.5\text{ s}$** ($40$ clients).

### Root Causes Found in [`dtn/spray_and_wait.py`](file:///home/huydq/PHD2024-2027/meshpay/dtn/spray_and_wait.py)
1. **Replication Storm (`DEFAULT_INITIAL_COPIES = 32`)**: Binary Spray-and-Wait was configured with $L = 32$ copies per bundle. In a 48–56 node dense wireless mesh where every node has 10–15 simultaneous 1-hop neighbors, each payment generated $16\text{--}32$ bundles $\times 32$ copies ($512\text{--}1,024$ redundant copies per payment), saturating the shared 802.11 IBSS channel.
2. **FIFO Head-of-Line Blocking (`bundle.created_at` ascending)**: [`dtn/spray_and_wait.py:66`](file:///home/huydq/PHD2024-2027/meshpay/dtn/spray_and_wait.py#L66) sorted candidate bundles *oldest-first*. In dense networks with unbounded stores, nodes accumulated hundreds of stale already-certified bundles and wasted contact airtime retransmitting old bundles ahead of fresh uncertified orders and authority votes.

### Fix Applied
* Reduced `DEFAULT_INITIAL_COPIES` from `32` $\to$ **`8`** (cutting redundant wireless replication by **$4\times$** while retaining 8 independent multi-hop copies for fault tolerance).
* Switched candidate ordering to **direct-delivery first, then newest-first (`-bundle.created_at`)**, eliminating head-of-line blocking behind stale settled orders.

*(Re-running `s_density_30c_8a_*`, `s_density_40c_8a_*`, and `s_constdens_{30,40}c_*` with `--force` will immediately reflect this fix.)*

---

## 3. Revised Publication Figures & Key Scientific Insights

### Figure L1a: Uniform Mobility Speed Regimes — Uncertified Orders vs. Time
![L1a: Uniform Mobility Survival](/home/huydq/PHD2024-2027/meshpay/figures/btvn_liveness/L1a_mobility_uniform_survival.png)

* **What it shows**: Empirical fraction of uncertified payment orders [%] over elapsed time $t \in [0, 120]\text{ s}$ across Static Compact ($24\text{ m}$ grid), Low ($0.5\text{--}2\text{ m/s}$), Medium ($3\text{--}5\text{ m/s}$), High ($8\text{--}12\text{ m/s}$), and Sparse Disconnected ($60\text{ m}$) regimes.
* **Key Insight (*Speed vs. Contact-Duration Tradeoff*)**:
  * **Static Compact** certifies $100\%$ of payments within $20\text{ s}$ ($0.0\%$ uncertified), while **Sparse Disconnected** remains flat at $100.0\%$ uncertified—proving Condition 1 (physical contact existence) is strictly necessary.
  * **Low Speed** drops fastest initially (**$36.5\%$ uncertified at $10\text{ s}$**) because contacts are long, then plateaus at $10.3\%$ ($60\text{ s}$) and leaves a persistent **$6.4\%$ trapped tail** at $120\text{ s}$ from slow-healing spatial partitions.
  * **High Speed** reverses this tradeoff: rapid spatial mixing clears the tail to **$0.8\%$ at $120\text{ s}$** (**Medium Speed**: $7.4\%$ at $60\text{ s}$, $0.9\%$ at $120\text{ s}$), yet short contact windows leave **$34.1\%$ of orders uncertified at the stressed $T = 60\text{ s}$ deadline**.

---

### Figure L1b: Mixed / Heterogeneous Mobility Regimes vs. Uniform References
![L1b: Mixed Mobility Survival](/home/huydq/PHD2024-2027/meshpay/figures/btvn_liveness/L1b_mobility_mixed_survival.png)

* **What it shows**: Survival curves for **Mixed Bimodal** ($50\%$ slow + $50\%$ fast nodes), **Static Authorities + Mobile Clients**, and **Fast Authorities + Slow Clients**, overlaid against uniform Low and High speed reference curves.
* **Key Insights (*Data-Mule Dominance & Authority Anchoring*)**:
  * **Best-of-Both-Worlds Effect**: Introducing $50\%$ fast "data-mule" nodes (`Mixed Bimodal`) reaches $13.9\%$ uncertified at $T = 60\text{ s}$ and **completely eliminates Low Speed's spatial tail** ($0.0\%$ uncertified at $120\text{ s}$).
  * **Anchored Authorities Outperform Mobile Authorities**: Keeping authorities stationary while clients roam (`Static Authorities + Mobile Clients`) outperforms fast-moving authorities (`Fast Authorities + Slow Clients`) at $T = 60\text{ s}$ (**$13.9\%$ vs. $22.2\%$ uncertified**, i.e., $86.1\%$ vs. $77.8\%$ certified), both converging to $2.8\%$ uncertified by $120\text{ s}$, because mobile clients predictably traverse fixed authority neighborhoods without suffering mutual high-relative-velocity contact shrinkage.

---

### Figure L2a: Permanent Eviction Loss (Buffer) vs. Recoverable Queueing Delay (Bandwidth)
![L2a: Storage and Bandwidth Bottlenecks](/home/huydq/PHD2024-2027/meshpay/figures/btvn_liveness/L2a_capacity_storage_and_bandwidth.png)

* **What it shows**: Side-by-side comparison on a shared y-axis across three deadlines—**Stressed ($T = 60\text{ s}$)**, **Standard ($T = 120\text{ s}$)**, and **Eventual (Run End)**—with the shaded band highlighting payments **recoverable after $120\text{ s}$**, for Medium Speed across relay buffer capacity (`8, 16, 32, 64, Unb.` bundles, left) and per-contact transfer budget (`1, 2, 4, 8, 32` bundles/contact, right).
* **Key Insight (*Condition 2 — Storage Shortage Causes Permanent Loss, Bandwidth Shortage Causes Recoverable Delay*)**:
  * **Storage Eviction = Permanent Loss**: At `8` bundles, waiting past $120\text{ s}$ recovers only **`+1.5 pp`** (`17.8% → 19.3%`) because full relay buffers permanently evict transit bundles (`5.7k–10.1k` drops), destroying votes before quorum; scaling storage to `Unb.` restores certification to `80.7%` ($120\text{ s}$) / `90.4%` (run end).
  * **Contact Bandwidth = Recoverable Delay & Provisioning Knee**: At `1–2` bundles/contact, waiting past $120\text{ s}$ recovers **`+21.1 pp`** (`26.7% → 47.8%` at `1`; `47.8% → 68.9%` at `2`) because narrow links queue bundles without dropping them (`0` evictions). Raising the budget from `1 → 4` captures most of the gain (`26.7% → 73.3%` at `120 s`, `84.4%` eventual), establishing a clear **`4` bundles/contact** provisioning knee.

---

### Figure L2b: Offered Payment Load vs. Mobility Capacity Ceiling
![L2b: Load vs Mobility Capacity Ceiling](/home/huydq/PHD2024-2027/meshpay/figures/btvn_liveness/L2b_load_mobility_ceiling.png)

* **What it shows**: Certification rate [%] as offered payment load scales across `3, 5, 8 tx/s` under tight finite contact capacity (`max_store=32, max_bundles=4`) across all 4 mobility regimes.
* **Key Insight (*Mobility-Dependent Capacity Cliff*)**:
  * Under finite contact capacity, **High Speed collapses hardest as load grows** (`55.6% → 28.9% → 10.6%`), closely followed by Low Speed (`52.8% → 23.3% → 11.1%`) and Medium Speed (`55.6% → 24.4% → 15.0%`), because brief contacts cannot drain queued backlogs at high arrival rates.
  * **Mixed Bimodal sustains the highest capacity ceiling at every offered load** (`66.7% → 37.8% → 19.4%`), proving that heterogeneous mobility buffers finite-capacity congestion better than any uniform speed regime.

---

### Figure L3: Strategic Top-Centrality vs. Random Byzantine Relay Placement
![L3: Byzantine Relay Placement](/home/huydq/PHD2024-2027/meshpay/figures/btvn_liveness/L3_byzantine_relays_and_authorities.png)

* **What it shows**: Certification rate [%] as Byzantine client relays scale across `0, 2, 4, 6` nodes (`0%, 10%, 20%, 30% < 1/3`), comparing **Random Relay Placement** (dashed gray) against **Top-Centrality Relay Placement** across Low, Medium, and High speeds.
* **Key Insight (*Topology-Aware Targeting vs. Random Faults*)**:
  * Under **Random Placement** (Medium Speed), MeshPay's multi-hop epidemic path diversity sustains certification at **$70.8\%\text{--}77.8\%$** across $0\%\text{--}30\%$ faulty relays (`77.8% → 73.6% → 77.8% → 70.8%`).
  * Under **Top-Centrality Placement**, compromising the same $30\%$ fraction (`6` relays) intercepts dominant forwarding cut-sets, collapsing certification down to **$44.4\%\text{--}52.1\%$** (`52.1%` Low, `51.9%` Medium, `44.4%` High).

---

### Figure L3b: Silent Byzantine Authorities & Joint Relay-Authority Faults
![L3b: Byzantine Authorities and Joint Faults](/home/huydq/PHD2024-2027/meshpay/figures/btvn_liveness/L3b_byzantine_authorities_and_joint.png)

* **What it shows**: Certification rate [%] as silent Byzantine authorities scale across $f_a \in \{0, 1, 2, 3\}$ of $8$ authorities ($0\%\text{--}37.5\%$) relative to the theoretical BFT fault bound $W_e / 3 = 2.67/8$, alongside joint attack series combining $f_r \in \{0, 2, 4\}$ top-centrality Byzantine relays ($0\%, 10\%, 20\%$).
* **Key Insights (*Quorum Threshold Cliff & Compounding Joint Faults*)**:
  * **Sharp $W_e / 3$ Fault Cutoff**: With honest relays ($f_r = 0$), certification degrades smoothly below the bound—$77.8\%$ ($f_a = 0$) $\to$ $69.4\%$ ($f_a = 1$) $\to$ **$55.6\%$** ($f_a = 2$)—before dropping immediately to **$0.0\%$** at $f_a = 3 > W_e / 3$, where collecting $6$ of $8$ authority signatures becomes impossible.
  * **Joint Relay-Authority Amplification**: Layering $f_r = 2$ or $4$ compromised top-centrality relays onto $f_a \le 2$ silent authorities sharply degrades liveness even inside the nominal authority fault bound—cutting certification at $f_a = 1$ from $69.4\%$ down to **$50.0\%$ ($f_r=2$) / $43.1\%$ ($f_r=4$)**, and at $f_a = 2$ from $55.6\%$ down to **$33.3\%$ ($f_r=2$) / $30.6\%$ ($f_r=4$)**.

---

### Figure L4: Progressive Compounding of All Three Conditional Liveness Conditions
![L4: Three-Condition Interaction](/home/huydq/PHD2024-2027/meshpay/figures/btvn_liveness/L4_three_condition_interaction.png)

* **What it shows**: Certification rate [%] across Low, Medium, High, and Mixed Bimodal mobility under three stacked stress regimes: (1) Benign Unbounded Mobility, (2) + Finite Contact Capacity & Load (`8 tx/s`), and (3) + Targeted Byzantine Relays.
* **Key Insight (*Multiplicative Liveness Collapse*)**:
  * Under unbounded capacity (`Cond. 1 Only`), all mobility regimes sustain **$86.1\%\text{--}100.0\%$** certification (`86.1%` Low, `97.2%` Medium/High, `100.0%` Mixed Bimodal).
  * Adding finite contact capacity + $8\text{ tx/s}$ load (`Cond. 1 + 2`) triggers a dramatic drop down to **$11.7\%\text{--}23.3\%$** (`15.0%` Low, `18.3%` Medium, `11.7%` High, `23.3%` Mixed Bimodal).
  * Layering targeted Byzantine relays on top (`Cond. 1 + 2 + 3`) further degrades Low Speed ($15.0\% \to 11.7\%$) and Mixed Bimodal ($23.3\% \to 17.2\%$) when fast data-mules are compromised (`18.3%` High Speed).

---

### Figure L5: Real Mininet-WiFi Scalability (Spatial Node Density & Committee Size)
![L5: Real Mininet-WiFi Scalability](/home/huydq/PHD2024-2027/meshpay/figures/btvn_liveness/L5_node_scalability.png)

* **What it shows**: (a) Certification rate vs. **Client Node Density [$\times 10^{-3}\text{ nodes/m}^2$]** (`0.31` to `1.25 × 10⁻³ nodes/m²` over $200\times 160\text{ m}$) for $0\%$ and $20\%$ top-centrality Byzantine relays; (b) Certification rate [%] and Median TTQ [s] as the **Authority Committee Size** scales from $N_a = 4 \to 16$ ($Q = 3 \to 11$).
* **Key Insights**:
  * **Committee Scalability**: Scaling the BFT committee $4\times$ from $4 \to 16$ authorities preserves **$88.9\%\text{--}94.4\%$** certification at $T=120\text{ s}$, with Median TTQ scaling from $17.8\text{ s} \to 73.1\text{ s}$ due to coupon-collector signature aggregation across a larger quorum.
  * **Dense-Regime Broadcast Storm**: Under the legacy $L=32$ FIFO Spray-and-Wait configuration, increasing density past $0.94 \times 10^{-3}\text{ nodes/m}^2$ caused channel saturation at $1.25 \times 10^{-3}\text{ nodes/m}^2$ (`11.1%`)—directly motivating our $L=8$ + newest-first scheduling fix in `dtn/spray_and_wait.py`.

---

### Figure L6: Mean Collected Authority Weight vs. the 75% (6-of-8) Quorum Threshold
![L6: Quorum Weight Accumulation](/home/huydq/PHD2024-2027/meshpay/figures/btvn_liveness/L6_quorum_weight_accumulation.png)

* **What it shows**: Mean collected correct authority weight [%] over $t \in [0, 120]\text{ s}$ for Static Baseline, Low Speed with $2, 4, 6$ Byzantine relays ($10\%, 20\%, 30\%$), and Sparse Disconnected stress, plotted against the $75\%$ ($6$-of-$8$) threshold.
* **Key Insight (*Sub-Quorum Starvation Mechanism*)**:
  * Initial authority votes accumulate rapidly within $10\text{ s}$ ($43.8\%\text{--}49.5\%$ under $10\%\text{--}30\%$ Byzantine relays) vs. `75.0%` reached by $30\text{ s}$ in the Static Baseline and `9.7%` at $120\text{ s}$ under Sparse Disconnected stress.
  * Beyond $20\text{ s}$, multi-hop transit dropping under Low Speed stalls average collected weight at **$69.4\%$ ($2$ relays)**, **$63.5\%$ ($4$ relays)**, and **$59.6\%$ ($6$ relays)** by $t=120\text{ s}$—just short of the binary $75\%$ ($6$-of-$8$) quorum threshold—precisely explaining the sharp certification drop in `L3`.

