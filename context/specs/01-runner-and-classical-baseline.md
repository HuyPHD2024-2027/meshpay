# 01 — Runner, profiles, plots, and classical baseline

Original checkpoints: Tasks 03–06. This specification creates one reproducible execution path for both classical and future learning routers before any learning performance claim is made.

## What it does

Extends the existing MeshPay matrix runner and benchmark command line so one matrix definition can select a router, workload, learning mode, checkpoint locations, learning bandwidth budget, and authority-weight policy. It also makes all comparison plotters data-driven and freezes the MeshPay, smoke, and generic-DTN profiles. Finally, it produces a matched, one-seed classical reference set for Epidemic, Spray-and-Wait, and PRoPHET.

## What changes

- `scripts/run_meshpay_benchmark_matrix.py`: accept `local-q`, `wafl-q`, `cached-dfl-q`, and `ca-fel`; add `--profile`, `--workload`, `--learning-mode`, `--load-model-dir`, `--save-model-dir`, and `--learning-byte-fraction`.
- `examples/meshpay_benchmark.py`: accept and persist those resolved settings in `benchmark_config.json`. Classical routers must report model operations as `not_applicable`, not pretend to load or train a model.
- `meshpay/benchmark/routing_catalog.py` and the three attack plotters: centralize seven-router order, labels, colors, markers, and line styles; discover present routers/conditions from data; output PNG, PDF, and plotted CSV/JSON.
- `configs/ca_fel_meshpay.json`, `configs/ca_fel_smoke.json`, `configs/ca_fel_generic_dtn.json`, profile validator, and corresponding tests.

## How it changes behavior

Profile JSON is applied as parser defaults; an explicit CLI value always wins. Resolved—not merely requested—settings enter `RunSpec`, benchmark configuration, summary rows, and the full run fingerprint. Authority weights retain the benchmark's existing dynamic behavior. Plot confidence intervals use independent seeds, never time bins, and an unknown router must raise/label explicitly rather than being silently plotted as Epidemic.

Run the exact source-plan packet-loss, authority-isolation, and targeted-load commands with `--resume --append-summary --require-config-match` only after those features/fingerprints exist. Every classical point needs raw artifacts, an installed/validated/removed attack, recovery observation, and generated figures.

## Impact and expected result

The later routers share identical workload/topology/attack conditions, preventing a CLI difference from being mistaken for an algorithm result. The expected output is a valid three-router baseline in `logs/benchmarks/ca-fel/matched/` and `figures/ca-fel/classical/`, with configuration evidence for every row.

## Verification and result record

Run the focused runner, learning-CLI, catalog, plot, and profile tests. Dry runs must display all resolved child arguments. Validate profile files before emulation. In `context/results/01-runner-and-classical-baseline.md`, list changed files, commands/tests, profile and fingerprint values, raw run directories, plot paths, router/seed coverage, and any unavailable fingerprint prerequisite.
