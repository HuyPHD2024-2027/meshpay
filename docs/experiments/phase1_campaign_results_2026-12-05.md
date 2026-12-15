# Phase 1 measured results — 2026-12-05

User-provided phase1_report.json (uploaded as Pasted text(20261205-201419).txt) was inspected in full. Both cases report status observed, baseline_comparable=true and no validity errors. 16 clients, 8 authorities, Epidemic, seed 20, 2 offered TPS, 120 s generation + 60 s settlement. The raw report remains in the user's local summary archive; this document records selected measured aggregates, not an independently replayed experiment.

| Metric | Static | Mobile |
|---|---:|---:|
| Created / confirmed / accepted | 240 / 213 / 174 | 240 / 85 / 68 |
| Confirmation percent | 88.75 | 35.4167 |
| Confirmed TPS over observation | 1.183328 | 0.472221 |
| Nominal simultaneous pairs (mean) | 276 | 28.8677 |
| Successful / failed fresh connects | 3686 / 2744 | 1482 / 1142 |
| Successful connect p95 ms | 254.202 | 465.326 |
| Failed connect mean ms | 1000.599 | 1000.964 |
| Successful / failed completed admitted attempts | 3120 / 6274 | 3632 / 2562 |
| Abort fraction | 0.667873 | 0.413626 |
| Successful attempt mean ms | 2132.653 | 1314.651 |
| Inbound admission refusals | 405 | 18 |
| Previously productive waiting sessions at refusal (mean) | 4.348 | 4.778 |
| Bundle attempts / receiver retention matches | 214960 / 178580 | 163359 / 145110 |
| Receiver retention without sender ACK | 31094 | 17845 |
| Orders reaching >=6 authorities | 236 | 156 |
| Orders signed by >=6 authorities | 236 | 156 |
| Orders with >=6 delivered / valid votes | 213 / 213 | 85 / 85 |
| Native SYN observed / all fresh connect samples | 4677 / 6430 | 1829 / 2624 |
| Repeated SYN frame IDs | 3 | 0 |

Failed phases (static/mobile): connect 2744/1142; sv_recv 2849/1054; ack_recv 580/306; batch_recv 93/60; sv_send 8/0. No matched ARP request/reply timing samples in either case. Native SYN visibility is incomplete; absence of an observation is not proof of no transmission.

The mobile shortfall comprises 84 orders below six reached authorities and another 71 below six returned valid votes. No additional signing/validation/quorum shortfall is observed in these benign cases. Receiver retention is possession at snapshot, not necessarily a new replica. Nominal geometry is not effective link reachability. Refusals during persistent waits establish resource pressure, not causation for all payment failures. Summary-reception duration is not exclusively TCP latency. No independent instrumentation-off control; one seed per topology, descriptive comparisons only.

Local user-reported regression verification: benchmark 58 passed, 1 failed; DTN+radio 70 passed, 3 failed. Total 128 passed, 4 failed. The same four failures were documented in Phase 0: invalid attack-duration fixture, standalone TTL expectation (120 vs 300), Spray-and-Wait sync digest, continuous-contact batch drain. No new observed failures. Tests not independently executed by the assistant.

Summary-only retention is now default for successful Phase 1 and standalone wrapper runs; raw traces cannot be reconstructed from summaries. Full archives and raw directories remain opt-in. The legacy archive migration requires explicit deletion after verification.

Phase 2 may investigate definite session lifecycle and cleanup defects using focused tests; no arbitrary timeout, routing, radio, or quorum tuning. Missing SYN observations and summary-reception causes remain unresolved. No further Phase 1 emulation required for this scoped diagnostic milestone.
