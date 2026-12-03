# Experiments and commands

Run commands from the repository root:

```bash
python3 scripts/meshpay.py studies
python3 scripts/meshpay.py check all
python3 scripts/meshpay.py check radio --native
python3 scripts/meshpay.py run radio-base --dry-run
sudo python3 scripts/meshpay.py run radio-base
python3 scripts/meshpay.py index --output results/catalog.json
python3 scripts/meshpay.py compact-failed FAILED_RUN
python3 scripts/meshpay.py publish paper-2026 --check-only
python3 scripts/meshpay.py publish report-slides
python3 scripts/meshpay.py publish wifi6-slides
```

The radio-base workflow checks the implementation, installs the current native
stack, performs held-out calibration, gates the one 20-client/8-authority mobile
case, exports six visuals and updates its deck. Under sudo, Python tests run as
the invoking user so user-installed pytest remains visible. Installation and
Mininet retain root privileges. Native verification alone is rootless.

Additional commands expose lower-level operations through the same interface:

```bash
python3 scripts/meshpay.py run radio-calibration --dry-run
python3 scripts/meshpay.py run radio-mobile --dry-run
python3 scripts/meshpay.py run liveness --dry-run
python3 scripts/meshpay.py run load-stress inventory
python3 scripts/meshpay.py analyze radio-run --run RUN --output NEW_OUTPUT
python3 scripts/meshpay.py analyze radio-audit --run RUN --output NEW_OUTPUT
python3 scripts/meshpay.py analyze radio-references --output NEW_OUTPUT
python3 scripts/meshpay.py analyze stress-figures --root RUN_ROOT --output-dir NEW_OUTPUT
```

Study JSON files under `experiments/studies/` distinguish historical paper
experiments, current radio validation, and proposed scheduling work. Historical
Campaign T and load-stress outputs remain at their original paths; source
relocation does not relabel their radio model or imply fresh validation.

The compatibility shell entrypoint `scripts/radio_exchange/run_approved.sh`
forwards to `scripts/meshpay.py run radio-base`. Other redundant shell launchers
and unused exploratory plotting commands were removed with a recovery snapshot.
