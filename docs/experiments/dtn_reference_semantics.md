# DTN7-inspired MeshPay baseline (native Python)

This experiment modifies the existing MeshPay DTN stack. It does not launch DTN7, change the bundle format to BPv7, or implement TCPCLv4. The upstream reference is [DTN7-rs Epidemic](https://github.com/dtn7/dtn7-rs/blob/dc26e2adcb506227d3c205bb25aa1a003d6688fd/core/dtn7/src/routing/epidemic.rs).

## Changes

- Existing CLI modes and daemon entry points remain: epidemic, spray-and-wait, prophet.
- Epidemic uses per-peer receipt history instead of transmitting growing summary vectors. The small opening control message still carries routing metadata for PRoPHET and a removal generation. Receiver ACKs identify retained bundles, not merely decoded bundle IDs. Rejected transfers are not marked as successful.
- A removal generation invalidates obsolete possession history after eviction, expiry or discard. This is a conservative MeshPay extension, not a feature copied from DTN7. A delayed ACK from an earlier generation of the same daemon cannot reintroduce stale history.
- Final-destination bundles are not forwarded onward. Copies held by other nodes are not globally deleted.
- Generic storage no longer interprets confirmation-order payloads to automatically delete other bundles. This removes unauthenticated application-driven pruning. Explicit application-level pruning is not newly implemented.
- Oversized bundles are rejected before existing data is evicted. The existing relay-first oldest-first replacement policy is preserved for controlled comparisons. Store capacity still refers to the current logical payload-byte accounting.
- TCP batching, discovery, radio patch, Byzantine hooks, and S&W/PRoPHET forwarding rules remain. The exchange wire format is revised: run homogeneous daemon versions. This is an incremental alignment, not a protocol-compatible port of DTN7.

## Test and comparison

```bash
python3 -m unittest discover -s tests/unit/dtn -p test_reference_semantics.py -v
python3 -m unittest discover -s tests/unit/radio -p test_pure_airtime.py -v
python3 -m meshpay check all
```

Compare the baseline branch and this branch with identical routing mode, mobility seed, offered load, time windows, capacity and installed native binary. Run 16c/8a and 20c/8a, 2 tx/s, 360 s generation, 120 s settle, then repeat across seeds. Retain the native v2 trace and extract RF-only statistics with:

```bash
python3 -m meshpay.analysis.radio.pure_airtime RUN/radio_v2.jsonl.gz --output RUN/rf_only
```

The standalone reference is 616 us data PPDU, 744 us RF including modeled responses, and 1214 us expected isolated MAC service. Live traffic can differ in aggregation, frame sizes, retries and contention.

## Limitations and gates

Live root-level wireless tests are required before merging. Coarse removal-generation invalidation can cause additional retransmissions in saturated stores; measure that explicitly. Removing confirmation pruning can increase retained obsolete bundles and airtime; compare separately from the history change where possible. Neither direction of performance change is assumed. The existing batching remains atomic at message decoding; streaming and S&W copy accounting on ambiguous transfers need separate follow-up. Radio fidelity is unchanged: ax5-audit-r3 is a custom HE-SU approximation, not a validated full Wi-Fi 6 implementation. Native trace arithmetic checks do not prove physical fidelity.
