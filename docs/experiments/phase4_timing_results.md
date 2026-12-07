# Phase 4 timing results (existing TCP calibration)

Source: user-provided phase4_review.tar.gz, both airtime_analysis/attempts.csv and timing_audit.json files. Native revision ax5-audit-r3, seed 101, 5 m, three nodes, two TCP initiators; configured 8 and 40 exchanges/s. Source fingerprint 194d57fe67f3160235182a35980860d405f8374cf04c61d9cb6c5b857b289f3d.

| Case | HE attempts | PHY mismatches | Exactly attributed exchanges | Formula MAC service us | Trace MAC service us | Relative mean error |
|---|---:|---:|---:|---:|---:|---:|
| Phase 3 isolated |1515|0|149|1743.540|1729.587|+0.807%|
| Low load |2985|0|300|1702.217|1708.277|-0.355%|
| Concurrent |2322|0|65|1721.426|1749.188|-1.587%|

The 65-exchange concurrent subset is below the earlier 100-exchange audit gate. Total 6822 unique HE attempts across the three runs, zero PHY mismatches. The two Phase 4 CSVs were independently recomputed in this review (5307 HE attempts, zero PHY mismatches).

## Per-size comparison from retained Phase 4 CSVs

Pooled successful initial (stage 0) HE attempts on 5180 MHz, 5295 total. Selected common PSDU sizes; no exchange matching required. These older CSVs omit actual CW and drawn backoff. MAC reference assumes CW=15 and response=48 us. It is not a matched-CW validation; actual CW can vary by AC or virtual collision even at stage zero. All six groups have identical analytical and observed PHY duration. Error=(reference/trace-1)*100.

| PSDU B | Attempts | PHY formula/trace us | MAC CW15 reference us | MAC trace mean us | Error % |
|---:|---:|---:|---:|---:|---:|
|96|1061|65.6|215.1|210.447|+2.211|
|120|843|65.6|215.1|217.475|-1.092|
|192|824|79.2|228.7|229.945|-0.541|
|288|341|79.2|228.7|243.388|-6.035|
|380|1075|92.8|242.3|237.540|+2.004|
|2652|524|310.4|459.9|475.873|-3.357|

Next: run timing_table on native raw traces to group by actual CW, size and outcome. No new emulation required. No claim that every reference group is within 5%. The previous independently frozen TCP hypothesis is not validated (+52.53% isolated error); outside this native timing scope. These are emulator counters, not physical hardware measurements. Existing runs do not establish saturated capacity.

## Final native per-attempt audit (user-reported timing_table output)

| Scenario | HE attempts | PHY formula = trace (us) | RF formula = trace (us) | Mean MAC formula (us) | Mean MAC trace (us) | Error | Max realized error (ns) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Low load |2985|111.685092|143.642211|261.317755|262.730318|-0.537647%|0|
| Concurrent |2322|113.680276|145.652713|263.265547|265.172524|-0.719146%|0|
| Pooled by attempt count |5307|112.558055|144.521877|262.169983|263.798869|-0.617473%|0|

Zero PHY and response mismatches in both runs. Duplicate aggregate member rows removed: 1416 and 799. The six common successful PSDU groups above are now confirmed to have CW=15 in the native raw-trace audit. The 288-byte group retains -6.034686% pooled mean error; some sparse groups differ more (including one CW31 attempt at 728 bytes, +69.0594%). Realized-backoff reconstruction is exact for all groups, but mean-backoff errors need not be below 1% in each group; observed aggregate sizes/outcomes can be associated with backoff selection. No claim of independent prediction or uniform per-size accuracy. This completes the scoped Phase 4 wireless timing comparison. The separate isolated per-attempt timing_table output was not supplied; Phase 3 PHY and exchange-level audit remain available. No further emulation required for this scoped conclusion. Unit-test execution on user's checkout not reported. Next: contact performance, retaining TCP and classical DTN protocols.
