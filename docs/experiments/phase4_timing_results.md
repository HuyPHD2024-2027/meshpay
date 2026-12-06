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
