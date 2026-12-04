# MeshPay research workspace

MeshPay studies quorum validation for offline payments over opportunistic wireless
networks. The current paper evaluates liveness under mobility, finite contact
capacity and Byzantine faults. The Wi-Fi 6 work separately audits the emulator's
radio timing and the 20-client/8-authority mobile base case. Adaptive scheduling
and forwarding remain proposed work.

The payment lifecycle is `TransferOrder -> SignedTransferOrder -> ConfirmationOrder
-> recipient acceptance`. Confirmation, recipient acceptance, RF airtime, medium
service and application elapsed time are distinct measurements.

## Commands

Run from this directory:

```bash
python3 scripts/meshpay.py studies
python3 scripts/meshpay.py check all
python3 scripts/meshpay.py check radio --native
python3 scripts/meshpay.py run radio-base --dry-run
sudo python3 scripts/meshpay.py run radio-base
python3 scripts/meshpay.py index --output results/catalog.json
python3 scripts/meshpay.py publish paper-2026
python3 scripts/meshpay.py publish report-slides
python3 scripts/meshpay.py publish wifi6-slides
```

Tests and analysis normally run without root. Native installation and Mininet
execution require root. Under sudo, checks use the invoking user's pytest.
`examples/meshpay_benchmark.py` remains the privileged single-run benchmark API;
`scripts/radio_exchange/run_approved.sh` forwards to the current radio workflow.
See [INSTALL](INSTALL) for the underlying Mininet-WiFi environment.

## Repository map

| Path | Responsibility |
|---|---|
| `meshpay/offline/`, `meshpay/types/` | Payment protocol, authorities, clients and quorum verification |
| `dtn/` | Bundle storage, forwarding, wire framing, sessions and contact discovery |
| `meshpay/benchmark/` | Resolved benchmark configuration, metrics and runtime instrumentation |
| `experiments/` | Shared execution, liveness/radio orchestration and study specifications |
| `analysis/` | Radio, payment/network interpretation and publication export |
| `native/wmediumd/` | Custom radio implementation and patches |
| `tests/` | Unit, integration and regression verification with preserved fixtures |
| `results/` | Immutable raw run evidence and generated run catalog |
| `results/figures/` | Canonical PNG assets and supporting tables for current publications |
| `results/legacy_publication_assets/` | Frozen historical non-PNG publication inputs |
| `docs/` | Current guidance, historical notes and reference PDFs |

Mininet-WiFi infrastructure under `mn_wifi/`, `bin/`, `hostap/` and the upstream
examples remains available. The refactor does not redesign routing or change
payment validation.

## Publications and evidence

Start with [the research guide](docs/README.md),
[experiment commands](docs/experiments/README.md), and
[retention/reproducibility](docs/reproducibility/README.md).
`experiments/studies/publications.json` records figure placements, hashes,
consumers and evidence status for the current paper and both slide decks.
`MESHPAY_LATEX_ROOT` overrides the default sibling `../Latex` directory.

A successful process, unit test or figure-integrity check does not establish a
valid experiment. Preserve model revisions, exact run IDs, confirmation versus
acceptance, run-end censoring and missing evidence. The results layout and PNG-only policy are documented in [results/figures/README.md](results/figures/README.md).
The detailed cleanup and
recovery record is [refactor_audit.json](docs/reproducibility/refactor_audit.json).
