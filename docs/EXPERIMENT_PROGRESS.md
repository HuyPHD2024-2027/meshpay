# MeshPay conditional-liveness progress

Updated: 2026-11-03. **Status: 28-node E0–E4 baseline PASSED (`scale28/e0_bootstrap_seed20_attempt02`); matrix execution unblocked.** Earlier 25-node and seven-node pilot data remain under `results/conditional_liveness/matrix_v2/` and must not be mixed with the new profile.

## Calibrated 20-client / 8-authority baseline (attempt02)

Use `--profile scale28` for scenario runs. Eight equal authority weights are 125,000 each out of 1,000,000; the strict `>2/3` rule requires **six** approvals.

* **Run Directory:** `results/conditional_liveness/scale28/e0_bootstrap_seed20_attempt02`
* **Preflight Status:** `PASS`
* **Trace Status:** `PASS` (all joins, causality, and quorum verifiers satisfied)
* **Outcomes:** 18 / 18 payments created, confirmed, and accepted (100.0% completion).
* **Latency:** Mean TTQ = 5.54 s, $p_{50}$ TTQ = 5.44 s, $p_{95}$ TTQ = 7.13 s.
* **Observation Tail:** 120.003 s (meets the required 120 s horizon).
* **Reference Baseline:** Freeze this directory as `--baseline` for all E0–E4 scenario runs.

Execution instructions for running E0–E4 scenarios across seeds are documented in `docs/EXPERIMENT_EXECUTION_GUIDE.md`.

## Earlier four-authority pilot (historical, not scale28 evidence)

The research question is whether a valid payment obtains a strict weighted-authority certificate before its deadline when contacts change or Byzantine relays withhold messages. The earlier pilot committee had **four equal-weight authorities; three valid approvals were required** (`3 × signed_weight > 2 × total_weight`). Certification and recipient acceptance are separate outcomes. One run/seed, rather than one payment, is the independent statistical observation.

### Why 120 seconds?

`T = 120 s` is the **predeclared primary measurement horizon** in [the evaluation design](MESHPAY_CONDITIONAL_LIVENESS_EVALUATION.md), which also proposes 60 s and 300 s sensitivity checks. The timer starts at each payment's creation, and the trace validator requires a full observation tail or censoring. The retained E0 compact and static E4 control runs pass that tail check. Their longest observed creation-to-certificate times were **32.767 s** and **5.191 s**, respectively, so 120 s is conservative for these static pilots. This does **not** prove 120 s is an optimal user-experience deadline or that it will distinguish mobile/attack conditions. Report 60 s sensitivity from raw timestamps; a 300 s sensitivity needs fresh runs with a longer observation tail. Keep the same deadline across paired controls and attacks.

## Chosen configurations and evidence

All rows request `node_range = 30 m` and Spray-and-Wait. **Requested range is not a hard physical cutoff:** the seed-20 bridge control recorded successful directed TTL=1 probes across about **60 m**. Use its raw probe trace for observed contact, not the nominal setting alone.

| Case | Nodes and declared area | Why this layout; what has been measured |
| --- | --- | --- |
| E0 compact; E1 reference | **25 = 21 clients + 4 authorities**, **120 × 120 m**. Static grid sites run from `(12,12)` to `(108,108)` at **24 m** spacing. | Meets the requested 20–30-node scale. Adjacent grid spacing is below the requested 30 m range, while the diagonal is about 34 m; this is a **geometric hypothesis**, not proof of radio edges. E0 seed 20: **18/18** certified by 120 s and accepted; reference workload `CANDIDATE`. E1 mobility uses the same declared box but has not run. |
| E0 sparse stress | **25 nodes**, **1490 × 120 m**; observed stations lie on `y=10` from `x=10` to `1450`, **60 m** apart. | Deliberately much more spread out than the compact grid, to measure a benign low-connectivity outcome. Seed-20 retry: **3/18** certified by 120 s, **0/18** accepted. It is a valid negative observation, not an attack reference. |
| E2/E3 bridge control | **7 = 3 clients + 4 authorities**, **200 × 200 m**; observed bounds `x=10…190`, `y=50…100`. | The box contains the fixed bridge coordinates; it is **not** a uniform 200 × 200 m placement. Seed-20 directed probes pass the bridge-cut check; **32/36** payments certified by 120 s and accepted. Attack runs remain pending. |
| E2/E4 close-diamond control | **7 nodes**, **200 × 200 m**; observed bounds `x=10…135`, `y=90…110`. | Two candidate relay branches are about **56 m per hop**. Seed-20 directed probes verify both branches; **36/36** payments certified by 120 s and accepted. The large declared box must not be used to claim low realized density. One/two-relay attacks remain pending. |

