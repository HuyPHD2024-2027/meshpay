# Package migration

Base: PR #14 at 3b8bf1f. This migration consolidates the existing research code; it does not implement a new routing policy or tune Wi-Fi 6.

| Previous | Current |
| --- | --- |
| dtn/ | meshpay/dtn/ (routing policies in routing/) |
| attacks/ | meshpay/attacks/ |
| meshpay/offline/, meshpay/types/ | meshpay/payments/, meshpay/payments/types/ |
| native/wmediumd/ | meshpay/network/wifi6/native/ |
| meshpay/mininet_cmd.py, meshpay/benchmark/wifi6_emulation.py | meshpay/network/mininet.py, meshpay/network/wifi6/emulator.py |
| analytical radio modules | meshpay/models/radio/ |
| DTN and payment trace modules | meshpay/telemetry/ |
| experiments/, meshpay/benchmark/ | meshpay/experiments/, meshpay/experiments/benchmark/ |
| analysis/ | meshpay/analysis/ |
| experiments/configs/, experiments/studies/ | configs/, configs/studies/ |
| scripts/meshpay.py | meshpay/__main__.py (old script delegates) |
| examples/meshpay_benchmark.py | meshpay/experiments/benchmark/runner.py (old script delegates) |

All existing test fixtures and historical source tables remain. The native source fingerprint retains the historical logical key names, but current provenance records real source locations. The application discriminator meshpay.offline is deliberately unchanged. No old raw run is rewritten.

## Verification on the Linux source checkout

```bash
python3 -m meshpay check layout
python3 -m meshpay studies
python3 -m meshpay run radio-base --dry-run
python3 -m meshpay check all
python3 -m meshpay check radio --native
sudo python3 -m meshpay install
```

Run matched wireless and mobile smoke tests with the original configuration before merging. Do not equate import/path checks with protocol correctness. The newer local candidate mentioned in the earlier handoff remains unavailable on the remote. Integrate and verify it independently rather than assuming it is included here.

The Mininet-WiFi fork and system submodules remain at required root locations (see third_party/README.md); a physical vendor relocation is deferred until installation and native-build compatibility are proven. The current modules have been grouped, not merged into monolithic replacements; consolidation of duplicated algorithms requires separate evidence-backed changes.

## Calibration compatibility correction

The historical `legacy-radio` calibration is explicitly tagged `historical_summary_vector_fixture_v1`. Its isolated synthetic router reproduces the original wire framing using a calibration-only adapter; it is not a new measurement of production receipt-history forwarding. The original 1.214 ms reference remains historical. Current production loopback tests verify its actual summary, retention receipts and final-destination filtering separately. Native calibration and production DTN behavior are unchanged. Trial reset uses the current inventory state, and unique per-writer temporary files prevent concurrent abort marker races. New figure-export tests enforce six PNGs and zero PDFs.
