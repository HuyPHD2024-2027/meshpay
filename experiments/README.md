# `experiments/` — Multi-Seed Campaign Runners

Orchestrators for reproducible BTVN conditional-liveness experimental campaigns.

## Key Modules

* **[`run_btvn_liveness_suite.py`](run_btvn_liveness_suite.py)**: Unified BTVN liveness campaign runner supporting `--dry-run`, `--campaign {M,C,B,X,S,all}`, `--seeds`, `--cases`, paired controls, resource guards, skip/resume for passing runs, and per-run `btvn_metrics.json` export under `results/btvn_suite/<campaign>/<case_id>_seed<seed>/`. Extend sweeps by adding `BtvnCaseSpec` entries in `build_campaign_specs()`.
* **[`storage_manager.py`](storage_manager.py)**: Experiment log directory, artifact pruning, and disk space management helpers.

