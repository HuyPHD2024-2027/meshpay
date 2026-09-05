# Task 07 — Run final emulation studies and statistical analysis

## Status

**Study matrix and analysis tooling prepared; final 375-run emulation is
pending execution.** Task 06 provides a valid low-rate preflight and smoke
evidence, but it is not substituted for independent five-seed replicates.

## Completed preparation

- [x] Added `scripts/generate_byzantine_final_matrix.py`, which writes six
  user-scaling configurations, ten authority-threshold configurations, one
  interaction configuration, and a manifest.
- [x] Added `scripts/analyze_byzantine_matrix.py`, which merges matrix
  summaries, excludes `run_valid=false` rows, reports invalid runs, detects
  missing expected seeds, and computes seed-level means with 95% confidence
  intervals.
- [x] Added tests for seed grouping, missing-seed coverage, and confidence
  interval input handling.
- [x] Generated and validated a dry-run manifest in `/tmp/meshpay_task07_matrix`:
  **375 expected runs**.
- [x] Five seeds are explicitly `[21, 22, 23, 24, 25]`; the three classical
  routers are Epidemic, Spray-and-Wait, and PRoPHET.

## Planned coverage

| Study | Matrix | Expected runs |
|---|---|---:|
| User scaling | 6 user fractions × 3 routers × 5 seeds | 90 |
| Authority threshold | 5 weight regimes × 2 behaviors × 3 routers × 5 seeds | 150 |
| Attack interaction | 3 attacks × 3 target compositions × 3 routers × 5 seeds | 135 |
| **Total** |  | **375** |

The authority regimes use eight equal-weight authorities: 0%, 12.5%, 25%,
37.5%, and 50% initial Byzantine authority weight. Actual resolved weight in
each `byzantine_metadata.json` remains authoritative after dynamic epochs.

## Commands

Generate the configurations:

```bash
python3 scripts/generate_byzantine_final_matrix.py \
  --output configs/byzantine_final_matrix
```

User-scaling study (90 runs):

```bash
python3 scripts/run_meshpay_benchmark_matrix.py --execute --continue-on-error \
  --clients 8 --authorities 8 --ranges 1000 --payment-rate 2 --duration 60 \
  --warmup 5 --settle-time 30 --medium mesh --routing epidemic,spray-and-wait,prophet \
  --seed 21,22,23,24,25 --no-mobility \
  --byzantine-config configs/byzantine_final_matrix/user_u00.json \
  --byzantine-config configs/byzantine_final_matrix/user_u10.json \
  --byzantine-config configs/byzantine_final_matrix/user_u25.json \
  --byzantine-config configs/byzantine_final_matrix/user_u34.json \
  --byzantine-config configs/byzantine_final_matrix/user_u50.json \
  --byzantine-config configs/byzantine_final_matrix/user_u75.json \
  --output-root logs/benchmarks/byzantine_task07/user_scaling
```

Authority-threshold study (150 runs) uses the ten `authority_*.json` files in
the generated directory and should be run separately for omission and
equivocation if results need distinct output roots.

Interaction study (135 runs) uses `interaction_below_bound.json`; run the
matrix separately for `packetloss`, `authority-isolation`, and `load`, each
with `--target-composition honest,byzantine,mixed` and five seeds.

After each study, analyse only its completed summaries:

```bash
python3 scripts/analyze_byzantine_matrix.py \
  logs/benchmarks/byzantine_task07/user_scaling/summary.json \
  --expected-seeds 21,22,23,24,25 \
  --output logs/benchmarks/byzantine_task07/user_scaling/analysis.json
```

## Required final evidence (pending)

- [ ] Complete expected router/seed/config/target coverage.
- [ ] Preserve invalid and missing runs in a coverage table.
- [ ] Report confirmation, acceptance, quorum latency, backlog, interface
  traffic, malicious payload bytes, and safety-oracle outcomes separately.
- [ ] Analyse before/during/after/settle cohorts and post-restoration
  payments for attack studies.
- [ ] Use seed-level 95% confidence intervals; never treat individual payments
  as independent replicates.
- [ ] Localise failures to the payment funnel before attributing them to
  quorum, routing, or Byzantine behavior.

## Evidence boundary

No final-study performance conclusion is made yet. The Task 06 smoke runs are
stored under `logs/benchmarks/byzantine_task06/` and remain validation anchors,
not members of the Task 07 five-seed matrix.

## Next action

Run the staged studies in a root-capable environment, then provide the summary
paths. The analysis script will produce the coverage and statistical record
needed before Task 08 figure regeneration.
