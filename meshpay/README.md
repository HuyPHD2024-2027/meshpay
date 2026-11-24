# `meshpay/` — MeshPay Payment Protocol, Quorum Logic & Emulation Harness

Implements the FastPay-style offline digital payment protocol atop the DTN bundle layer, including epoch-weighted Byzantine quorums, adversarial profiles, typed experiment configuration, metric collectors, and interactive CLIs.

## Key Modules

### Protocol Types — [`types/`](types/)
* **[`types/transaction.py`](types/transaction.py)**: Offline payment message schemas (`TransferOrder`, `SignedTransferOrder`, `ConfirmationOrder`) and DTN payload serialization.
* **[`types/state.py`](types/state.py)**: Account, authority, and epoch state representations.
* **[`types/common.py`](types/common.py)**: Shared type definitions and identifiers.

### Offline Execution Core & Quorums — [`offline/`](offline/)
* **[`offline/dtn_adapter.py`](offline/dtn_adapter.py)**: `DTNAdapter` bridging MeshPay client/authority actors to per-station `DTNRouter` daemons over Unix IPC sockets.
* **[`offline/quorum.py`](offline/quorum.py)** & **[`offline/weighted_quorum.py`](offline/weighted_quorum.py)**: Dynamic epoch snapshots and `> 2/3 W_e` weighted finality certificate aggregation/verification.
* **[`offline/virtual_accounts.py`](offline/virtual_accounts.py)**: Virtual account mapping (`staX/uNNNNN`) multiplexing many user accounts onto physical Mininet-WiFi stations.
* **[`offline/crypto.py`](offline/crypto.py)**, **[`offline/wallet.py`](offline/wallet.py)**, **[`offline/constants.py`](offline/constants.py)**: Signing, wallet balances, and protocol constants.
* **[`offline/nodes/client.py`](offline/nodes/client.py)** & **[`offline/nodes/authority.py`](offline/nodes/authority.py)**: Honest `Client` and `Authority` protocol actors.

### Byzantine Modeling — [`offline/byzantine_nodes/`](offline/byzantine_nodes/)
* **[`offline/byzantine_nodes/byzantine_profiles.py`](offline/byzantine_nodes/byzantine_profiles.py)**: Deterministic adversarial behavior profiles (`silent`, `sign_invalid`, `delay`, `flood`).
* **[`offline/byzantine_nodes/byzantine_authority.py`](offline/byzantine_nodes/byzantine_authority.py)** & **[`offline/byzantine_nodes/byzantine_client.py`](offline/byzantine_nodes/byzantine_client.py)**: Byzantine authority and spamming/equivocating client implementations.
* **[`offline/byzantine_nodes/safety_oracle.py`](offline/byzantine_nodes/safety_oracle.py)**: `ByzantineSafetyOracle` checking certificate uniqueness and conservation invariants.

### Benchmarking, Wi-Fi 6 & Telemetry — [`benchmark/`](benchmark/)
* **[`benchmark/payment_config.py`](benchmark/payment_config.py)** & **[`benchmark/normalized_config.py`](benchmark/normalized_config.py)**: Typed `MeshPayBenchmarkConfig` and router mapping (`ROUTER_FILES`).
* **[`benchmark/scenarios.py`](benchmark/scenarios.py)**: Mininet-WiFi topology, station placement, and `RandomDirection` mobility builders.
* **[`benchmark/wifi6_emulation.py`](benchmark/wifi6_emulation.py)**: IEEE 802.11ax (`ax2`/`ax5`/`ax`) `wmediumd` + Soft-AP / `adhoc_calibrated` builders (`WiFi6EmulationConfig`, `create_wifi6_network`, `wait_wifi6_ready`).
* **[`benchmark/payment_metrics.py`](benchmark/payment_metrics.py)**, **[`benchmark/metrics.py`](benchmark/metrics.py)**, **[`benchmark/network_metrics.py`](benchmark/network_metrics.py)**, **[`benchmark/collectors.py`](benchmark/collectors.py)**: End-to-end quorum latency, throughput, survival, and `btvn_metrics.json` extractors.
* **[`benchmark/protocol_trace.py`](benchmark/protocol_trace.py)** & **[`benchmark/state_trace.py`](benchmark/state_trace.py)**: Append-only `ProtocolTrace` (`traces/payments.jsonl`) and node state snapshots.
* **[`benchmark/run_artifacts.py`](benchmark/run_artifacts.py)**, **[`benchmark/log_io.py`](benchmark/log_io.py)**, **[`benchmark/report.py`](benchmark/report.py)**, **[`benchmark/traffic.py`](benchmark/traffic.py)**: Provenance manifests, Poisson/open-loop traffic generators, and run summaries.

### CLIs & Mininet Integration — [`cli/`](cli/)
* **[`cli/meshpay_cli.py`](cli/meshpay_cli.py)**: `MeshPayRuntime` and interactive payment shell (`pay`, `vpay`, `balance`, `payments`, `dtnlog`).
* **[`cli/oppnet_cli.py`](cli/oppnet_cli.py)** & **[`mininet_cmd.py`](mininet_cmd.py)**: Generic OppNet shell and Mininet command helpers.

