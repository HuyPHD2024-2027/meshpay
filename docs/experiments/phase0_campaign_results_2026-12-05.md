# Phase 0 campaign results (2026-12-05)

## Artifacts and validity

The original campaign is in `results/phase0_full/`; its root-owned run directories contain immutable manifests and source traces. The same-revision rerun is in `results/phase0_mobile05_rerun/`. Final consolidated reports and figures are in `results/phase0_full_analysis_verified/`; use those rather than the original `results/phase0_full/phase0_report.json`, whose authority-delivery check was incompatible with the baseline event schema. The final report selects the clean rerun and retains the suspended original in `excluded_original_runs` and `phase0_excluded_originals.csv`. Reporting corrections change no emulator, routing, radio or payment behavior.

All 50 original cells returned `COMPLETED` with exit code zero, required artifacts and matching baseline configuration. Of these, 49 satisfy the measured workload and latency-accounting checks. The original `mobile_rate0p5_seed20` reports an actual generation duration of **1202.252 s** against 120 s configured and created **56** payments against 60 expected. The replacement cell has matching Git revision `936c221e`, source fingerprint, native radio source fingerprint, installed binary SHA-256 and effective radio configuration. It completed 120.001 s of generation, created 60/60 payments, confirmed 55 and passed the artifact, workload and latency-accounting checks. Thus the selected 50-condition analysis has **50 completed and 50 scientifically eligible** cells; the interrupted original remains explicitly excluded.

The anomaly was host suspension. The final `payment_created` event occurred 110.000 s after traffic start, and the next payment event followed a 1091.024 s gap. The independently sampled `network_raw.jsonl` has a 1091.061 s gap at the same point. The host journal records `PM: suspend entry (s2idle)` at **2026-12-05 16:00:57 CET** and `PM: suspend exit` at **16:19:08 CET**. The benchmark scheduler uses wall-clock deadlines, so the 120 s deadline passed while the host slept, leaving four scheduled payments unissued. `payment_submission_finished` was recorded on resume. This is a run interruption, not evidence that four payment submissions blocked in TCP. Preserve this run as excluded evidence; repeat it from source revision `936c221e` in a fresh directory while the host stays awake.

The exact rerun command was:

```bash
git worktree add --detach /tmp/meshpay-phase0-936c 936c221eea596a003ffa35a7ae8ec803d5a24128
cd /tmp/meshpay-phase0-936c
sudo env WMEDIUMD_DIR=/home/huydq/PHD2024-2027/wmediumd python3 -m meshpay.experiments.benchmark.phase0 run --topologies mobile --rates 0.5 --seeds 20 --output-root /home/huydq/PHD2024-2027/meshpay/results/phase0_mobile05_rerun
```

To regenerate the selected analysis from the preserved originals and rerun:

```bash
cd /home/huydq/PHD2024-2027/meshpay
python3 -m meshpay.experiments.benchmark.phase0 report --output-root results/phase0_full --replacement-root results/phase0_mobile05_rerun --report-dir results/phase0_full_analysis_verified
```

One original static 0.5 TPS cell has a zero-byte TCP sidecar created 0.527 seconds **after** its recorded observation end, during teardown. The sidecar writer buffers a `session_open` record until flush or close. The validator reports this as `empty_post_observation` in `trace_warnings`; it is outside the measured horizon and does not alter in-horizon TCP denominators. An empty or damaged sidecar created within the horizon remains a trace-integrity error and excludes the cell. The static cell retains five eligible seeds without changing raw data.

Across the 50 selected cells, 9,120 payments were created, 4,879 confirmed and 4,241 right-censored at the finite run horizons. All selected cells have zero failed submissions and zero skipped payments. Forty-nine meet the report's positive-transport criterion (at least one transfer delivered to an authority and one confirmation). The remaining cell, `mobile_rate0p1_seed23`, created 12 payments and confirmed none; 11 distinct transfer orders were delivered to authorities. Its zero confirmation therefore cannot be attributed to an absence of authority delivery alone. The available event schema does not establish how many distinct authority votes reached each payer.

