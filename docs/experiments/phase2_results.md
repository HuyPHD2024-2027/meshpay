# Phase 2 — transport lifecycle corrections

Tested implementation f61b711c. User-reported focused tests: 9 passed. Combined benchmark/DTN/radio: 134 passed, four inherited failures (attack duration, TTL fixture, Spray-and-Wait sync, continuous contact drain). No new observed regression failures.

Matched seed 20, 2 TPS, 16 users and 8 authorities, 120 s generation and 60 s settlement. User-provided Phase 2 CSV and diagnostic report, compared with committed Phase 1 report. No routing, radio, timeout or quorum parameter changes.

| Metric | P1 static | P2 static | P1 mobile | P2 mobile |
|---|---:|---:|---:|---:|
| Fresh connect success fraction | 0.5733 | 0.594043 | 0.5648 | 0.579333 |
| Successful connect p95 ms | 254.202 | 248.531 | 465.326 | 480.641 |
| Outbound abort fraction | 0.667873 | 0.601253 | 0.413626 | 0.395948 |
| Inbound refusals | 405 | 420 | 18 | 21 |
| Receiver retention matches | 178580 | 178987 | 145110 | 146928 |
| Sender ACK matches | 147486 | 124517 | 127265 | 123247 |

Both Phase 2 rows reported observed. Mobile stale-session evictions: 275 (diagnostic event counts). The correction is exercised, but evictions are not counterfactual avoided failures. The full report remains in the user's archive. Prior conversational analysis reported confirmed payments 221/240 static and 101/240 mobile, accepted 174 and 61 respectively; these end-to-end aggregates should be cross-checked against the archived report before publication.

The experiment is descriptive (one run per topology); cannot infer causal or statistically significant performance improvements. Receiver retention does not imply newly created copies, and sender ACKs are not equivalent to delivery. ACK counts declined; mobile connect p95 and inbound refusals increased. Persistent inbound slot policy and causes of summary latency remain unresolved. No arbitrary tuning undertaken. Phase 2 is a scoped correctness milestone, not proof of optimal transport.

Proceed to Phase 3 isolated PHY/MAC timing model. Do not use the Phase 2 results as radio calibration samples.
