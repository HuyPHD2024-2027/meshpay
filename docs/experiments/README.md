# Experiments and commands

Run commands from the repository root:

```bash
python3 -m meshpay studies
python3 -m meshpay check all
python3 -m meshpay check radio --native
python3 -m meshpay run radio-base --dry-run
sudo python3 -m meshpay run radio-base
python3 -m meshpay index --output results/catalog.json
python3 -m meshpay compact-failed FAILED_RUN
python3 -m meshpay restore-assets all
python3 -m meshpay publish paper-2026 --check-only
python3 -m meshpay publish report-slides
python3 -m meshpay publish wifi6-slides
```

The radio-base workflow checks the implementation, installs the current native
stack, performs held-out calibration, gates the one 20-client/8-authority mobile
case, exports six visuals and updates its deck. Under sudo, Python tests run as
the invoking user so user-installed pytest remains visible. Installation and
Mininet retain root privileges. Native verification alone is rootless.

Additional commands expose lower-level operations through the same interface:

```bash
python3 -m meshpay run radio-calibration --dry-run
python3 -m meshpay run radio-mobile --dry-run
python3 -m meshpay run liveness --dry-run
python3 -m meshpay run load-stress inventory
python3 -m meshpay analyze radio-run --run RUN --output NEW_OUTPUT
python3 -m meshpay analyze radio-audit --run RUN --output NEW_OUTPUT
python3 -m meshpay analyze radio-references --output NEW_OUTPUT
python3 -m meshpay analyze stress-figures --root RUN_ROOT --output-dir NEW_OUTPUT
```

Study JSON files under `configs/studies/` distinguish historical paper
experiments, current radio validation, and proposed scheduling work. Historical
Campaign T and load-stress outputs remain at their original paths; source
relocation does not relabel their radio model or imply fresh validation.

Use `python3 -m meshpay run radio-base` instead of the removed compatibility shell wrapper. All current workflows use the same Python CLI.
