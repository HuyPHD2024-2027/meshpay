# MeshPay: Opportunistic Wireless Payments on Mininet-WiFi

MeshPay is an emulation testbed for studying **conditional liveness** of offline, authority-quorum digital payments over disrupted **opportunistic wireless networks (OppNets)**. It combines **Mininet-WiFi** (`wmediumd` physical-layer interference + mobility), a modular **DTN store-carry-forward layer**, and a **FastPay-style Byzantine-resilient payment protocol**.

> **Scope of this repository:** Run and extend Mininet-WiFi liveness emulations across **transaction rate**, **mobility**, **node density**, **relay/contact capacity**, and **Byzantine nodes**, and regenerate publication figures directly from measured emulation traces.

---

## 1. OppNet Implementation on Mininet-WiFi

The OppNet substrate provides payload-agnostic delay-tolerant bundle forwarding across intermittent IEEE 802.11 links without relying on end-to-end Internet connectivity.

### OppNet Architecture Overview

```mermaid
flowchart TB
    subgraph App["Application / CLI / Benchmark Layer"]
        OppCLI["OppNetCLI / Benchmark / MeshPayRuntime"]
    end

    subgraph NS1["Mininet-WiFi Station Namespace (sta_i)"]
        RouterA["DTNRouter Daemon (dtn/router.py)"]
        PolicyA["Routing Policy: Epidemic / Spray-and-Wait / PRoPHET"]
        StoreA["BundleStore (dtn/store.py: deduplication + max_bundles/max_bytes)"]
        FaultA["Optional RelayFaultPolicy (attacks/relay_policy.py)"]
        TraceA["Router Trace (dtn/tracing.py)"]
        RouterA --- PolicyA
        RouterA --- StoreA
        RouterA --- FaultA
        RouterA --- TraceA
    end

    subgraph NS2["Peer Station Namespace (sta_j)"]
        RouterB["Peer DTNRouter Daemon + BundleStore"]
    end

    subgraph Radio["Mininet-WiFi Wireless Channel (mn_wifi/)"]
        Channel["mac80211_hwsim + wmediumd (path loss, interference, mobility)"]
    end

    OppCLI -->|"Unix control socket (inject bundle / update policy)"| RouterA
    RouterA -->|"Unix delivery socket (when bundle.dst == local_node)"| OppCLI
    RouterA <-->|"UDP :45555 (adhoc discover/peer) or iw dump (mesh)"| Channel
    RouterA <-->|"TCP :46666 (opening_summary + bundle_batch)"| Channel
    Channel <-->|"802.11 ad-hoc / 802.11s mesh"| RouterB
```

Each Mininet-WiFi station runs one independent `DTNRouter` process inside its Linux network namespace. Applications inject and receive opaque `Bundle` objects over local Unix domain sockets (`control_socket` and `delivery_socket`), while neighbor discovery (`UDP :45555` or `iw` mesh tables) and anti-entropy summary-vector synchronization (`TCP :46666`) exchange bundles during physical contact windows; transit relays never inspect payment semantics and only deliver upward when `bundle.dst` matches the local node. See [`dtn/README.md`](dtn/README.md) for bundle storage, convergence framing, and routing policy details.

---

## 2. MeshPay Protocol & Liveness Emulation Stack

Built atop the OppNet layer, MeshPay executes FastPay-style offline payments across mobile client stations and an authority committee.

### MeshPay Architecture Overview

