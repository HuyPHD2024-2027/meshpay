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

## Nominal contact analysis (user-reported mobile2 rerun)

64 sampled 30 m contacts, 13 complete; all 13 have a successful exchange within the interval (4 between 20 and 60 s, 9 at least 60 s). No complete contacts under 20 s. Of 5,878 admitted attempts, 2,947 match a nominal contact at attempt start; 2,926 start outside the sampled radius (1,503 successful), 5 outside position observation (2 successful). These are not measurements of actual RF range or proof that packets traversed >30 m. Residual time bins exclude right-censored contact ends:

| Remaining nominal time (s) | Attempts | Successful within interval |
|---|---:|---:|
|0–1|20|5|
|1–2|24|12|
|2–5|61|35|
|5–10|114|72|
|10–20|183|95|
|20–60|819|554|
|>=60|659|461|

Total 1,880 attempts with observed nominal end; 1,234 successful within. Single-run, repeated pair/contact observations, sample-and-hold about 1 s. Not an independently validated model; no inference of causal duration effect. Next: offline geometric threshold sensitivity at 20, 40, 50 and 60 m, with 30 m baseline; these are analysis thresholds, not proposed radio settings. Do not select a radius solely by matching success. Preserve raw traces. No new emulation for sensitivity.

## Radius sensitivity (same mobile2 trace)

| Radius m | Contacts | Complete | Matched / 5878 | Outside-radius successful attempts |
|---:|---:|---:|---:|---:|
|20|41|11|1554|2319|
|30|64|13|2947|1503|
|40|79|11|4488|560|
|50|100|4|5866|0|
|60|126|4|5873|0|

At every radius five attempts lack position coverage (two successful). At 50 m seven attempts start outside the radius, none successful; at 60 m none start outside. Thresholds are postprocessing definitions, not independently established radio ranges. Complete contacts with within-contact success: 11/11, 13/13, 11/11, 3/4, 0/4, respectively. At 60 m none of the four complete contacts has an admitted attempt. Larger radius increases censoring and changes residual-time sample populations; do not infer causal effects or select a threshold by match rate alone. Next use distance at attempt start and empirical outcome, without requiring a fixed contact boundary; inspect radio/discovery configuration before interpreting the approximately 50 m envelope. No new run needed for this descriptive step.

## Distance at admitted attempt start (same mobile2 trace)

User-reported contact_distance output: 5878 completed admitted attempts, 3407 successful; 5873 position-matched, 3405 successful. Five missing position coverage (two successful).

| Distance m | Attempts | Successful | Mean successful attempt ms | Distinct unordered pairs |
|---|---:|---:|---:|---:|
|0–10|320|205|1217.425|16|
|10–20|1234|881|1068.480|40|
|20–30|1393|816|1375.176|60|
|30–40|1541|943|1219.253|71|
|40–50|1378|560|1560.840|81|
|50–60|7|0|NA|7|
|>=60|0|0|NA|0|

The matched success fraction is 3405/5873. Distance is sampled at attempt initiation, not necessarily throughout the exchange. This is conditional on completed admitted attempts, not all encounters or bundle-copy opportunities. Repeated attempts and pairs are dependent. Sparse observations beyond 50 m cannot establish a hard range. Non-monotonicity and short-distance failures show why a perfect geometric exchange assumption is inadequate. No causal inference or independent validation. Descriptive contact characterization complete; next model Epidemic dissemination using actual new bundle admissions and at-risk susceptible node pairs. Do not equate a successful exchange or receiver possession with a new replica. Existing raw traces should be inspected first. No additional radio calibration or routing changes. Unit-test execution not confirmed.

## Routing-independent payment delivery reconstruction (mobile2 rerun)

User-reported payment_delivery summary: 240 created, 81 confirmed, 81 reconstructed weighted quorums; no confirmation/quorum count mismatches or negative certificate gaps. Mean certificate gap 0.001261549 s; mean confirmed latency 41.060317 s, reconstructed mean quorum latency 41.059056 s. Confirmed TPS 0.449998895 over observation, confirmation fraction 81/240. Same-run reconstruction, not prediction. 1325/1920 order legs delivered, 918/1920 valid returned responses; zero missing response stage boundaries. Observed successful-only forward and return stage means 28.643553 and 13.734604 s, respectively, over different populations; do not sum them to predict payment latency. Application-observed stage boundaries include scheduling and processing.

