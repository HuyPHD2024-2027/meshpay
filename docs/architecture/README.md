# Architecture

The research code is grouped inside one Python package.

| Layer | Package |
| --- | --- |
| Payment validation and weighted quorum | meshpay.payments |
| Opportunistic network, bundle store and TCP | meshpay.dtn |
| Routing policies | meshpay.dtn.routing |
| Network and Wi-Fi 6 substrate | meshpay.network |
| Analytical radio models | meshpay.models.radio |
| Observations and trace formats | meshpay.telemetry |
| Fault injection | meshpay.attacks |
| Experiment orchestration and benchmark runtime | meshpay.experiments |
| Offline metrics and publication generation | meshpay.analysis |

The canonical command is `python3 -m meshpay`. Existing benchmark and CLI script paths remain compatibility wrappers. Imports use the canonical package names. Study JSON is under `configs/studies/`; `meshpay.paths` centralizes root, configuration, native and routing paths. The protocol payload discriminator `meshpay.offline` is a wire value, not a Python import; it must not be renamed.

This migration groups existing implementations rather than redesigning them. Do not modify the stable wireless substrate when evaluating a new routing policy. No native patch content is changed by relocation; logical source fingerprint keys remain stable. New traces record actual current paths. Historical runs are not rewritten.

Mininet-WiFi and its system dependencies stay at their existing upstream locations until separately verified. See ../../third_party/README.md.