## Confirmation rates

Each value is the unweighted mean of eligible per-run confirmation rates, with the observed seed range, sample standard deviation (SD) and two-sided 95% Student-t interval for the seed-level mean. Every condition has **five eligible seeds**. Unconfirmed payments stay in each run's denominator. The unbounded t interval can extend past 100%; it describes uncertainty in a seed-level mean, not a valid probability value.

| Offered TPS | Static mean (range); SD; 95% CI | Mobile mean (range); SD; 95% CI |
|---:|---:|---:|
| 0.1 | 100.00% (100.00–100.00); SD 0.00; [100.00, 100.00]% | 61.67% (0.00–100.00); SD 38.91; [13.36, 109.97]% |
| 0.5 | 100.00% (100.00–100.00); SD 0.00; [100.00, 100.00]% | 52.33% (1.67–91.67); SD 36.14; [7.46, 97.20]% |
| 1 | 100.00% (100.00–100.00); SD 0.00; [100.00, 100.00]% | 34.00% (2.50–63.33); SD 24.12; [4.06, 63.94]% |
| 2 | 91.75% (89.58–93.75); SD 1.65; [89.70, 93.80]% | 20.08% (1.25–34.58); SD 16.05; [0.16, 40.00]% |
| 4 | 79.79% (77.50–81.67); SD 1.79; [77.57, 82.02]% | 11.00% (1.04–18.12); SD 8.04; [1.02, 20.98]% |

The same-rate seed-20, 2 TPS pair illustrates the cross-layer gap: static confirmed 218/240 payments and mobile confirmed 81/240. Distinct transfer orders delivered to at least one authority were 240 and 235, respectively. Their fresh `connect()` wall-time p95 values were 248.7 and 458.8 ms. These measurements do not separate ARP, TCP retransmission, radio loss, scheduler delay or application admission, and authority delivery alone does not establish weighted quorum.

## Provenance and figures

Every cell records Git source revision `936c221eea596a003ffa35a7ae8ec803d5a24128`, installed radio binary SHA-256 `cdad37a686fdfc81f2f7f3823dcfafe8a0a9839ed21fc467cf91e81eb41ad472` and native radio source fingerprint `194d57fe67f3160235182a35980860d405f8374cf04c61d9cb6c5b857b289f3d`. Effective MCS 7, bandwidth 20 MHz, resolved TCP settings, routing configuration and environment variables are recorded per run in `manifest.json`, `requested_config.json`, `benchmark_config.json`, and `radio_provenance.json`. The weighted quorum epoch is zero throughout.
All 50 original manifests have the same resolved transport and kernel TCP settings. The clean mobile rerun matches its original cell on those settings and on the recorded effective relevant environment. The reporter verifies each manifest command against requested/effective configuration and cross-checks its source hash map against the pinned fingerprint; radio source maps, runtime source hashes, effective radio environment and binary fingerprint are checked separately.

`results/phase0_full_analysis_verified/phase0_runs.csv` gives each cell's outcome, validity flags and trace warnings; `phase0_groups.csv` gives eligible sample sizes, per-seed ranges, sample standard deviations and two-sided 95% Student-t intervals for seed-level means; `phase0_report.json` preserves payment funnels, transport events, radio counters and Kaplan–Meier curves. PDF/PNG figures cover confirmation rate, confirmed TPS per observation second, confirmed-only latency, fresh TCP connect median/P95, outbound exchange abort fraction, seed-20 Kaplan–Meier and pooled eligible-seed Kaplan–Meier confirmation probability. The plotted error bars are observed seed ranges; individual seed points remain visible. Confirmed TPS uses the actual traffic-plus-settlement observation duration, while offered TPS describes generation. Mean latency columns describe confirmed payments only; the Kaplan–Meier curves retain unconfirmed payments as right-censored observations. The reference cannot compute successful bundle delivery divided by forwarding attempts because its traces do not join the two at bundle granularity.