| Deadline s | Eligible | Quorum | Confirmed |
|---:|---:|---:|---:|
|1|240|0|0|
|2|240|0|0|
|5|240|3|3|
|10|240|15|15|
|20|240|39|39|
|30|240|50|50|
|60|240|59|59|

Next: freeze empirical joint per-payment authority response times from calibration; evaluate on a separate run. For fixed deadline D<=60 s, retain missing votes as not received by D, compute weighted quorum time per calibration vector and compare predicted CDF, conditional mean latency and deadline-qualified TPS on independent data. Preserve dependence among authorities rather than assume independent votes. Full observation-window throughput needs per-payment remaining follow-up and a calibrated CDF covering that horizon; do not extrapolate 60 s results to all payments. Unit-test execution not confirmed.

## Separate-seed prediction (60 s deadline)

User-reported frozen-model evaluation: calibration seed 20, evaluation seed 21, 240 eligible payments each. Predicted 59 confirmations (24.5833%), observed zero by 60 s. Predicted deadline-qualified TPS 0.32777705, observed 0. Predicted conditional mean latency 19.018202 s, observed undefined. Maximum sampled CDF error 24.5833 percentage points. Prediction fails on this evaluation; no retuning or exclusion of the evaluation seed. Zero deadline confirmations does not establish zero full-window confirmations. Evaluation validity and forward/return reachability breakdown still need inspection. The test demonstrates a failure of transfer of the unconditional empirical joint response distribution, not of weighted quorum arithmetic. Next inspect existing evaluation report and canonical payment delivery stages; no additional emulation required for diagnosis. If valid, model network delivery conditioned on independently available network state and evaluate on separate seeds; do not use observed target payment outcomes as predictors. Multi-seed uncertainty is necessary. No claim of independent predictive accuracy or universal cross-routing generalization.

## Seed 21 full-window diagnosis

User-reported canonical payment_delivery output: 240 created, 12 confirmed and 12 reconstructed quorums, no count mismatches, no negative certificate gaps, mean certificate gap 0.003222704 s. Confirmed TPS 0.066666519; mean confirmed latency 124.713841 s. 1164/1920 order legs delivered, 703/1920 valid returned responses, no missing response stage boundaries. Successful-only mean order and response stage durations 39.250100 and 6.135785 s. All 240 have >=60 s follow-up; zero confirmations and reconstructed quorums within 60 s. Compared with seed 20: 81/240 vs 12/240 confirmations; response coverage 918/1920 vs 703/1920. Mean confirmed latency comparison is conditional on different successful populations. Reduced delivery coverage and delayed quorum completion are observed, not proof of a particular mobility or congestion cause. Weighted quorum reconstruction remains exact in count on both runs; cross-seed prediction remains failed. Next inspect existing per-order authority legs and geometry from both runs; distinguish forward reachability, return reachability and clustering of votes across orders. No new radio or routing experiments, no refitting on seed 21 and calling it independent validation. Evaluate any future network-conditioned model on a separate seed with features available independently of target payment outcomes. Benchmark validity report and unit-test execution not yet supplied.

## Temporal reachability diagnosis (60 s)

User-reported quorum_reachability output, 240 eligible payments and 186 position samples per run. Seed 20/21 actual forward legs 1109/755, returned legs 776/576, forward quorum counts 90/0, return quorum counts 59/0. At this deadline seed 21 never reaches sufficient authorities in the forward direction. This is an observed bottleneck, not identification of the physical cause.

| Geometric threshold | Seed 20 potential round-trip quorums | Seed 21 potential round-trip quorums |
|---:|---:|---:|
|30 m|15|0|
|40 m|219|8|
|50 m|236|197|

At 30 m, 55 actual seed-20 quorums lack a modeled geometric quorum; at 40 m, 160 seed-20 and 8 seed-21 geometric quorums lack actual quorum; at 50 m these counts are 177 and 197. Geometric threshold is not radio range; no threshold selected on evaluation outcomes. One hop per full sampled slot, unlimited parallel transfers, no losses or contention, retrospective positions. Not a strict bound or forecast. Next evaluate an explicit conditional network service model using independently measured exchange duration/reliability and known mobility traces; distinguish scenario-conditioned prediction from prospective forecasting. Use seeds 20/21 for development now; fresh evaluation seed needed. Avoid further routing-specific modeling. Unit-test execution and evaluation validity report remain unconfirmed.

