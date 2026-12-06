# Analysis

- `radio/`: shared PHY parameters, audited arithmetic, historical references,
  exact attribution, mean-backoff/unsaturated predictions and comparisons.
- `payments/`: wire sizes, deadline/acceptance metrics, liveness and campaign evidence.
- `network/`: historical Campaign T interface and exchange meshpay.analysis.
- `reporting/`: publication figures, tables, asset validation and LaTeX export.

Use `scripts/meshpay.py analyze` and `publish`. RF airtime, medium service and
application duration are distinct; confirmation, acceptance and censoring are
reported separately. No independent prediction is certified by exact timing
reconstruction alone. See [the radio guide](../docs/radio/model.md).
