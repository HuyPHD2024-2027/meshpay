# Phase 0: reproducible Epidemic baseline

## Infrastructure audit and selected revision

This campaign reuses `examples/meshpay_benchmark.py` and `meshpay/experiments/benchmark/runner.py` for traffic generation, settlement, payment and interface metrics; `scenarios.py` for stations and Mininet-WiFi Random Direction; `payment_metrics.py` for per-payment Kaplan–Meier right censoring; `run_artifacts.py` for immutable run reservation and source hashes; and `experiments/common/provenance.py` for the native radio executable and source fingerprint. `phase0.py` only coordinates these components and consolidates their artifacts.

PR [#18](https://github.com/HuyPHD2024-2027/meshpay/pull/18) is closed and unmerged. It contains exploratory transport, inventory, topology and diagnostics changes. The new PR branches from `629e2809` on `feat/byzantine-nodes` (descendant of merged PR #17 at `736efde3`) and does not import PR #18 commits. This fixes the implementation revision for the campaign. The reference explicitly disables PR #17's optional continuous contacts and trusted vaccine pruning; incremental inventory and fair sweep are absent from this selected implementation, and their environment variables are set to zero as a guard. A later model must cite this revision and its run manifests, not assume a result from PR #18 applies to this baseline.

No `AGENTS.md` exists in this checkout or its parent directories. The existing benchmark, radio, transport and configuration tests were inspected before implementation.

## Reference experiment

The immutable specification is [`configs/experiments/phase0_epidemic.json`](../../configs/experiments/phase0_epidemic.json). It fixes honest classical Epidemic DTN, ad-hoc links, 16 clients, eight equal-stake authorities, 20 MHz 802.11ax on channel 36, fixed MCS 7, radio model v2, nominal 30 m range, 120 s of open-loop payment generation, and 60 s of post-generation settlement. A large 10,000-finalization epoch prevents voting-weight rollover in this small campaign; the actual authority weights and epoch are recorded in each `benchmark.json`. Runs use 5 s warmup, current DTN exchange defaults (32 bundles and 256 KiB per direction), unbounded store, and all optional forwarding/transport modes off. These values are frozen for characterization, not tuned to meet a confirmation target.

Static uses the new 6 × 4 `compact_grid_24` at 5 m spacing, geometric diameter 29.15 m. Mobile uses the existing seeded Random Direction implementation in a 200 × 160 m area with node speeds 0.5–2 m/s. Nominal range and geometry do not prove successful unicast or TCP contact. The two initial layouts differ, and that distinction is recorded in every run.

The complete matrix is 2 topologies × 5 offered rates (0.1, 0.5, 1, 2, 4 TPS) × 5 seeds (20–24), or 50 runs. Runs are sequential so separate Mininet emulations do not compete. Each run has its own output directory and refuses overwrite. `--resume` retains prior run directories and statuses; a failed run remains visible and the launcher stops before issuing further runs. Use a new output root for any rerun of a failed cell.

## Commands

Use a clean checkout of the measured source revision for every **new run**. Reporting can use this PR branch, but its newer reporting-only commit is intentionally not an execution revision:

```bash
cd /home/huydq/PHD2024-2027/meshpay
git worktree add --detach /tmp/meshpay-phase0-936c 936c221eea596a003ffa35a7ae8ec803d5a24128
cd /tmp/meshpay-phase0-936c
```

From that checkout, inspect the exact command without root:

```bash
python3 -m meshpay.experiments.benchmark.phase0 plan --topologies static --rates 0.1 --seeds 20
```

Run one smoke cell (the full reference duration and settings):

```bash
sudo env WMEDIUMD_DIR=/home/huydq/PHD2024-2027/wmediumd python3 -m meshpay.experiments.benchmark.phase0 run --topologies static --rates 0.1 --seeds 20
```

Run both topologies and all rates for seed 20 in a fresh root (replace the output path if it already exists):

```bash
sudo env WMEDIUMD_DIR=/home/huydq/PHD2024-2027/wmediumd python3 -m meshpay.experiments.benchmark.phase0 run --seeds 20 --output-root /home/huydq/PHD2024-2027/meshpay/results/phase0_seed20
```

Run the complete matrix in another fresh root:

```bash
sudo env WMEDIUMD_DIR=/home/huydq/PHD2024-2027/wmediumd python3 -m meshpay.experiments.benchmark.phase0 run --output-root /home/huydq/PHD2024-2027/meshpay/results/phase0_full
```

Return to the PR checkout to regenerate consolidated reports from existing artifacts without starting Mininet:

```bash
cd /home/huydq/PHD2024-2027/meshpay
python3 -m meshpay.experiments.benchmark.phase0 report --output-root results/phase0_full
```

If the run directory is owned by root, write regenerated reports into a separate user-owned directory:

```bash
python3 -m meshpay.experiments.benchmark.phase0 report --output-root results/phase0_full --report-dir results/phase0_full_analysis
```

After a same-revision rerun of an invalid cell, retain the original in the report and select only a provenance-valid, analysis-eligible replacement:

```bash
python3 -m meshpay.experiments.benchmark.phase0 report --output-root results/phase0_full --replacement-root results/phase0_mobile05_rerun --report-dir results/phase0_full_analysis_verified
```

The native radio source directory and installed `wmediumd` must pass the existing fingerprint check. A run that fails this check is marked `FAILED`; no substitution of a different radio model occurs. These commands require root because Mininet-WiFi creates network namespaces and interfaces.

## Artifacts and interpretation

Each run contains `manifest.json` (exact command, Git revision, source hashes, specification hash, relevant environment, resolved transport and kernel TCP sysctls), `requested_config.json`, `benchmark_config.json`, `radio_provenance.json` (binary SHA-256, native-source fingerprint, effective MCS/bandwidth environment), `wmediumd_stats.json`, `network_raw.jsonl`, `payment.log`, router/protocol/radio traces, `benchmark.json`, `benchmark.csv`, `console.log`, and `phase0_status.json` when launch returns. A missing file makes the run incomplete in the report.

The campaign report directory contains `phase0_report.json`, `phase0_provenance.json`, `phase0_runs.csv`, `phase0_groups.json`, and `phase0_groups.csv`. The report JSON preserves payment funnel counts, DTN/discovery event counts, failure phases, weighted quorum configuration and the full per-run Kaplan–Meier curve. The provenance index collects each selected and excluded original run's Git revision, source/radio fingerprints, command, effective environment, TCP settings and routing configuration without copying large traces. CSV columns give scalar run and topology/rate summaries. Each group reports its eligible seed count, observed range, sample standard deviation and two-sided 95% Student-t interval for the **seed-level mean**. The interval is undefined for one seed and may extend outside a physical probability bound; it is not a payment-level binomial interval.

PNG and PDF figures compare static and mobile networks: `phase0_confirmation_rate`, `phase0_confirmed_tps`, `phase0_confirmed_only_latency`, `phase0_tcp_connect_median`, `phase0_tcp_connect_p95`, `phase0_exchange_abort_rate`, `phase0_seed20_quorum_cdf` and `phase0_quorum_cdf`. The first six show per-seed observations and observed min/max ranges; `phase0_quorum_cdf` pools eligible payment observations within each topology/rate using Kaplan–Meier event and censor counts. The seed-20 curve includes the provenance-matched replacement for mobile 0.5 TPS when `--replacement-root` is supplied. Confirmed TPS divides all confirmations observed through settlement by the actual traffic-plus-settlement observation duration; its x-axis is the configured offered TPS during generation. Latency is the mean among confirmed payments only; unconfirmed payments are right-censored in the Kaplan–Meier figures, not assigned a fabricated latency. Fresh TCP connect statistics use only `connect_timing` observations: each per-run P95 is the sorted value at index `floor(0.95 × (n−1))`, and the group mean averages those per-run P95 values across seeds. The outbound exchange abort fraction uses `radio_exchange_finished` records with `success=false` over all finished outbound exchange attempts; deferred admissions are outside this denominator. It is an exchange-attempt measure, not a TCP session lifetime failure probability. Per-bundle successful delivery divided by forwarding attempts is unavailable because the reference trace does not join attempts and receiver acknowledgements at bundle granularity; no figure is produced for it.

`complete` means the process returned successfully, required files and readable traces exist, reference source/radio fingerprints and configuration copies agree, and key configuration fields match. The radio trace is checked for readable JSON header and full gzip checksum; payment, network, router and sidecar JSONL records are parsed. `workload_valid` checks the actual 120 s generation duration, expected payment count, scheduler completion time and submission failures. The scheduler completes when the last planned payment is issued, which can be up to one inter-payment interval before the 120 s deadline. `latency_accounting_valid` reconciles Kaplan–Meier observations, confirmations and right-censored payments. `analysis_eligible` requires all three checks; only these runs contribute to group rates and figures. A replacement must itself be eligible and may replace only an ineligible original; the original remains in `excluded_original_runs` and `phase0_excluded_originals.csv`. `transport_positive` requires at least one transfer delivered to an authority and at least one confirmation. A zero-confirmation run is still reported, but is not evidence that quorum weights are the bottleneck. Interface RX/TX rates, radio MAC retry counters and logical payment payload rates have separate fields and units.

## Current evidence and limitations

The smoke cell, seed-20 sweep and full 50-cell campaign have been executed. See [the measured campaign report](phase0_campaign_results_2026-12-05.md) for run validity, observed rates, provenance and figure locations. Older run directories are useful context but are not incorporated as Phase 0 measurements because their code and configuration differ.

The reference keeps the existing 32-bundle exchange cap, unbounded in-memory bundle store and five-second warmup. These and the revision before PR #18 freeze one interpretable implementation, not performance optimizations. Changing any of them requires a new campaign and distinct provenance. The selected revision provides radio MAC counters and raw frame traces, broadcast beacon events, unicast probe events, router exchange/failure traces, payment funnel events, interface counters and weighted-quorum snapshots. It does **not** export per-socket `TCP_INFO` RTT/cwnd/window history, ARP resolution timing, effective per-station TX power, a synchronized geometric contact trace, or an exact packet capture joined to a directed exchange. Those fields are explicitly unavailable in each consolidated row. The existing `connect_timing` radio sidecar measures fresh userspace `connect()` wall time; it does not by itself separate ARP, SYN retransmission and scheduler delay. An idle persistent inbound session may occupy a slot in this revision; this campaign characterizes the reference and does not alter that behavior.

Historical ~95% confirmation at ~16 s has not been recovered with its original full configuration and raw logs. It is not a target for tuning this campaign. Run validity and latency claims must use this campaign's own artifacts and finite horizon.