## Integrated stochastic network service: development results

User-reported network_model_results.json: calibration attempts SHA256 023371f077e8c5d39b81da5920bc4e9c7761b4af64523394478b601887cf7a4e; 10 trials, deadline 60 s, assumed idle gap 2 s, certificate gap 0.001261549 s. Seed 20 predicted 218.2 confirmations vs 59 observed; TPS 1.212219 vs 0.327777; conditional latency 29.785538 vs 19.018202 s. Seed 21 predicted 22.4 vs zero confirmations, TPS 0.124444 vs zero, predicted conditional latency 47.426664 s (observed undefined). CDF errors in percentage points at 1,2,5,10,20,30,60 s: seed20 0,0,-1.25,-6.25,-1.333333,30.333333,66.333333; seed21 0,0,0,0,0,0.208333,9.333333. Model distinguishes scenarios qualitatively but fails quantitative calibration; no independent validation. Unlimited parallel capacity, unlimited replication, exchange success as proxy for message delivery, and assumed pair-attempt rate are unvalidated hypotheses. Next measure actual concurrent admitted exchange occupancy and novel bundle transfer service from retained traces before adding capacity constraints. Do not tune a scalar solely to match confirmation counts. No routing-specific equations needed, but generic forwarding service assumptions must be explicit. Seeds 20 and 21 are development datasets; use a separate seed for subsequent validation.

## Network capacity diagnostics

User-reported network_capacity results, seed20/21, 24 nodes, observation approximately 180 s each. Manifest limits outbound 4, inbound 8. Outbound admitted 5926/8512, completed 5878/8463, successful 3407/6834, refused 1329/1256, open at end 48/49. Outbound slot seconds 10385.131573/9189.140091, utilization 0.600989935/0.531777763, saturated node-time fraction 0.376612780/0.339169353. Inbound slot seconds 11852.096608/12677.759533, utilization 0.342941768/0.366832507, saturated node-time fraction 0.013541722/0.018895907, admitted 1520/1073, refused 11/9, open at end 57/54. Peak 4 outbound and 8 inbound in both runs, zero above-limit node-seconds. Distinct nonlocal receiver/bundle admissions 46802/31523, destination admissions 2522/1721, offered bundle events 149521/174486; nonlocal admissions per second 260.010473/175.127390, destination admissions per second 14.011077/9.561090, distinct nonlocal payload bytes per second 205790.533527/86366.592062. No duplicate nonlocal received events in supplied summaries. More successful exchanges in seed21 coexist with less useful forwarding; successful exchanges must not be interpreted as unlimited message service. Lower outbound saturation in seed21 does not support a simple claim that greater slot saturation causes its lower throughput. These are achieved workload-dependent rates, not independently measured maximum capacity. Next introduce explicit finite endpoint concurrency and per-exchange bundle budgets with documented generic scheduling assumptions; calibrate using trace service measurements rather than confirmation counts. The configured 32-bundle and 262144-byte batch caps are upper limits, not mean novel admissions per exchange. Keep seed20/21 development only; no independent validation yet. Unit-test execution remains unconfirmed.

## Finite-capacity service model development results

User-reported capacity_model_results.json: same calibration SHA256 as unlimited model, 10 trials, deadline 60 s, wait 2 s, batch 32 per direction, certificate gap 0.001261549 s. Seed20/21 predicted confirmations 87.5/0 vs observed 59/0; predicted deadline TPS 0.486109917/0 vs observed 0.327776973/0. Seed20 deadline error +11.875 pp vs prior +66.333333 pp (82.1% reduction at 60 s only); maximum sampled CDF error now 16.291667 pp at 30 s. Seed20 conditional mean latency 41.717873 vs 19.018202 s (+119.4%); seed21 both undefined. Predicted replicas/s 408.971218/233.055595 vs observed 260.010473/175.127390; not identical traffic populations (model omits certificate/background bundles). Mean predicted offered attempts 8691.9/7424.7, admitted 6549.1/6062.5, refused 2142.8/1362.2, completed 6490.0/6010.9, successful 2661.1/2578.5, replicas 73615.0/41950.1. Actual completed 5878/8463, successful 3407/6834. Seed20 CDF errors at 1,2,5,10,20,30,60 s: 0,0,-1.25,-6.25,-15.75,-16.291667,11.875 pp; seed21 all zero. Improved deadline endpoint, but early latency remains inaccurate and service opportunity process differs substantially from actual. Do not tune batch cap merely to match confirmations. Next consider measuring actual per-direction service opportunity intensity and novel admission batch distribution from calibration traces, with explicit ambiguity accounting; distinguish exchange success from useful bundle transfer and retain both development seeds. A routing-agnostic analytical quorum composition with empirically parameterized network service is defensible, whereas universal routing-independent numerical latency prediction is not established. Independent validation remains pending. Unit-test execution not confirmed.

