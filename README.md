# MeshPay research workspace

MeshPay studies weighted Byzantine quorum collection for offline payments over opportunistic wireless networks. The wireless model is a controlled substrate, not the routing contribution. RF airtime, MAC service, complete exchange latency, certification and recipient acceptance remain different measurements.

## Run from the repository root

```bash
python3 -m meshpay --help
python3 -m meshpay studies
python3 -m meshpay check layout
python3 -m meshpay check all
python3 -m meshpay check radio --native
sudo python3 -m meshpay install
python3 -m meshpay run radio-base --dry-run
sudo python3 -m meshpay run radio-base
python3 -m meshpay analyze radio-pure-airtime TRACE --output NEW_OUTPUT
python3 -m meshpay restore-assets report-slides
python3 -m meshpay publish report-slides --check-only
```

The previous `scripts/meshpay.py` command and `examples/meshpay_benchmark.py` remain thin compatibility entrypoints. Use `python3 -m meshpay run benchmark` for direct benchmark options. Run from a source checkout with installed Mininet-WiFi dependencies; wheel-only installation does not replace the system emulator or repository study catalog. Native installation and emulation require root. A layout check is not a native or live-emulation test.

## Package layout

```text
meshpay/
  __main__.py            canonical CLI
  paths.py               checkout, configuration and artifact locations
  payments/              clients, authorities, weighted quorums, types
  dtn/                   transport, discovery, store, wire
    routing/             epidemic, spray-and-wait, PRoPHET
  network/
    wifi6/
      emulator.py        wireless configuration
      native/            original C sources and patches
  models/radio/          analytical PHY/MAC and contention references
  telemetry/             bundle, TCP, radio and protocol traces
  attacks/               fault injection
  experiments/           orchestration and benchmark runtime
    benchmark/
    liveness/
    radio/
  analysis/              interpretation, metrics and PNG reporting
configs/
  btvn_baseline/
  studies/
results/                 local raw runs and generated PNGs
tests/                   regression, unit and integration checks
third_party/             documented upstream boundary
```

The native C/header/patch bytes and upstream system dependencies retain their original identities. The upstream fork and Git submodules remain at required root paths; see [upstream boundary](third_party/README.md). Historical wire values such as `meshpay.offline` remain unchanged.

See [architecture](docs/architecture/README.md), [experiments](docs/experiments/README.md), [radio model](docs/radio/model.md), and [reproducibility](docs/reproducibility/README.md). Historical artifacts are recoverable from their recorded Git commit; no new archive is tracked. Do not delete raw results or relabel historical observations as new measurements.
