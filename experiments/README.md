# Experiment orchestration

- `common/`: checked execution, resources, storage, provenance and run catalog.
- `liveness/`: declarative specifications, configuration and paper campaigns.
- `radio/`: calibration, current mobile specification, native checks and workflow.
- `studies/`: versioned research tracks and publication manifests.
- `paths.py`: shared repository root, independent of module nesting depth.

The public entrypoint is `python3 scripts/meshpay.py`; see
[commands and privileges](../docs/experiments/README.md).