## Empirical attempt intensity development results

User-reported service calibration: distance bins [0,10),[10,20),[20,30),[30,40),[40,50),[50,60) m; directed pair seconds 1186.304031,3704.109953,5520.066454,5685.986786,6595.946994,7736.401230. Reported offered and admitted counts identical: 320,1240,1409,1556,1394,7 (sum 5926); novel admissions 2743,8735,12008,13200,10116,0 (sum 46802). No unmatched reported. Earlier capacity analyzer observed 1329 exchange_deferred events; discrepancy requires audit of event reason and semantics before treating these as offered demand. Do not double-thin measured admitted intensity by capacity rejection without justification.

Empirical model calibration SHA256 0c376a088582958e426ae2cbbb2a7eaa96e43aa1f64aac74b0ac526f0b5b46ef, same duration samples as prior, 10 trials, batch 32, D=60 s. Seed20/21 predicted confirmations 85.9/0 vs 59/0 observed; predicted TPS 0.477221050/0 vs 0.327776973/0; predicted conditional mean latency 41.491567/undefined vs 19.018202/undefined. Seed20 deadline error +11.208333 pp, maximum sampled CDF error 16.583333 pp at 30 s. Predicted replicas/s 406.280113/228.420050 vs observed 260.010473/175.127390; traffic populations differ. Predicted offered 6113.7/5450.7, admitted 4872.7/4462.4, completed 4829.7/4424.3, successful 2811.5/2592.4, refused 1241/988.3. Empirical intensity provides only marginal deadline improvement, no meaningful latency improvement. Next audit refusal accounting and explicitly separate offered vs admitted intensity. Avoid indefinite model refinement: retain conditional weighted-quorum analytical composition, report network-service prediction limitations, and freeze a model before fresh-seed evaluation. No universal cross-routing or independent predictive validation established.

## Scope decision: simplified analytical framework

Retain the weighted quorum composition as the principal analytical contribution. Network input is the joint authority response-time distribution, conditional on workload, topology and forwarding service. For payment i submitted at t_i, expected confirmations by T equal sum_i F_i(T-t_i), where F_i is its certificate completion CDF; expected throughput divides this sum by observation duration. Quorum completion approximates certificate creation when the measured processing gap is negligible. Conditional latency must distinguish confirmed-only observations and censoring. No independence assumption among authority responses is required for these identities. The numerical network predictor is exploratory and has not passed independent validation. Freeze the current empirical capacity variant as a development baseline; do not introduce new queueing, routing, or topology parameters. Audit refusal accounting once (admitted versus offered semantics), preserve negative results, and if performing a fresh-seed check report accuracy without retuning. Final figures should distinguish same-run reconstruction from scenario-conditioned prediction and explicitly report failures. No claim of a universal numerical predictor or derivation of application throughput from PHY airtime alone.

## Final fixed evaluation campaign (prepared, not executed)

