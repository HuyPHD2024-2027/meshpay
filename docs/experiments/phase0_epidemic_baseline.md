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

From the repository root, first inspect the exact commands without root:

```bash
python3 -m meshpay.experiments.benchmark.phase0 plan --topologies static --rates 0.1 --seeds 20
```

Run one smoke cell (the full reference duration and settings):

```bash
sudo env WMEDIUMD_DIR=/home/huydq/PHD2024-2027/wmediumd python3 -m meshpay.experiments.benchmark.phase0 run --topologies static --rates 0.1 --seeds 20
```

Run both topologies and all rates for seed 20 in a fresh root:

```bash
sudo env WMEDIUMD_DIR=/home/huydq/PHD2024-2027/wmediumd python3 -m meshpay.experiments.benchmark.phase0 run --seeds 20 --output-root results/phase0_seed20
```

Run the complete matrix in another fresh root:

```bash
sudo env WMEDIUMD_DIR=/home/huydq/PHD2024-2027/wmediumd python3 -m meshpay.experiments.benchmark.phase0 run --output-root results/phase0_full
```

Regenerate consolidated reports from existing artifacts without starting Mininet:

```bash
python3 -m meshpay.experiments.benchmark.phase0 report --output-root results/phase0_full
```

If the run directory is owned by root, write regenerated reports into a separate user-owned directory:

```bash
python3 -m meshpay.experiments.benchmark.phase0 report --output-root results/phase0_full --report-dir results/phase0_full_analysis
```

The native radio source directory and installed `wmediumd` must pass the existing fingerprint check. A run that fails this check is marked `FAILED`; no substitution of a different radio model occurs. These commands require root because Mininet-WiFi creates network namespaces and interfaces.

## Artifacts and interpretation

Each run contains `manifest.json` (exact command, Git revision, source hashes, specification hash, relevant environment, resolved transport and kernel TCP sysctls), `requested_config.json`, `benchmark_config.json`, `radio_provenance.json` (binary SHA-256, native-source fingerprint, effective MCS/bandwidth environment), `wmediumd_stats.json`, `network_raw.jsonl`, `payment.log`, router/protocol/radio traces, `benchmark.json`, `benchmark.csv`, `console.log`, and `phase0_status.json` when launch returns. A missing file makes the run incomplete in the report.

The campaign root contains `phase0_report.json`, `phase0_runs.csv`, `phase0_groups.json`, and `phase0_groups.csv`. The JSON preserves payment funnel counts, DTN/discovery event counts, failure phases, weighted quorum configuration and the full per-run Kaplan–Meier curve. CSV columns give scalar run and topology/rate summaries. `phase0_confirmation_rate.{png,pdf}` shows the mean across completed seeds with observed min/max bars; group files state how many seeds contributed. `phase0_seed20_quorum_cdf.{png,pdf}` plots 1 minus Kaplan–Meier survival by time since payment creation for the measured seed-20 cells, with censor counts in the legend. Figures are generated only when eligible measured runs exist. The mean confirmation latency in the scalar report is explicitly labeled **confirmed only**; an unconfirmed payment is right-censored at that run's observation end, not assigned a fabricated latency.

`complete` means the process returned successfully, required files exist and key configuration fields match. `workload_valid` checks the actual 120 s generation duration, expected payment count and submission failures. `latency_accounting_valid` reconciles Kaplan–Meier observations, confirmations and right-censored payments. `analysis_eligible` requires all three checks; only these runs contribute to group rates and figures. `transport_positive` requires at least one transfer delivered to an authority and at least one confirmation. A zero-confirmation run is still reported, but is not evidence that quorum weights are the bottleneck. Interface RX/TX rates, radio MAC retry counters and logical payment payload rates have separate fields and units.

## Current evidence and limitations

The smoke cell, seed-20 sweep and full 50-cell campaign have been executed. See [the measured campaign report](phase0_campaign_results_2026-12-05.md) for run validity, observed rates, provenance and figure locations. Older run directories are useful context but are not incorporated as Phase 0 measurements because their code and configuration differ.

The selected revision provides radio MAC counters and raw frame traces, broadcast beacon events, unicast probe events, router exchange/failure traces, payment funnel events, interface counters and weighted-quorum snapshots. It does **not** export per-socket `TCP_INFO` RTT/cwnd/window history, ARP resolution timing, effective per-station TX power, a synchronized geometric contact trace, or an exact packet capture joined to a directed exchange. Those fields are explicitly unavailable in each consolidated row. The existing `connect_timing` radio sidecar measures fresh userspace `connect()` wall time; it does not by itself separate ARP, SYN retransmission and scheduler delay. An idle persistent inbound session may occupy a slot in this revision; this campaign characterizes the reference and does not alter that behavior.

Historical ~95% confirmation at ~16 s has not been recovered with its original full configuration and raw logs. It is not a target for tuning this campaign. Run validity and latency claims must use this campaign's own artifacts and finite horizon.