```mermaid
flowchart TB
    subgraph Control["Control & Campaign Plane"]
        Suite["run_btvn_liveness_suite.py / meshpay_benchmark.py"]
        Topo["Scenarios & Mobility (meshpay/benchmark/scenarios.py)"]
        Atk["Attack Controller & Byzantine Plans (attacks/, byzantine_nodes/)"]
        Suite --> Topo
        Suite --> Atk
    end

    subgraph Runtime["MeshPay Protocol Plane (meshpay/cli/meshpay_cli.py)"]
        RT["MeshPayRuntime"]
        Clients["Client / ByzantineClient (staX + virtual staX/uNNNNN)"]
        Auths["Authority / ByzantineAuthority"]
        Quorum["WeightRegistry (>2/3 Epoch Quorum) & ByzantineSafetyOracle"]
        Adapter["DTNAdapter (meshpay/offline/dtn_adapter.py)"]
        RT --- Clients
        RT --- Auths
        RT --- Quorum
        RT --- Adapter
    end

    subgraph OppNet["OppNet Transport Plane (dtn/ + mn_wifi/)"]
        DTN["Per-Station DTNRouter Daemons over Mininet-WiFi + wmediumd"]
    end

    subgraph Telemetry["Telemetry & Plotting Plane"]
        Traces["ProtocolTrace (traces/payments.jsonl) & NodeStateCollector"]
        Metrics["btvn_metrics.json (meshpay/benchmark/payment_metrics.py)"]
        Plots["plot_btvn_liveness_line_figures.py -> L1a..L6"]
        Traces --> Metrics --> Plots
    end

    Topo --> RT
    Atk --> RT
    Adapter <-->|"Unix IPC sockets (TransferOrder / SignedTransferOrder / ConfirmationOrder)"| DTN
    RT --> Traces
```

### Payment Protocol Flow

```mermaid
sequenceDiagram
    participant S as Sender Client
    participant R as OppNet DTN Relays
    participant A as Authorities
    participant D as Recipient Client

    S->>R: TransferOrder (signed by sender)
    R-->>A: Opportunistic multi-hop delivery
    A->>A: Verify balance, sequence, & epoch; sign vote
    A-->>R: SignedTransferOrder (epoch weight w_a)
    R-->>S: Return votes until > 2/3 W_e collected
    S->>R: ConfirmationOrder (quorum certificate)
    R-->>D: Recipient verifies certificate & accepts payment
    R-->>A: Authorities finalize off-chain account state
```

1. Sender creates a signed `TransferOrder` and injects it into its local DTN router targeting authorities.
2. Authorities validate balances/sequences and return `SignedTransferOrder` votes carrying an epoch-scoped weight.
3. Sender collects valid votes exceeding **> 2/3 of total committee weight** and creates a `ConfirmationOrder`.
4. `ConfirmationOrder` propagates to the recipient (acceptance) and authorities (state finalization).

### Repository Map

| Folder | Role | Documentation / Highlights |
| :--- | :--- | :--- |
| **[`dtn/`](dtn/)** | DTN bundles, finite buffers, TCP sync, Epidemic / Spray-and-Wait / PRoPHET routers | [`dtn/README.md`](dtn/README.md) |
| **[`meshpay/`](meshpay/)** | Payment types, weighted `> 2/3` quorum, Byzantine nodes, Wi-Fi 6 & benchmark harness, CLIs | [`meshpay/README.md`](meshpay/README.md) |
| **[`attacks/`](attacks/)** | Relay fault policies, attack controller, authority isolation / loss / load sweeps | [`attacks/README.md`](attacks/README.md) |
| **[`experiments/`](experiments/)** | Multi-seed BTVN liveness campaign suite (`M`, `C`, `B`, `X`, `S`) | [`experiments/README.md`](experiments/README.md) |
| **[`analysis/`](analysis/)** | Analytical 802.11ax airtime + Bianchi contention model (`wifi6_airtime.py`) | [`analysis/README.md`](analysis/README.md) |
| **[`scripts/`](scripts/)** | Wi-Fi 6 calibration and `L1a`–`L6` figure generation scripts | [`scripts/README.md`](scripts/README.md) |
| **[`mn_wifi/`](mn_wifi/)** | Mininet-WiFi `wmediumd` interference, mobility, and 802.11ax (`ax2`/`ax5`/`ax`) range/rate support | [`mn_wifi/devices.py`](mn_wifi/devices.py) |
| **[`examples/`](examples/)** | Interactive & automated OppNet / MeshPay entry points | [`examples/oppnet.py`](examples/oppnet.py), [`examples/meshpay.py`](examples/meshpay.py), [`examples/meshpay_benchmark.py`](examples/meshpay_benchmark.py) |
| **[`docs/`](docs/)**, **[`figures/`](figures/)**, **[`tests/`](tests/)** | Evaluation analysis, generated PDF/PNG plots, and unit/regression suite | [`docs/BTVN_FIGURES_REVIEW_AND_ANALYSIS.md`](docs/BTVN_FIGURES_REVIEW_AND_ANALYSIS.md), [`figures/btvn_liveness/`](figures/btvn_liveness/), [`tests/`](tests/) |