Source inspection identified two explicit exchange_deferred reasons: max_parallel_exchanges_reached (outbound semaphore) and max_scheduled_workers_reached (worker scheduling semaphore). The initial calibration filtered out the latter. service_calibration now counts both and reports all reasons separately; the offered count is still a demand proxy, not a fully observed arrival process. Recompute from the original seed20 trace; script checks expected admitted and deferral totals, records calibration hashes and source revision, then evaluates the corrected model on development seeds20/21 and runs new instrumented seed22/23/24 cases at 2 TPS. These seeds appeared in Phase0 but were not fitted in the integrated model. Fixed deadline 60 s, 10 simulation trials, batch count 32, certificate gap .001261549 s; no further model adjustments based on the results. Run from repository root with sudo systemd-inhibit --what=sleep:idle --mode=block env WMEDIUMD_DIR=/absolute/path/to/wmediumd bash scripts/run_final_performance.sh CALIBRATION_RUN DEVELOPMENT_RUN NEW_OUTPUT_ROOT. The output root must not exist and checkout must be clean. The script retains raw data and requires baseline-comparable phase1 reports before scoring. It writes final_comparison.csv and five PDF/PNG figure pairs (MAC timing, distance, quorum scatter, CDF, TPS). The scatter is trace reconstruction and not an independent forecast. The final prediction remains scenario-conditioned and workload/policy-dependent. No new emulator results yet; execution on the configured Mininet-WiFi host and unit-test confirmation required. Presentation PR HuyPHD2024-2027/Presentations#1 updated with preliminary data only.

## Final fixed evaluation: user-reported comparison

All five runs generated 240 tasks each. Seeds 20/21 development; 22/23/24 evaluation (previous Phase0 mobility seeds, not used to fit integrated model). Full-window confirmations and reconstructed quorums both [81,12,79,3,61], total 236/1200; no confirmed-without-quorum, quorum-without-confirmation or negative certificate gaps. Mean certificate gaps in ms [1.261549,3.222704,1.304756,0.887632,1.313163]. Full-window observed TPS [.449999,.066667,.438887,.016667,.338888]. Fixed 60 s predicted counts [104.3,0,99.9,.9,20], observed [59,0,66,0,56]. Predicted deadline TPS [.579443,0,.554998,.005,.111111], observed [.327777,0,.366665,0,.311110]. Predicted conditional latency seconds [40.154694,null,40.475466,58.745282,42.672287], observed [19.018202,null,26.595491,null,16.609710]. Max sampled CDF absolute errors pp [18.875,0,14.125,.375,19.833333]. Evaluation aggregate predicted 120.8 vs observed 122 (relative -0.98%), but per-seed signed count errors +33.9,+.9,-36 cancel; mean absolute deadline endpoint error 9.8333 pp, maximum sampled CDF error 19.8333 pp. Conditional latency overestimated on seeds with nonzero observed timely completions. No additional tuning: numerical predictor not consistently accurate; analytical quorum composition reconstructs observed traces exactly, not a forecast. These are supplied final_comparison.csv values; raw validity reports, frozen hashes, refusal audit, and generated figures not independently inspected. No Q-Prior implementation or evaluation exists.

## Simplified three-model framework (routing unchanged)

Recomputed from retained phase4_review.tar.gz airtime_analysis/attempts.csv, selecting unique HE rows at 5180 MHz. Fixed average backoff 7.5 slots (67.5 us), successful service S(L)=201.5+13.6 ceil((22+8L)/1170) us. Low load 2981 successful attempts: formula 261.210433 vs observed 262.715465 us (-0.572875%); concurrent 2320: 263.198276 vs 265.126293 us (-0.727207%); pooled 5301: 262.080419 vs 263.770572 us (-0.640766%). All 5307 attempts including 6 failures, using fixed additional 27 us response timeout: formula 262.088581 vs observed 263.798869 us (-0.648330%). Prior recorded-CW result -0.617473% is separate. This uses actual observed PSDU and outcome; not independent hardware or TCP prediction.

New offline module meshpay.analysis.simple_performance fits T_comm(B)=T0+B/R_eff via nonnegative affine least squares on seed20 first completed outbound exchange rounds (both directions' protocol wire bytes, duration plus connection setup), scores other runs; this is a successful-exchange proxy, not isolated single-bundle service. If slope zero, report unidentified rate as null. Separately fit F(t)=1-exp(-lambda[max(t-c,0)]) to forward delivery at fixed 60 s follow-up, initial shift c=0 because no independently identified delay floor exists. Rate MLE delivered count / total observed-or-censored exposure. No independent authority assumption. Observed joint quorum CDF and certificate CDF are compared; empirical certificate forecast transfers seed20 distribution and is not derived from fitted marginal forward CDF. Previous five-seed complex predictor is preserved as an exploratory comparison. Run: python3 -m meshpay.analysis.simple_performance FINAL CALIBRATION_RUN DEVELOPMENT_RUN --output FINAL/simple_performance.json. No new emulation initially. Model fit/tests not yet executed on raw user-host campaign. No new routing work.
