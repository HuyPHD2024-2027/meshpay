# Verification

`python3 scripts/meshpay.py check all` runs the existing regression suite.
`check radio --native` adds a standalone native build and TCP-header parser check.

- `unit/`: DTN behavior, benchmark configuration, storage and radio arithmetic.
- `integration/`: exchange/calibration, liveness exporters and native C fixtures.
- `regression/`: protocol, scenario, artifact and publication compatibility.
- `fixtures/`: preserved reference evidence; these files are dependencies, not clutter.

Mininet execution requires root and a valid installed stack. Unit test success,
asset integrity and process exit status are not substitutes for valid emulation.