---

## 3. Quick Setup

**Prerequisites:** Ubuntu 20.04+ (Linux namespaces), Python 3.10+, root (`sudo`) for Mininet-WiFi runs, and [Mininet-WiFi](https://github.com/intrig-unicamp/mininet-wifi) with `wmediumd`.

```bash
git clone https://github.com/HuyPHD2024-2027/meshpay.git
cd meshpay
export PYTHONPATH=$PWD
```

Verify the environment without root using the unit test suite:

```bash
PYTHONPATH=. pytest tests/ -q
```

---

## 4. Running Experiments & Generating Figures

### Step 1 (Optional): Quick Interactive Demo

Try OppNet bundle forwarding or MeshPay offline payments manually in the Mininet-WiFi CLI:

```bash
# Generic OppNet (epidemic routing)
sudo PYTHONPATH=. python3 examples/oppnet.py --routing epidemic --medium adhoc --stations 4

# Interactive MeshPay (Spray-and-Wait)
sudo PYTHONPATH=. python3 examples/meshpay.py \
  --routing spray-and-wait --medium adhoc \
  --clients 3 --authorities 4 --accounts-per-station 5 --no-mobility
```

Inside the MeshPay CLI, run `pay sta1 sta3 10`, `vpay sta1/u00001 sta3/u00001 10`, `balance`, `payments`, or `dtnlog`.

### Step 2: Run a Custom Single Liveness Emulation

Use [`examples/meshpay_benchmark.py`](examples/meshpay_benchmark.py) to sweep any of the five liveness parameters:

| Liveness Axis | Key CLI Flags | Example Values |
| :--- | :--- | :--- |
| **Transaction rate** | `--payment-rate`, `--duration`, `--settle-time` | `0.1`, `0.25`, `0.5` tx/s |
| **Mobility** | `--min-velocity`, `--max-velocity`, `--mobility-profile`, `--no-mobility` | `0.5`–`12.0` m/s, `uniform`, `mixed_bimodal`, `static_auth_mobile_client`, `fast_auth_slow_client` |
| **Node density** | `--clients`, `--authorities`, `--area-width`, `--area-height`, `--node-range` | `10`–`40` clients, `4`–`16` authorities, `200x160` m, `30` m range |
| **Capacity** | `--max-store-bundles`, `--max-store-bytes`, `--max-bundles-per-exchange`, `--max-bytes-per-exchange` | Store `8`–`64` (`0` = unbounded); `1`–`32` bundles/contact |
| **Byzantine nodes** | `--attack relay --relay-policy ... --relay-targets ...`, `--byzantine-config` | `drop_all`, `drop_transfer_order`, `drop_signed_transfer_order`, `delay`, or JSON authority/user plan |

Example single run with observational protocol tracing (`--trace`):

```bash
sudo PYTHONPATH=. python3 examples/meshpay_benchmark.py \
  --routing spray-and-wait --medium adhoc \
  --clients 20 --authorities 8 --payment-rate 0.25 \
  --duration 180 --settle-time 120 \
  --area-width 200 --area-height 160 --node-range 30 \
  --min-velocity 3.0 --max-velocity 5.0 \
  --max-store-bundles 32 --max-bundles-per-exchange 4 \
  --seed 20 --trace --no-clean \
  --log-dir results/custom_run_seed20
```

### Step 3: Run the Full Multi-Seed Liveness Suite (`M`, `C`, `B`, `X`, `S`)

[`experiments/run_btvn_liveness_suite.py`](experiments/run_btvn_liveness_suite.py) automates all paired controls, Byzantine placement selection, resource guards, and per-run metric extraction (`btvn_metrics.json`) with automatic skip/resume for passing runs.

| Campaign | Focus | Swept Parameters |
| :--- | :--- | :--- |
| **`M`** | Mobility regimes | Static compact/sparse, Low (`0.5–2`), Medium (`3–5`), High (`8–12 m/s`), `mixed_bimodal`, `static_auth_mobile_client`, `fast_auth_slow_client` |
| **`C`** | Finite capacity | Relay store (`8..64`, unbounded), contact budget (`1..32` bundles/exchange), offered load (`0.1`, `0.25`, `0.5` tx/s) × mobility |
| **`B`** | Byzantine faults | `2/4/6` top-centrality vs. random relays; selective drop/delay; `1..3` silent/invalid/delayed authorities; joint faults |
| **`X`** | 3-way interaction | Mobility × tight capacity (`store=16`, `bw=2–4`) × targeted relays (`fast_mules`, `slow_nodes`, flooding clients, joint faults) |
| **`S`** | Node scalability | Client density (`10..40` in `200x160` m), authority committee scaling (`4..16`), constant-density scaling (`14..56` nodes) |

1. **Preview the planned runs (no root required):**
   ```bash
   PYTHONPATH=. python3 experiments/run_btvn_liveness_suite.py --dry-run --campaign all --seeds 20
   ```
2. **Execute one campaign (e.g., `M`) or the full suite across seeds:**
   ```bash
   sudo PYTHONPATH=. python3 experiments/run_btvn_liveness_suite.py --campaign M --seeds 20 21 22
   # Or run all campaigns (M, C, B, X, S):
   sudo PYTHONPATH=. python3 experiments/run_btvn_liveness_suite.py --campaign all --seeds 20 21 22
   ```
   To run specific cases only, add `--cases m_medium b_relay_top_4`. Outputs are saved under `results/btvn_suite/<campaign>/<case_id>_seed<seed>/`.

### Step 4: Generate Publication Figures & CSV Tables

Run the standalone plotting script on completed `results/btvn_suite/` runs:

```bash
PYTHONPATH=. python3 scripts/plot_btvn_liveness_line_figures.py \
  --suite-root results/btvn_suite \
  --output-dir figures/btvn_liveness
```

This exports PDF, 300-DPI PNG, and summary CSV files for `L1a`–`L6`. See [`scripts/README.md`](scripts/README.md) for the full figure catalog and [`docs/BTVN_FIGURES_REVIEW_AND_ANALYSIS.md`](docs/BTVN_FIGURES_REVIEW_AND_ANALYSIS.md) for metric interpretation.

---

## 5. Extending This Repository

* **New DTN routing policy:** Subclass `DTNRouter` in [`dtn/`](dtn/) (following [`dtn/epidemic.py`](dtn/epidemic.py)) and register it in `ROUTER_FILES` in [`meshpay/benchmark/payment_config.py`](meshpay/benchmark/payment_config.py).
* **New parameter sweep:** Append a `BtvnCaseSpec` entry in `build_campaign_specs()` inside [`experiments/run_btvn_liveness_suite.py`](experiments/run_btvn_liveness_suite.py).
* **New Byzantine or relay behavior:** Extend [`meshpay/offline/byzantine_nodes/`](meshpay/offline/byzantine_nodes/) or [`attacks/relay_policy.py`](attacks/relay_policy.py).
* **Wi-Fi 6 airtime calibration:** Benchmark and compare 802.11ax exchange times against the analytical model in [`analysis/wifi6_airtime.py`](analysis/wifi6_airtime.py) using [`scripts/calibrate_wifi6_exchange.py`](scripts/calibrate_wifi6_exchange.py).

---

## 6. Cleanup & Citation

Clean lingering Mininet-WiFi interfaces or DTN daemons between interrupted runs:

```bash
sudo mn -c
sudo pkill -f "dtn/(epidemic|spray_and_wait|prophet)\.py" || true
```

If you build upon this repository, please cite:

```bibtex
@inproceedings{do2026meshpay,
  title={MeshPay: Resilient Offline Payment with Wireless Mesh Network},
  author={Do, Quang Huy and Tucci-Piergiovanni, Sara and Agyemang, Justice Owusu and Souihi, Sami},
  booktitle={2026 IEEE Wireless Communications and Networking Conference (WCNC)},
  pages={1--6},
  year={2026},
  organization={IEEE}
}
```

**License:** Apache License 2.0 — see [`LICENSE`](LICENSE).
