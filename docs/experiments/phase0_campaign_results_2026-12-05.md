# Phase 0 campaign results (2026-12-05)

## Artifacts and validity

The completed campaign is in `results/phase0_full/`. Its root-owned raw run directories contain the immutable manifests and source traces. Regenerated reports and figures are in `results/phase0_full_analysis/`; use that report rather than the original `results/phase0_full/phase0_report.json`, whose authority-delivery check was incompatible with the baseline event schema. The reporting correction changes no emulator, routing, radio or payment behavior.

All 50 planned cells returned `COMPLETED` with exit code zero, required artifacts and matching baseline configuration. Of these, 49 satisfy the measured workload and latency-accounting checks. The excluded `mobile_rate0p5_seed20` cell reports an actual generation duration of **1202.252 s** against 120 s configured and created **56** payments against 60 expected. It remains visible in `phase0_runs.csv` and `phase0_report.json`, but contributes to no group rate or figure. Its delay needs separate investigation and a fresh-root rerun before a balanced five-seed comparison at mobile 0.5 TPS.

Across the 49 eligible cells, 9,060 payments were created, 4,824 confirmed and 4,236 right-censored at the finite run horizons. All 49 have zero failed submissions and zero skipped payments. Forty-eight eligible cells meet the report's positive-transport criterion (at least one transfer delivered to an authority and one confirmation). The remaining cell, `mobile_rate0p1_seed23`, created 12 payments and confirmed none; 11 distinct transfer orders were delivered to authorities. Its zero confirmation therefore cannot be attributed to an absence of authority delivery alone. The available event schema does not establish how many distinct authority votes reached each payer.

## Confirmation rates

Each value is the unweighted mean of eligible per-run confirmation rates; the range is the observed minimum and maximum across seeds. Unconfirmed payments stay in each run's denominator.

| Offered TPS | Static mean (range), n=5 | Mobile mean (range) |
|---:|---:|---:|
| 0.1 | 100.00% (100.00–100.00%) | 61.67% (0.00–100.00%), n=5 |
| 0.5 | 100.00% (100.00–100.00%) | 42.50% (1.67–81.67%), n=4 |
| 1 | 100.00% (100.00–100.00%) | 34.00% (2.50–63.33%), n=5 |
| 2 | 91.75% (89.58–93.75%) | 20.08% (1.25–34.58%), n=5 |
| 4 | 79.79% (77.50–81.67%) | 11.00% (1.04–18.12%), n=5 |

The same-rate seed-20, 2 TPS pair illustrates the cross-layer gap: static confirmed 218/240 payments and mobile confirmed 81/240. Distinct transfer orders delivered to at least one authority were 240 and 235, respectively. Their fresh `connect()` wall-time p95 values were 248.7 and 458.8 ms. These measurements do not separate ARP, TCP retransmission, radio loss, scheduler delay or application admission, and authority delivery alone does not establish weighted quorum.

## Provenance and figures

Every cell records Git source revision `936c221eea596a003ffa35a7ae8ec803d5a24128`, installed radio binary SHA-256 `cdad37a686fdfc81f2f7f3823dcfafe8a0a9839ed21fc467cf91e81eb41ad472` and native radio source fingerprint `194d57fe67f3160235182a35980860d405f8374cf04c61d9cb6c5b857b289f3d`. Effective MCS 7, bandwidth 20 MHz, resolved TCP settings, routing configuration and environment variables are recorded per run in `manifest.json`, `requested_config.json`, `benchmark_config.json`, and `radio_provenance.json`. The weighted quorum epoch is zero throughout.

`results/phase0_full_analysis/phase0_runs.csv` gives each cell's outcome and validity flags; `phase0_groups.csv` gives eligible seed counts and rate summaries; `phase0_report.json` preserves per-run payment funnels, transport events, radio counters and Kaplan–Meier curves. `phase0_confirmation_rate.pdf` plots cross-seed rate means and ranges; `phase0_seed20_quorum_cdf.pdf` plots finite-horizon confirmation distributions with censor counts. PNG versions accompany both PDFs. Mean latency columns describe confirmed payments only; the Kaplan–Meier curves retain unconfirmed payments as right-censored observations.

## Next investigation

The valid 49-cell baseline supports Phase 1 diagnosis of contact, discovery, TCP and DTN exchanges. It does not identify a transport root cause by itself. Investigate the 1202 s generation anomaly, the zero-confirmation mobile seed, connect-time tails and the point where authority-delivered transfers stop progressing toward distinct votes and confirmation. A full five-seed mobile 0.5 TPS estimate requires a clean rerun of its excluded cell, with provenance checked against this baseline before pooling. The reference does not export per-socket `TCP_INFO` histories, ARP timing, synchronized geometric contacts, effective per-station TX power, or packet captures joined to exchanges; those measurements need Phase 1 instrumentation.