The 25-node compact choice meets the requested deployment scale; the seven-node bridge cases isolate relay mechanisms and **cannot support a 25-node E2–E4 claim**. The evaluation design proposed eight authorities, whereas this implemented pilot uses four. Results must be described as a four-authority prototype study unless the eight-authority design is separately implemented and rerun.

## Experiment status

| Experiment | Current valid evidence | Next required work |
| --- | --- | --- |
| **E0** calibration | Compact and sparse seed 20 pass the scoped outcome gate. | Repeat seeds 21–24; freeze the reference rate/topology after reviewing all seeds. |
| **E1** mobility | None in this matrix. | Run static/low/medium/high speed with matched seeds and validate each run. |
| **E2** relay placement | Seed-20 bridge and diamond benign controls pass. | Run paired random/strategic attacks and prove actual transit suppression. At seed 20, random and strategic choose the same relay, so that seed provides no placement contrast. |
| **E3** selective suppression | Seed-20 bridge control passes. | Run request-drop, signed-return-drop, probabilistic-drop, delay, and packet-loss comparisons; inspect the payment-stage funnel. |
| **E4** mobility × attack | Static no-attack seed-20 diamond control passes. | Run static one/two-relay attacks. Nine mobile E4 variants are **blocked** until an alternate-path mobile layout is implemented and measured. |

Five independent seeds per scenario are the **preliminary** replication gate; [the evaluation design](MESHPAY_CONDITIONAL_LIVENESS_EVALUATION.md) targets 30–50 per configuration for final confidence intervals. The currently supported static/compact subset has 18 scenario variants × five seeds = 90 scenario runs, plus bridge controls. Only **three** scenario runs currently pass in `matrix_v2`; the bridge control is an additional non-scenario run.

## Validation boundary and next action

Each scenario runner saves configuration, raw logs, trace review, output hashes, and claim-specific validation. A process exit of zero alone is insufficient. `observed_payment_outcomes=PASS` means the **measurement is valid**, not that payments succeeded. Full `scientific_eligibility` remains `INVALID` because continuous physical-contact intervals and unused residual-payment-capacity evidence are absent. The 30 m setting also needs stronger radio calibration if a hard 30 m transmission limit is essential. Plot only passing run groups with `scripts/plot_meshpay_validated_liveness.py --claim observed_payment_outcomes`; label those figures as **observed payment outcomes**, not full physical conditional-liveness proof.

Next: complete E0/E1 seeds, then run one seed-20 paired E2 bridge attack and one static E4 diamond attack before expanding the attack matrix. Do not rerun the passing bootstrap or overwrite existing run directories. Example next run from the repository root:

```bash
sudo python3 scripts/run_meshpay_scenario.py \
  --scenario e1_static --seed 20 \
  --baseline results/conditional_liveness/bootstrap_e0_25_seed21 \
  --outcome-only \
  --run-dir results/conditional_liveness/matrix_v2/e1_static_seed20
```

Implementation/test record: behavior-preserving refactor and prior non-root suite passed; after the latest topology/CLI fixes, focused benchmark, scenario, topology and figure tests passed **34/34**. The run directories and their `manifest.json`, `benchmark_config.json`, `payment.log`, `trace_review.json`, `scientific_validation.json`, and `output_hashes.json` are authoritative; earlier failed attempts are not aggregated.