The PR includes the measured [consolidated JSON](phase0_artifacts/phase0_report.json), [provenance index](phase0_artifacts/phase0_provenance.json), [per-run CSV](phase0_artifacts/phase0_runs.csv), [group CSV](phase0_artifacts/phase0_groups.csv), [excluded-original CSV](phase0_artifacts/phase0_excluded_originals.csv) and [artifact checksums](phase0_artifacts/SHA256SUMS), plus these PDF figures (PNG versions have the same basenames):

| Figure | Measurement |
|---|---|
| [Confirmation rate](phase0_artifacts/phase0_confirmation_rate.pdf) | Confirmed / created in each eligible seed. |
| [Confirmed TPS](phase0_artifacts/phase0_confirmed_tps.pdf) | Confirmed payments / traffic-plus-settlement observation seconds. |
| [Confirmed-only latency](phase0_artifacts/phase0_confirmed_only_latency.pdf) | Mean quorum latency among confirmed payments in each seed. |
| [TCP connect median](phase0_artifacts/phase0_tcp_connect_median.pdf) | Median fresh `connect()` wall time per seed. |
| [TCP connect P95](phase0_artifacts/phase0_tcp_connect_p95.pdf) | P95 fresh `connect()` wall time per seed. |
| [Outbound exchange aborts](phase0_artifacts/phase0_exchange_abort_rate.pdf) | Unsuccessful / all finished outbound exchange attempts. |
| [Seed-20 confirmation distribution](phase0_artifacts/phase0_seed20_quorum_cdf.pdf) | Kaplan–Meier cumulative confirmation probability with censoring. |
| [Pooled confirmation distribution](phase0_artifacts/phase0_quorum_cdf.pdf) | Descriptive pooled Kaplan–Meier probability across eligible seeds. |

## Next investigation

The 50-cell selected baseline supports Phase 1 diagnosis of contact, discovery, TCP and DTN exchanges. It does not identify a transport root cause by itself. Investigate the zero-confirmation mobile seed, connect-time tails and the point where authority-delivered transfers stop progressing toward distinct votes and confirmation. The reference does not export per-socket `TCP_INFO` histories, ARP timing, synchronized geometric contacts, effective per-station TX power, packet captures joined to exchanges; those measurements need Phase 1 instrumentation.

## Regression test audit

The exact command `PYTHONPATH=$PWD python3 -m pytest -q tests/unit/benchmark tests/unit/dtn tests/unit/radio -p no:warnings --tb=short` reports **117 passed, 4 failed**. Separately, benchmark is **47 passed, 1 failed**, DTN is **41 passed, 3 failed**, and radio is **29 passed**. The four failures reproduce in the clean checkout at source revision `936c221e`, before the reporting changes in this PR:

| Existing test | Observed failure | Scope |
|---|---|---|
| `test_attack_disables_unverified_pruning_by_default` | Its default attack duration violates the current requirement that total duration cover pre-attack, attack and post-attack windows. | Test fixture/configuration debt; unrelated to the no-attack baseline. |
| `test_payment_transport_defaults_are_explicit_not_standalone_ttl` | Expects standalone `DEFAULT_BUNDLE_TTL=120`, while the existing value is 300 s. | Stale standalone-default expectation; payment TTL remains separately resolved to 900 s. |
| `test_loopback_spray_and_wait_exchange_converges_sync_digest` | Second loopback exchange does not mark the peer synchronized. | Existing Spray-and-Wait behavior, outside classical Epidemic Phase 0. |
| `test_continuous_contact_drains_more_than_one_batch` | Optional continuous contact fails to deliver all test bundles. | Existing optional mode, disabled in this reference configuration. |

A run without `PYTHONPATH=$PWD` adds a fifth failure because the radio dry-run subprocess imports the installed MeshPay package and looks for fixtures in `/usr/local/lib/python3.12/dist-packages/`. With the repository import path, the radio test passes. The focused Phase 0 suite reports **4 passed**. None of the four existing assertions was relaxed or altered to make this PR pass; the remaining failures require a separate scoped fix before a green repository-wide gate can be claimed.
