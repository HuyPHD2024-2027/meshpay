# MeshPay analytical research roadmap (simplified)

Use the existing TCP transport and classical DTN routing. No UDP implementation, new routing algorithm, radio changes or large experiment campaign at this stage.

| Stage | Goal | Deliverable |
|---|---|---|
| 1 — Reliable baseline (original phases 0–2) | Reproducible experiments and TCP correctness | Completed |
| 2 — Wireless timing (original phases 3–4) | One Wi-Fi 6 timing formula, validated at native transmission level | Phase 3 complete; Phase 4 raw-trace comparison pending |
| 3 — Contact and dissemination (original phases 5–6) | Explain effective exchange time and successful forwarding during mobile contacts | One contact model and measured comparison |
| 4 — Payment performance (original phases 7–9) | Relate dissemination to quorum completion and payment throughput | One end-to-end analytical model with experimental comparison |

## Current stage: wireless timing

For acknowledged HE-SU data attempts, use the standard-inspired access sequence AIFS + random backoff + PPDU + SIFS + Block ACK. In the configured HE20 MCS7 emulator the expected modeled service in microseconds is:

S(L,CW,D) = 34 + 4.5 CW + 52 + 13.6 ceil((22+8L)/1170) + D.

L is the padded aggregate PSDU in bytes; D=48 for successful HE attempts, D=75 for failed HE attempts. Realized service replaces 4.5 CW by 9 b (actual backoff slots). For a successful attempt with CW=15, S=201.5+13.6 ceil((22+8L)/1170). AIFS=34, fixed 44-us preamble/8-us extension, simplified service/tail bits, and fixed response are emulator assumptions, not a universal IEEE 802.11ax timing implementation. Reference: Khorov et al., DOI 10.1109/COMST.2018.2871099.

Run meshpay.analysis.radio.timing_table on retained native traces. It groups by actual PSDU, CW and outcome, counts aggregate attempts once, and compares predicted PHY and MAC service with native counters. No exchange attribution needed. Report actual frame-size groups, counts, mean-backoff error, realized reconstruction error and PHY mismatches. Reuse existing two-node, three-node-low and three-node-concurrent runs before considering additional experiments.

The trace service counter excludes extra frozen-backoff and queueing delays; it is not pure RF airtime or elapsed access time. If contention causes substantial additional delay, measure that separately before extending the model. The current runs are not saturated; do not claim independent wireless capacity validation or hardware accuracy. Preserve native traces until the new compact report is verified.

Keep prior Bianchi references and detailed diagnostics as optional supporting material, not separate required milestones. Do not start new UDP or DTN experiments to complete this timing audit.
