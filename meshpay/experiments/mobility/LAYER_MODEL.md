# MeshPay layer model

Run from the repository root with Python 3, NumPy, Matplotlib, GNU C++17 and TeX Live. The inputs are PR2 mobile2 and mobile2_seed21 through mobile2_seed24 in results/pr2_tcpcl_20261207_232100. The six radio means in radio_calibration.csv transcribe the archived PHY/MAC table. The other historical backup tables and illustrations come from the archived Beamer source.

## Reproduce the analysis

```bash
python3 -m meshpay.experiments.mobility.layer_data
python3 -m meshpay.experiments.mobility.predict
python3 -m meshpay.experiments.mobility.layer_report
python3 -m meshpay.experiments.mobility.layer_slides
latexmk -cd -pdf -halt-on-error ../Latex/Presentations/MeshPay_Performance_and_Routing/main.tex
```

The last Python command regenerates the working main.tex, preamble.tex and sections from archive_42. Save any subsequent manual edits separately before regenerating. The deck's findings refer to the five named runs. Review numerical prose before changing inputs.

The pipeline writes results/layer_model. The extraction stage reads each seed as training material for other folds. The fit for a given test seed excludes its entire training file. Only its first six position samples supply motion. The scoring stage reads the observed outcomes after the frozen arrays are written. This is retrospective cross-validation. The original study outcomes were known before implementation.

Each frozen file contains latency indexed by seed, repetition and payment. Minus one means no completion by the horizon. The history array records repetitions per fold and pooled TPS. Targets use zero-based client indices. The simulation seeds are 10000 times the mobility seed plus the repetition index. The model samples senders uniformly and approximates two arrivals per second in one slot. It adds a sampled velocity residual once per node and reflects trajectories at both boundaries. Discovery uses either-direction beacons per pair-second by five-metre band. Successful and failed connection attempts and setup delays are sampled together. Completed outgoing exchanges supply an affine wire-byte regression with empirical residuals. Service shares a node's second among its active peers. Missing bundles are ordered by payment index, with a 64-bundle cap per direction. Authorities schedule individual responses with processing rounded up to slots. Only original client traffic may leave a refusing client. Returned votes count once. The eight weights are equal in these runs.

This approximation does not reproduce TCP session reuse, all inventory overhead, actual router scheduling, subsecond forwarding or links beyond 30 m. It approximates wire demand with median payload sizes. The alarmingly low honest forecast makes live extrapolation unreliable. The 95% bands describe repetition variability under the fitted model only. The rolling encounter forecast refreshes every 30 seconds. The first-meeting comparison uses the unrounded pooled rolling rate and the same 180-second interval per seed. The constant-hazard comparison is descriptive.

## Staged emulation

```bash
python3 -m meshpay.experiments.mobility.relay_campaign --root results/layer_model/campaign --dry-run --resume
sudo python3 -m meshpay.experiments.mobility.relay_campaign --root results/layer_model/campaign --resume
```

Use a dedicated Mininet host with the PR2 radio implementation. The dry run writes matrix.json. Each run has an independent directory, launcher log and configuration. Completed runs are validated again on resume. An incomplete directory stops execution to preserve evidence. Retain the old directory under a separate name before retrying that run. A per-run free-space check also permits a staged stop. Controls precede the first single-refusal validation. A valid zero-confirmation attack remains in live.json. A zero-confirmation control is recorded and stops escalation. A missing acknowledgement, absent suppression evidence, truncated horizon or missing target submissions invalidates the run. The controller waits for policy acknowledgements before starting traffic and removes the policy after observation. Without the new flag the existing timer controls activation.

The first pooled count below 90% on either metric triggers intermediate counts and two additional placements at the boundary. Inspect boundary.json for placement disagreement. No failure through eight gives only a bound on tested counts. After completion rerun the report, slides and LaTeX commands to include the live series. Never substitute fixed-path or simulated curves for measurements.

## Equation provenance

- R1 supplies HE timing context. The 201.5 microsecond fixed budget, symbol count and retry cost are local ax5 approximations. R2 equation 9 gives the conditional collision probability.
- R3 motivates startup plus serialization. The fitted coefficients, contact residual and minimum duration are local. R13 and RFC 4838 supply contact-duration and volume context.
- R4 section III and R12 model exponential meetings. The reflected forecast, crossing estimator and substitution of a crossing intensity for a first-event hazard are local modeling choices.
- R5 sections 3.1 and 3.3 describe equal-trust quorums and certificates. MeshPay uses its own strict weighted test. The payment latency, finite-window throughput, retention and pivotal utility equations are study derivations. R11 motivates marginal utility per resource.
- The archived discrete-time backup uses R17 and R18. Full text and precise equation locators were not verified for every background reference.
