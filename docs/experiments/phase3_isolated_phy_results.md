# Phase 3 isolated PHY/MAC timing audit (2026-12-06)

Source: user-provided preflight_summary.json, timing_audit.json, pure_airtime summary and analytical_reference.json for results/phase3_phy_20261206_032039/00_two-node_seed101_rate4_trial0. Native source fingerprint 194d57fe67f3160235182a35980860d405f8374cf04c61d9cb6c5b857b289f3d; revision ax5-audit-r3. Scoped calibration --phases two-node, seed 101, 5 m, 4 exchanges/s Poisson, 60 s generation. Seed 101 was used in prior exploratory work, so the runner's heldout label does not establish a fresh independent holdout.

229/229 exchanges completed; 149 exactly attributed (65.0655%), no failed exchanges, no queue remaining. Complete trace, no pending frames or rejected new frames at shutdown. 2851 unique physical attempts, 1515 HE attempts, 675 duplicate aggregate-member records removed. HE formula mismatches 0, maximum error 0 ns.

## Model (emulator-specific, not hardware validation)

HE-SU 20 MHz MCS7, one stream, 234 data subcarriers, 64-QAM, rate 5/6: Ndbps=1170, symbol=13.6 us, nominal PHY rate=86.0294 Mbps. Padded aggregate PSDU length L in bytes. Native member length is 4+4*ceil((MAC bytes+4)/4), including delimiter and modeled FCS. PPDU us = 52+13.6*ceil((22+8L)/1170). Fixed 52 us includes modeled preamble 44 and extension 8. This is a simplified HE model, not a full IEEE standard implementation.

Isolated mean service for observed attempt g: 34+9*CW_g/2+PPDU(L_g)+response_g. Successful modeled response interval 48 us includes SIFS 16 and response RF 32. Failed attempts use modeled timeout; no-ACK cases differ. Four illustrative PSDUs [504,504,2912,160]: 616 us data RF, 744 us RF including response, 1214 us mean isolated service (CW=15). Not actual TCP exchange measurements.

| Quantity | Observed or predicted |
|---|---:|
| Mean conditioned formula us | 1743.5395973154361 |
| Mean modeled radio service us | 1729.586577181208 |
| Relative mean error | +0.008067257411865425 |
| Within-run paired bootstrap interval | [-0.0018573916324998718,0.018520416666340633] |
| Max realized reconstruction error us | 2.2737367544323206e-13 |
| Mean elapsed attributed span us | 44029.179181208056 |
| Mean attributed attempts | 6.738255033557047 |
| Attributed retry attempts | 1 |
| Frozen independent prediction us | 2638.1 |
| Frozen relative error | +0.5252777945926481 |

Frozen prediction SHA256 94a6aecd16fa27daecc0827d44ee576a2fa1ebbe8f5ce8577b48d579e134750a. Five messages, six standalone TCP ACKs (11 groups), no inter-message aggregation or delayed/piggyback ACK. Prediction fails agreement with observed service. Do not tune against this sample and then claim independent validation. Exact subset selection may bias results; one seed gives no independent-seed uncertainty estimate. Within-run bootstrap may underestimate uncertainty. Elapsed span includes gaps and possibly trailing TCP ACKs, not necessarily application completion latency. No contention/load prediction verified. Raw trace retained locally; no independent execution by assistant.

Next: extract per-exchange frame/ACK/aggregation distributions and verify message sizes against worker; preserve compact summaries before raw cleanup. Phase 4 contention separately; Phase 5 TCP packetization/elapsed capacity separately.
