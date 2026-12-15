"""Existing benchmark node, radio and mobility construction without policy changes."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any
from mininet.log import info
from mn_wifi.link import adhoc, mesh, wmediumd
from mn_wifi.wmediumdConnector import interference
from mn_wifi.propagationModels import GetPowerGivenRange
from mn_wifi.net import Mininet_wifi
from meshpay.experiments.benchmark.payment_config import MeshPayBenchmarkConfig
from meshpay.network.wifi6.emulator import (
    apply_wifi6_station_calibration,
    verify_adhoc_ibss_joined,
    wmediumd_wifi6_env,
)
from meshpay.payments.nodes.client import Client
from meshpay.payments.nodes.authority import Authority
from meshpay.payments.byzantine_nodes import ByzantineClient, ByzantineAuthority
from meshpay.payments.virtual_accounts import make_account_id

STATIC_TOPOLOGIES = ("line", "redundant_diamond", "redundant_diamond_close",
                     "bridge", "sparse", "compact_grid_24", "compact_grid_25", "compact_grid_28",
                     "bridge_28", "redundant_bridge_28", "range_boundary", "c1_bridge_5")
# Users that must exist for a preset's fixed user coordinates (None = any).
STATIC_TOPOLOGY_CLIENTS = {"line": None, "redundant_diamond": 3, "redundant_diamond_close": 3,
                           "bridge": 3, "sparse": None, "compact_grid_24": 16, "compact_grid_25": 21,
                           "compact_grid_28": 20, "bridge_28": 20,
                           "redundant_bridge_28": 20, "range_boundary": 3,
                           "c1_bridge_5": 2}


def _scale28_cluster_position(index: int, *, redundant: bool) -> tuple[float, float]:
    """Place non-relay users in the payer-side cluster without an authority bypass."""
    first = 4 if redundant else 3
    sites = [(x, y) for y in (70, 85, 100, 115, 130)
             for x in (10, 20, 30, 40, 50)
             if (x, y) not in {(10, 100), (50, 100)}]
    return sites[index - first]


def static_position(index: int, topology: str) -> tuple[float, float]:
    """Deterministic static coordinates; geometry is a hypothesis, not contact proof.

    Index is the 1-based station index (users first, then authorities).
    """
    if topology == "compact_grid_24":
        if not 1 <= index <= 24:
            raise ValueError("compact_grid_24 requires exactly 24 stations")
        # Six columns by four rows, 5 m apart; diameter is sqrt(25²+15²) m.
        return 12 + 5 * ((index - 1) % 6), 12 + 5 * ((index - 1) // 6)
    if topology == "compact_grid_25":
        if not 1 <= index <= 25:
            raise ValueError("compact_grid_25 requires exactly 25 stations")
        # Five rows of five stations in a 120 x 120 m deployment. The 24 m
        # spacing is geometric only; directed radio reachability is measured.
        return 12 + 24 * ((index - 1) % 5), 12 + 24 * ((index - 1) // 5)
    if topology == "compact_grid_28":
        if not 1 <= index <= 28:
            raise ValueError("compact_grid_28 requires exactly 28 stations")
        return 12 + 24 * ((index - 1) % 7), 12 + 24 * ((index - 1) // 7)
    if topology in {"bridge_28", "redundant_bridge_28"}:
        if not 1 <= index <= 28:
            raise ValueError(f"{topology} requires exactly 28 stations")
        redundant = topology == "redundant_bridge_28"
        if index == 1:
            return 10, 100
        if index == 2:
            return (95, 90) if redundant else (95, 100)
        if redundant and index == 3:
            return 95, 110
        if index <= 20:
            return _scale28_cluster_position(index, redundant=redundant)
        authorities = ((45, 85), (45, 100), (45, 115), (50, 100),
                       (150, 85), (150, 100), (150, 115), (160, 100))
        return authorities[index - 21]
    if topology == "range_boundary":
        # Keep the 30 m payment chain; sta3 tests the 34 m diagonal from sta2.
        fixed = {1: (10, 10), 2: (40, 10), 3: (10, 26)}
        return fixed.get(index, (70 + (index - 4) * 30, 10))
    if topology == "c1_bridge_5":
        if not 1 <= index <= 5:
            raise ValueError("c1_bridge_5 requires exactly five stations")
        # Every intended hop is within the configured 30 m radio range;
        # payer-authority pairs remain more than 30 m apart.
        return ((10, 100), (35, 100), (58, 88), (58, 100), (58, 112))[index - 1]
    if topology == "redundant_diamond":
        # Two user branches sta1-sta2-auth1 and sta1-sta3-auth1.
        branch = {1: (10, 100), 2: (70, 70), 3: (70, 130)}
        return branch.get(index, (130 + (index - 4) * 20, 100))
    if topology == "redundant_diamond_close":
        # Candidate for the 30 m requested-range study. Both branches are
        # about 56 m per hop; directed probes must verify actual service.
        branch = {1: (10, 100), 2: (65, 90), 3: (65, 110)}
        return branch.get(index, (120 + (index - 4) * 5, 100))
    if topology == "bridge":
        # sta2 is the only intended user path from sta1 to the committee;
        # sta3 is an off-path user beside the authorities so that random and
        # strategic placement can differ.
        fixed = {1: (10, 100), 2: (70, 100), 3: (160, 50)}
        return fixed.get(index, (130 + (index - 4) * 20, 100))
    if topology == "sparse":
        return 10 + ((index - 1) * 60), 10
    return 10 + ((index - 1) * 30), 10


def station_params(
    index: int,
    ip: str,
    config: MeshPayBenchmarkConfig,
) -> dict:
    params: dict[str, Any] = {
        "ip": ip,
        "range": config.node_range,
    }
    wifi_mode = getattr(config, "wifi_mode", "g")
    if wifi_mode != "g":
        params["mode"] = wifi_mode
        params["channel"] = getattr(config, "channel", 5)

    if config.no_mobility:
        # Existing line remains the default. Other presets add a second
        # pre-attack user route, a single user bridge, or wider spacing;
        # actual directed transfers must be measured.
        x, y = static_position(index, getattr(config, "static_topology", "line"))
        params["position"] = f"{x:.2f},{y:.2f},0"
    else:
        profile = getattr(config, "mobility_profile", "uniform")
        if profile == "mixed_bimodal":
            min_v, max_v = (0.5, 2.0) if index % 2 == 1 else (8.0, 12.0)
        elif profile == "static_auth_mobile_client":
            min_v, max_v = (
                (config.min_velocity, config.max_velocity)
                if index <= config.clients
                else (0.1, 0.2)
            )
        elif profile == "fast_auth_slow_client":
            min_v, max_v = (
                (0.5, 2.0)
                if index <= config.clients
                else (8.0, 12.0)
            )
        else:
            min_v, max_v = config.min_velocity, config.max_velocity
        params.update(
            {
                "min_x": 0,
                "max_x": config.area_width,
                "min_y": 0,
                "max_y": config.area_height,
                "min_v": min_v,
                "max_v": max_v,
            }
        )

    return params

def build_initial_balances(
    client_names: list[str],
    accounts_per_station: int,
    initial_balance: int,
    include_physical_accounts: bool = True,
) -> dict[str, int]:
    balances: dict[str, int] = {}

    for client_name in client_names:
        if include_physical_accounts:
            balances[client_name] = initial_balance

        for index in range(1, accounts_per_station + 1):
            account_id = make_account_id(client_name, index)
            balances[account_id] = initial_balance

    return balances

def create_meshpay_nodes(
    net: Mininet_wifi,
    config: MeshPayBenchmarkConfig,
    byzantine_metadata: dict[str, Any],
):
    clients = []
    authorities = []

    client_names = [
        f"sta{i}"
        for i in range(1, config.clients + 1)
    ]

    authority_names = [
        f"auth{i}"
        for i in range(1, config.authorities + 1)
    ]

    initial_balances = build_initial_balances(
        client_names=client_names,
        accounts_per_station=config.accounts_per_station,
        initial_balance=config.initial_balance,
    )

    index = 1
    byzantine_clients = set(byzantine_metadata["users"]["byzantine"])
    byzantine_authorities = set(byzantine_metadata["authorities"]["byzantine"])

    for client_name in client_names:
        ip = f"10.0.0.{index}/24"
        params = station_params(index, ip, config)

        client_class = ByzantineClient if client_name in byzantine_clients else Client
        client_options = {}
        if client_name in byzantine_clients:
            client_options["byzantine_profile"] = byzantine_metadata["users"]["profile"]
            client_options["byzantine_seed"] = byzantine_metadata["users"]["actors"][client_name]["seed"]

        client = net.addStation(
            client_name,
            cls=client_class,
            committee=authority_names,
            initial_balance=config.initial_balance,
            accounts_per_station=config.accounts_per_station,
            weight_state_path=config.log_dir / "weighted_quorum_state.json",
            weight_epoch_size=config.weight_epoch_size,
            max_voting_power_share=config.max_voting_power_share,
            **client_options,
            **params,
        )

        clients.append(client)
        index += 1

    for authority_name in authority_names:
        ip = f"10.0.0.{index}/24"
        params = station_params(index, ip, config)

        authority_class = ByzantineAuthority if authority_name in byzantine_authorities else Authority
        authority_options = {}
        if authority_name in byzantine_authorities:
            authority_options["byzantine_profile"] = byzantine_metadata["authorities"]["profile"]
            authority_options["byzantine_seed"] = byzantine_metadata["authorities"]["actors"][authority_name]["seed"]

        authority = net.addStation(
            authority_name,
            cls=authority_class,
            committee=authority_names,
            initial_balances=initial_balances,
            port=8000 + index,
            weight_state_path=config.log_dir / "weighted_quorum_state.json",
            weight_epoch_size=config.weight_epoch_size,
            max_voting_power_share=config.max_voting_power_share,
            **authority_options,
            **params,
        )

        authorities.append(authority)
        index += 1

    return clients, authorities

def _effective_link_txpower(node, wifi_mode: str, radio_model_version: int = 1) -> int | None:
    """Return effective txpower for non-legacy Wi-Fi modes, compensating 5 GHz free-space loss."""
    if wifi_mode == "g":
        return None
    wintfs = getattr(node, "wintfs", None)
    raw = getattr(wintfs.get(0), "txpower", None) if isinstance(wintfs, dict) else None
    if not raw:
        return None
    txp = int(raw)
    # GetPowerGivenRange solves for 0 dB SNR and clamps both 2.4 GHz g (-9.1 dBm)
    # and 5.18 GHz ax5 (-2.6 dBm) to 1 dBm; +6 dB (7 dBm) preserves 24-30 m link margin
    # under v1 rate fallback (BPSK 1/2), while v2 pinned HE MCS 7 needs >= 22.5 dB SINR
    # at 30 m (20 dBm -> 22.58 dB SNR at 30.0 m).
    if wifi_mode == "ax5" and txp == 1:
        return 20 if radio_model_version == 2 else 7
    return txp


def add_wireless_links(
    net: Mininet_wifi,
    nodes,
    medium: str,
    wifi_mode: str = "g",
    channel: int = 5,
    bw_mhz: int = 20,
    radio_model_version: int = 1,
) -> None:
    ht_cap = "HT40+" if (wifi_mode == "g" or bw_mhz >= 40) else "HT20"
    for node in nodes:
        intf = f"{node.name}-wlan0"
        eff_txp = _effective_link_txpower(node, wifi_mode, radio_model_version=radio_model_version)

        if medium == "adhoc":
            adhoc_kwargs: dict[str, Any] = {
                "cls": adhoc,
                "intf": intf,
                "ssid": "meshpayOfflineBench",
                "mode": wifi_mode,
                "channel": channel,
                "ht_cap": ht_cap,
            }
            if eff_txp is not None:
                adhoc_kwargs["txpower"] = eff_txp
            net.addLink(node, **adhoc_kwargs)

        elif medium == "mesh":
            mesh_kwargs: dict[str, Any] = {
                "cls": mesh,
                "intf": intf,
                "ssid": "meshpayOfflineBenchMesh",
                "mode": wifi_mode,
                "channel": channel,
                "ht_cap": ht_cap,
            }
            if eff_txp is not None:
                mesh_kwargs["txpower"] = eff_txp
            net.addLink(node, **mesh_kwargs)

def configure_mobility(
    net: Mininet_wifi,
    config: MeshPayBenchmarkConfig,
) -> None:
    if config.no_mobility:
        info("*** Mobility disabled\n")
        return

    info("*** Configuring Mininet-WiFi mobility model: RandomDirection\n")

    net.setMobilityModel(
        time=config.mobility_start,
        model="RandomDirection",
        max_x=config.area_width,
        max_y=config.area_height,
        seed=config.seed,
    )


def create_wireless_network(config: MeshPayBenchmarkConfig, byzantine_metadata: dict):
    # Inverse log-normal shadowing previously drew from unseeded global RNG,
    # so the same requested range could yield different kernel transmit power.
    GetPowerGivenRange.shadowing_seed = config.seed
    net = Mininet_wifi(link=wmediumd, wmediumd_mode=interference)

    info("*** Creating MeshPay benchmark clients and authorities\n")
    clients, authorities = create_meshpay_nodes(net, config, byzantine_metadata)
    nodes = clients + authorities

    info("*** Configuring propagation model\n")
    net.setPropagationModel(model="logNormalShadowing", exp=config.propagation_exp, variance=2.0)

    wifi_mode = getattr(config, "wifi_mode", "g")
    channel = getattr(config, "channel", 5)
    bw_mhz = getattr(config, "bw_mhz", 20)
    log_dir = getattr(config, "log_dir", None)
    stats_file = (Path(log_dir) / "wmediumd_stats.json") if log_dir else None
    # Resolve from serialized configuration, never silently inherit a v2 model.
    radio_version = getattr(config, "radio_model_version", 1)
    os.environ["WMEDIUMD_CONTENTION_VERSION"] = str(radio_version)
    if radio_version == 2:
        os.environ.pop("WMEDIUMD_CALIBRATION_HIDDEN_RECEIVER", None)
        version = subprocess.check_output(["wmediumd", "-V"], text=True)
        if "+contention-v2" not in version:
            raise RuntimeError("install contention-v2 wmediumd before running this configuration")
        if not log_dir:
            raise ValueError("radio v2 requires a run log directory")
        os.environ["WMEDIUMD_CONTENTION_SEED"] = str(config.seed or 1)
        os.environ["WMEDIUMD_AGGREGATE_LIMIT"] = str(config.radio_aggregate_limit)
        os.environ["WMEDIUMD_RADIO_TRACE"] = str(Path(log_dir) / "radio_v2.jsonl.gz")
        os.environ["MESHPAY_RADIO_SIDECAR_DIR"] = str(Path(log_dir) / "radio_sidecars")
    else:
        for name in ("WMEDIUMD_RADIO_TRACE", "MESHPAY_RADIO_SIDECAR_DIR"):
            os.environ.pop(name, None)
    trace_file_env = os.environ.get("WMEDIUMD_TRACE_FILE")
    trace_file = Path(trace_file_env) if trace_file_env else None

    with wmediumd_wifi6_env(wifi_mode, bw_mhz=bw_mhz, trace_file=trace_file, stats_file=stats_file):
        if radio_version == 2:
            # Capture the effective bandwidth/MCS environment, not only the
            # requested configuration before the context manager sets it.
            from meshpay.experiments.common.provenance import capture
            capture(log_dir, config.to_dict())
        info("*** Configuring nodes\n")
        net.configureNodes()

        info(
            f"*** Configuring wireless medium={config.medium}, "
            f"mode={wifi_mode}, channel={channel}, bw={bw_mhz}MHz\n"
        )
        if wifi_mode == "g" and channel == 5:
            add_wireless_links(net, nodes, config.medium)
        else:
            add_wireless_links(
                net,
                nodes,
                config.medium,
                wifi_mode=wifi_mode,
                channel=channel,
                bw_mhz=bw_mhz,
                radio_model_version=radio_version,
            )

        if config.plot:
            net.plotGraph(
                max_x=int(config.area_width + 20),
                max_y=int(config.area_height + 20),
            )

        configure_mobility(net, config)

        info("*** Building network\n")
        net.build()
    try:
        if config.medium == "adhoc":
            verify_adhoc_ibss_joined(nodes, timeout_s=15.0)
        if wifi_mode != "g":
            apply_wifi6_station_calibration(
                nodes,
                wifi_mode=wifi_mode,
                channel=channel,
                bw_mhz=bw_mhz,
            )
    except Exception:
        net.stop()
        raise
    return net, clients, authorities
