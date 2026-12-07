# Stage 3 — Contact performance

Phase 2 retained summary, seed 20, 2 TPS, 24 nodes, Epidemic. User-reported contact_performance output.

| Metric | Static | Mobile |
|---|---:|---:|
| Fresh connects |6614|2729|
| Successful connects |3929|1581|
| Mean successful connect ms |85.036|153.098|
| P95 successful connect ms |248.531|480.641|
| Successful / completed admitted attempts |3054/7659|3637/6021|
| Mean successful attempt ms |2177.017|1340.712|

Setup success by elapsed budget (all recorded completed fresh connect attempts in denominator):

| ms | Static | Mobile |
|---:|---:|---:|
|50|1927/6614|490/2729|
|100|2464/6614|668/2729|
|250|3737/6614|1260/2729|
|500|3912/6614|1509/2729|
|1000|3929/6614|1580/2729|
|2000|3929/6614|1581/2729|

Single-run descriptive comparison, not a physical contact model. Successful admitted attempt duration already includes connection setup when applicable.

Next: contact_intervals.py joins sampled nominal 30 m geometric intervals to admitted attempt monotonic timestamps. Report complete-contact duration bins, fraction with at least one successful exchange before nominal departure (including contacts with no attempts), and unmatched attempts. Do not equate geometry with actual PHY reachability. Censored intervals excluded from complete-contact curve; static contacts may all be censored. Position sampling approximately 1 s limits temporal resolution. Verify node name correspondence and coverage before interpreting. No new routing or UDP. Use retained raw traces if available, otherwise one mobile2 run with --keep-raw, static rerun only if needed. No independent prediction or bundle novelty measurement yet.
