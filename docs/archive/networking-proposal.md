> Historical document retained for research context. Commands and paths may be obsolete. Use [the current guide](../README.md).

# Network measurements and adaptive forwarding proposal

The completed datasets contain 216 Campaign T runs and 84 mobility/capacity liveness runs. The 48 Byzantine relay stress cases remain pending. The Campaign T zero-exchange run at 40 nodes, eight authorities, 5 payments/s and seed 22 requires diagnosis before causal congestion claims.

## Measured motivation

At 2 payments/s, low-speed liveness cases average 77.45% certification by 60 seconds, compared with 25.28% at high speed. At 0.5 payments/s, limiting stores to 16 bundles gives 30.19%, while combining that store limit with a two-bundle exchange budget gives 50.19%. At 2 payments/s, the baseline achieves 63.84% and the two-bundle exchange limit achieves 14.68%. A fixed small budget therefore has a substantial load-dependent cost. Adaptive pacing is a testable hypothesis.

In Campaign T at eight authorities and 48 nodes, increasing offered load from 1 to 5 payments/s reduces timely goodput from 0.94 to 0.64 payments/s. At 24 nodes goodput rises from 1.00 to 3.33. Both topology and load belong in the routing evaluation.

## Alternative network figures

1. A Pareto scatter plot with unique delivered payload bytes per modeled airtime second horizontally and timely certification vertically. Connect matched routing variants for each seed. This directly tests whether additional radio effort improves application completion. Current aggregate interface counters support an RX+TX cost proxy. Unique payload and airtime require trace reconstruction.
2. An aligned timeline of queue occupancy, unique forwarded bytes, MAC retries, active peers and certificate completions. Select a sparse and a dense case at the same offered rate. Overlay observed contact and exchange intervals. This can reveal whether queue growth precedes exchange stalls. Retain the per-node traces required to construct this.
3. An empirical distribution of useful contact bytes, with successful exchanges and interrupted exchanges shown separately. Estimate bytes that fit within an observed contact and compare against selected batch size. A paired difference plot can then show the effect of adaptive batch budgets.
4. A per-bundle replication distribution. Plot radio transmissions per unique delivered bundle, grouped by hop count and payload size. Correlate wasted copies with inventory age and overlapping exchanges. Attribute immediate returns and concurrent arrivals only when identifiers and event order establish them.
5. A paired improvement plot for each radio or routing change, with timely goodput improvement on one axis and airtime reduction on the other. Show each seed. This provides a direct acceptance criterion for interventions.

These figures require explicit treatment of observation windows and missing measurements. The existing peer-exchange phase counters describe application/TCP stages. Mapping them to individual radio transmission opportunities requires frame-level timing.

## Wi-Fi 6 experiment design

First reproduce the calibrated ax5 baseline and record emulator binary and patch hashes, channel width, modeled MCS, aggregation settings and propagation model. Check which features the installed emulator actually models. Measure modeled airtime separately from packet timestamps and interface counters.

Use 32 and 48 total nodes with eight authorities at 1 and 5 payments/s, matched seeds 20–22. Change channel width, modeled MCS and aggregation limits individually. Keep node positions, mobility, offered traffic, protocol and buffers fixed. Include a baseline rerun alongside each experimental block. Wider bandwidth changes noise and contention assumptions and requires recalibration. An MCS change must use the corresponding error model. Claim OFDMA, MU-MIMO or spatial-reuse gains only after verifying implementation support.

Retain radio-frame traces, TCP flags and sequence numbers, exchange start/end and phase events, peer inventories, bundle IDs, queue occupancy and contact events. Report unique payload delivery, retries per attempted unicast, modeled airtime, completed-exchange tail duration, timely certification and total interface RX/TX separately.

## Proposed adaptive routing policy

Use local destination encounter predictability, free buffer fraction, recent exchange success, estimated contact duration, estimated useful bytes per second, bundle age and remaining TTL. PRoPHET supplies an established encounter-history baseline.

At a contact, estimate a transfer budget from conservative remaining contact time times recent useful byte rate. Rank candidate peers by destination predictability and transfer success, with penalties for queue pressure and transmission cost. Bound the number of copies and retain a bounded exploration allowance. Lower replication when queues grow, and cautiously increase it when spare capacity and poor destination reachability justify it. Forward directly to a destination when feasible. Apply inventory freshness checks before transmission.

Keep forwarding based on generic bundle metadata. Evaluate payment quorum and certification in the application layer. A separate application scheduler could expose deadlines and priorities as explicit metadata.

## Deep reinforcement learning extension

Train a shared policy centrally with local execution at each node. A masked discrete action selects a feasible peer, a replication allowance and a budget bin. Always mask actions exceeding storage, copy or contact budgets. Include a hold action and a deterministic fallback.

Use a reward for unique destination deliveries and penalties for transmitted bytes, measured or modeled airtime, expiry and eviction. Delayed acknowledgements require explicit credit assignment. Evaluate certificate completion independently to detect policies that improve aggregate delivery while starving quorum-critical returns.

The 216 aggregate runs do not provide action-level counterfactual training data. Collect interaction trajectories with exploration in emulation, preserving a held-out test set. Split by mobility seed and topology rather than randomly splitting events from the same run.

Compare Epidemic, Spray-and-Wait, PRoPHET, deterministic adaptive forwarding and the learned policy. Match radio settings and injection schedules. Ablate contact prediction, queue penalties, replication adaptation and learned peer selection. Report per-seed ranges, tail latency, zero-delivery cases, fairness across senders and policy inference cost.

## Sources

PRoPHET encounter prediction and asymmetric delivery estimates are described in [RFC 6693](https://www.rfc-editor.org/rfc/rfc6693).

Related learned forwarding designs include [Learning an Adaptive Forwarding Strategy for Mobile Wireless Networks](https://arxiv.org/abs/2207.11386) and [Relational Deep Reinforcement Learning for Routing in Wireless Networks](https://arxiv.org/abs/2012.15700). They motivate candidate features and learning architectures. Performance in MeshPay remains to be measured.
