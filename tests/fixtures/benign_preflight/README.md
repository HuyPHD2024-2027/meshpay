# Measured legacy preflight fixture

Copied from results/conditional_liveness/benign_smoke_attempt02, run locally
on 2026-10-29. Payment/network logs, configs, committee and safety report are
unchanged. benchmark.json retains config/timing/weights/safety but trims metric
summaries to the fields checked by the reviewer. benchmark.csv retains its
header and first four rows. Tests do not use this fixture for scientific plots
or infer independent replications. Expected measured counts: 4 created,
4 confirmed, 2 accepted, 16 authority signatures, 14 returned approvals.
