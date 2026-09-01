# Execution spec 01 — Runner, profiles, plots, and classical baseline

## Status
blocked

## Scope completed

- Extended the matrix/benchmark configuration path with resolved learning settings and topology/mobility pass-through. The benchmark keeps fixed node ranges and its existing dynamic authority-weight behavior.
- Added comparison/full run fingerprints and safe resume/append/config-match runner options.
- Added MeshPay, smoke, and generic-DTN profile files plus a profile validator.
- Added the shared routing catalog and migrated packet-loss and authority-isolation plot style metadata to it.

## Verification

- `PYTHONPYCACHEPREFIX=/tmp/meshpay_pycache python3 -m py_compile scripts/run_meshpay_benchmark_matrix.py examples/meshpay_benchmark.py meshpay/benchmark/config_fingerprint.py meshpay/benchmark/routing_catalog.py meshpay/offline/weighted_quorum.py meshpay/offline/nodes/client.py meshpay/offline/nodes/authority.py scripts/learning/validate_profile.py scripts/packet_loss/plot_loss_impact.py scripts/authority_isolation/plot_authority_isolation.py` — passed.
- `python3 scripts/learning/validate_profile.py configs/ca_fel_meshpay.json` and the smoke/generic variants — passed.
- `python3 -m pytest -q tests/test_learning_matrix_cli.py tests/test_authority_isolation_matrix.py tests/test_payload_batching_and_weight_cache.py` — 7 passed.
- Primary-profile packet-loss dry run produced the expected 20-client, 8-authority, mesh, 1000x1000 m, 1–3 m/s, fixed-range command.

## Evidence

- Profile: `configs/ca_fel_meshpay.json`; milestone seed: 20; baseline output root: `logs/benchmarks/ca-fel/matched/packet-loss`.
- The requested privileged packet-loss matrix command did not start. It exited before Mininet-WiFi setup with `sudo: a terminal is required to read the password`.

## Limitations or follow-up

- No classical benchmark or figure artifact exists yet; the three baseline matrices and final targeted-load plot catalog migration remain pending interactive/root-capable execution.
- The first 50-client run completed with zero confirmations and zero RX packets; the primary profile is now reduced to 20 clients for subsequent runs.
- Run the source-plan packet-loss, authority-isolation, and targeted-load commands from an interactive sudo terminal, then verify raw logs, fingerprints, attack validation/cleanup, and recovery before marking this specification complete.
