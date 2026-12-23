#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict

from meshpay.experiments.benchmark.actor_clock import actor_clock, phase_at
from meshpay.paths import ROOT as ROOT_DIR

if str(ROOT_DIR) in sys.path:
    sys.path.remove(str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR))

examples_dir = str(ROOT_DIR / "examples")
if examples_dir in sys.path:
    sys.path.remove(examples_dir)


from mininet.log import info, setLogLevel
from mn_wifi.link import adhoc, mesh, wmediumd
from mn_wifi.net import Mininet_wifi
from mn_wifi.wmediumdConnector import interference

from meshpay.attacks.controller import BenchmarkAttack
from meshpay.attacks.actor_targeting import (
    actor_catalog,
    classify_names,
    composition_of,
    select_actor_targets,
)
from meshpay.attacks.authority_isolation import select_isolated_authorities
from meshpay.attacks.targeted_load import required_accounts_per_station_for_targeted_load
from meshpay.experiments.benchmark.payment_metrics import collect_payment_metrics
from meshpay.experiments.benchmark.network_metrics import collect_network_metrics
from meshpay.experiments.benchmark.report import write_reports
from meshpay.cli.meshpay_cli import MeshPayRuntime
from meshpay.payments.nodes.authority import Authority
from meshpay.payments.nodes.client import Client
from meshpay.payments.byzantine_nodes import (
    ByzantineAuthority,
    ByzantineClient,
    load_byzantine_plan,
)
from meshpay.payments.virtual_accounts import make_account_id
from meshpay.payments.weighted_quorum import WeightRegistry
from meshpay.dtn import config as dtn_config

from meshpay.experiments.benchmark.payment_config import (
    MeshPayBenchmarkConfig,
    ROUTER_FILES,
    VALID_WIFI_MODES,
    default_channel_for_wifi_mode,
)
from meshpay.experiments.benchmark.scenarios import (
    STATIC_TOPOLOGIES,
    station_params, build_initial_balances, create_meshpay_nodes,
    add_wireless_links, configure_mobility, create_wireless_network,
)
from meshpay.experiments.benchmark.collectors import NetworkStatsCollector, RawNetworkStatsCollector

DEFAULT_LOG_DIR = ROOT_DIR / "results" / "benchmarks" / "meshpay_offline"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Automatic MeshPay offline payment benchmark"
    )

    parser.add_argument(
        "--routing",
        required=True,
        choices=sorted(ROUTER_FILES),
        help="DTN routing protocol.",
    )

    parser.add_argument(
        "--medium",
        default="adhoc",
        choices=["adhoc", "mesh"],
        help="Wireless medium.",
    )

    parser.add_argument(
        "--wifi-mode",
        choices=list(VALID_WIFI_MODES),
        default="g",
        help="IEEE 802.11 PHY mode (default: g; use ax5 for 5 GHz Wi-Fi 6).",
    )

    parser.add_argument(
        "--channel",
        type=int,
        default=None,
        help="Wireless channel number (default: 5 for g/ax2, 36 for ax5, 21 for ax).",
    )

    parser.add_argument(
        "--bw-mhz",
        type=int,
        choices=[20, 40, 80],
        default=20,
        help="Channel width in MHz for Wi-Fi 6 calibration (default: 20).",
    )

    parser.add_argument("--radio-model-version", type=int, choices=[1, 2], default=1,
                        help="Opt-in custom HE-SU discrete contention scheduler (v2).")
    parser.add_argument("--radio-aggregate-limit", type=int, default=16)

    parser.add_argument(
        "--clients",
        type=int,
        default=5,
        help="Number of client nodes.",
    )

    parser.add_argument(
        "--authorities",
        type=int,
        default=4,
        help="Number of authority nodes.",
    )

    parser.add_argument(
        "--payment-rate",
        type=float,
        default=1.0,
        help="Maximum payment submission rate in payments per second.",
    )

    parser.add_argument(
        "--accounts-per-station",
        type=int,
        default=None,
        help="Virtual accounts per physical client. Default: enough accounts for the requested traffic.",
    )

    parser.add_argument(
        "--amount",
        type=int,
        default=1,
        help="Amount per payment.",
    )

    parser.add_argument(
        "--initial-balance",
        type=int,
        default=10000,
        help="Initial balance for every virtual account.",
    )

    parser.add_argument(
        "--duration",
        type=float,
        default=60.0,
        help="Total measurement duration in seconds.",
    )

    parser.add_argument(
        "--warmup",
        type=float,
        default=5.0,
        help="Seconds to wait after starting DTN daemons before submitting payments.",
    )

    parser.add_argument(
        "--settle-time",
        type=float,
        default=60.0,
        help="Drain-only seconds after traffic stops before metrics are collected.",
    )

    parser.add_argument(
        "--max-submit-workers",
        type=int,
        default=0,
        help=(
            "Maximum concurrent payment-submission workers. "
            "0 means min(--clients, 8)."
        ),
    )

    parser.add_argument(
        "--seed",
        type=int,
        default=20,
        help="Random seed.",
    )

    parser.add_argument(
        "--log-dir",
        default=str(DEFAULT_LOG_DIR),
        help="Benchmark log directory.",
    )

    parser.add_argument(
        "--keep-debug-logs",
        action="store_true",
        help="Keep daemon logs and all bundle/delivered logs (default: False/clean up to save storage).",
    )

    parser.add_argument(
        "--no-clean",
        action="store_true",
        help="Do not delete the previous log directory before this run.",
    )

    parser.add_argument(
        "--node-range",
        type=float,
        default=40.0,
        help="Wireless range for each node.",
    )

    parser.add_argument(
        "--no-mobility",
        action="store_true",
        help="Disable mobility.",
    )
    parser.add_argument("--area-width", type=float, default=200.0)
    parser.add_argument("--area-height", type=float, default=200.0)
    parser.add_argument("--min-velocity", type=float, default=0.5)
    parser.add_argument("--max-velocity", type=float, default=2.0)
    parser.add_argument("--mobility-start", type=float, default=1.0)

    parser.add_argument(
        "--plot",
        action="store_true",
        help="Show Mininet-WiFi graph.",
    )

    parser.add_argument(
        "--network-sample-interval",
        type=float,
        default=1.0,
        help="Sample interval in seconds for Linux interface counter collection.",
    )

    parser.add_argument(
        "--attack",
        default="none",
        choices=["none", "packetloss", "load", "packetloss-load", "authority-isolation", "relay"],
        help="Attack mode to run during the benchmark.",
    )

    parser.add_argument(
        "--attack-loss-probability",
        type=float,
        default=0.1,
        help="Random packet-loss probability for packetloss meshpay.attacks.",
    )

    parser.add_argument(
        "--attack-tpre",
        type=float,
        default=60.0,
        help="Seconds before attack starts, relative to payment traffic start.",
    )

    parser.add_argument(
        "--attack-tatk",
        type=float,
        default=180.0,
        help="Seconds to keep the attack active.",
    )

    parser.add_argument(
        "--attack-tpost",
        type=float,
        default=60.0,
        help="Seconds to observe after attack stops.",
    )

    parser.add_argument(
        "--attack-target-count",
        default="auto",
        help="Number of random nodes to attack, all nodes with 'all', or all nodes with 'auto'.",
    )
    parser.add_argument(
        "--target-composition",
        choices=["honest", "byzantine", "mixed"],
        default="honest",
        help="Actor class targeted by the network attack.",
    )
    parser.add_argument(
        "--target-role",
        choices=["user", "authority", "both"],
        default="both",
        help="Actor role eligible for packet-loss targeting.",
    )

    parser.add_argument(
        "--attack-load-rate",
        type=float,
        default=0.0,
        help="Targeted MeshPay payment submissions per second during load meshpay.attacks. 0 means use payment rate.",
    )
    parser.add_argument(
        "--load-source-composition",
        choices=["honest", "byzantine", "mixed"],
        default=None,
        help="Load-source class; defaults to --target-composition.",
    )
    parser.add_argument(
        "--load-destination-composition",
        choices=["honest", "byzantine", "mixed"],
        default=None,
        help="Destination-authority class; defaults to --target-composition.",
    )
    parser.add_argument(
        "--load-destination-count",
        default="all",
        help="Number of destination authorities for targeted load.",
    )
    parser.add_argument(
        "--load-destination-targets",
        default=None,
        help="Optional comma-separated authority node names to target with synthetic load.",
    )
    parser.add_argument(
        "--isolation-mode", choices=["cut", "loss", "range"], default="cut",
        help="Authority-isolation network mechanism.",
    )
    parser.add_argument(
        "--isolation-reachable-power", type=float, default=1.0,
        help="Requested reachable authority voting-power fraction.",
    )
    parser.add_argument(
        "--isolation-loss-probability", type=float, default=0.75,
        help="Loss probability for authority-isolation loss mode.",
    )
    parser.add_argument(
        "--isolation-targets", default=None,
        help="Optional comma-separated authority or relay node names to isolate exactly.",
    )
    parser.add_argument(
        "--weight-epoch-size",
        type=int,
        default=100,
        help="Finalized confirmations per weighted-voting epoch.",
    )
    parser.add_argument(
        "--max-voting-power-share",
        type=float,
        default=0.30,
        help="Maximum normalized authority voting share.",
    )
    parser.add_argument(
        "--byzantine-config",
        default=None,
        help=(
            "Optional JSON file defining Byzantine user/authority selection and profiles. "
            "Omit for an all-honest run."
        ),
    )
    parser.add_argument("--run-fingerprint", default=None, help=argparse.SUPPRESS)

    parser.add_argument("--trace", action="store_true", help="Write explicit observational protocol/transport traces.")
    parser.add_argument("--relay-through-settle", action="store_true",
                        help="Apply a full-duration relay policy before submissions until settlement ends.")
    parser.add_argument("--relay-policy", choices=["honest", "drop_all", "drop_transfer_order", "drop_signed_transfer_order", "probabilistic_drop", "delay"], default="honest")
    parser.add_argument("--relay-probability", type=float, default=0.0)
    parser.add_argument("--relay-delay-s", type=float, default=0.0)
    parser.add_argument("--relay-targets", default=None, help="Comma-separated user station targets for relay attacks or the matched packet-loss control.")
    parser.add_argument("--static-topology", choices=STATIC_TOPOLOGIES, default="line")
    parser.add_argument("--propagation-exp", type=float, default=3.2,
                        help="Log-normal path-loss exponent; default 3.2. Calibrate against observed one-hop transfers.")
    parser.add_argument("--max-bundles-per-exchange", type=int, default=dtn_config.DEFAULT_MAX_BUNDLES_PER_EXCHANGE)
    parser.add_argument("--max-bytes-per-exchange", type=int, default=dtn_config.DEFAULT_MAX_BYTES_PER_EXCHANGE)
    parser.add_argument("--continuous-contact", action=argparse.BooleanOptionalAction, default=True,
                        help="Drain successive acknowledged batches over a persistent TCP session (default: enabled).")
    parser.add_argument("--legacy-vaccine-pruning", action=argparse.BooleanOptionalAction, default=None,
                        help="Prune by unverified confirmation metadata (default: enabled only for trusted no-attack benchmarks).")
    parser.add_argument("--max-store-bundles", type=int, default=0)
    parser.add_argument("--max-store-bytes", type=int, default=0)
    parser.add_argument(
        "--quorum-policy",
        choices=["off", "deadline_only", "unauth_vaccine", "merge", "merge_prune", "full"],
        default="off",
        help="Optional QAE quorum-aware forwarding and buffer policy.",
    )
    parser.add_argument("--quorum-deadline", type=float, default=60.0)
    parser.add_argument("--bundle-ttl", type=float, default=900.0,
                        help="Application-chosen BPv7 bundle lifetime in seconds.")
    parser.add_argument(
        "--mobility-profile",
        choices=["uniform", "mixed_bimodal", "static_auth_mobile_client", "fast_auth_slow_client"],
        default="uniform",
    )
    return parser.parse_args()


def build_config(args: argparse.Namespace) -> MeshPayBenchmarkConfig:
    if args.attack != "none":
        traffic_duration = min(args.duration, args.attack_tpre + args.attack_tatk + args.attack_tpost)
    else:
        traffic_duration = args.duration

    import math
    target_payments = math.ceil(args.payment_rate * traffic_duration)
    if args.accounts_per_station is None:
        accounts_per_station = max(100, math.ceil(target_payments / args.clients))
        if args.attack in {"load", "packetloss-load"}:
            attack_rate = args.attack_load_rate if args.attack_load_rate > 0 else args.payment_rate
            accounts_per_station = required_accounts_per_station_for_targeted_load(
                clients=args.clients,
                authorities=args.authorities,
                attack_rate=attack_rate,
                attack_duration=args.attack_tatk,
                target_count=args.attack_target_count,
                seed=args.seed,
                baseline_accounts_per_station=accounts_per_station,
            )
    else:
        accounts_per_station = int(args.accounts_per_station)

    config = MeshPayBenchmarkConfig(
        routing=args.routing,
        medium=args.medium,
        clients=args.clients,
        authorities=args.authorities,
        accounts_per_station=accounts_per_station,
        payment_rate=args.payment_rate,
        amount=args.amount,
        initial_balance=args.initial_balance,
        duration=args.duration,
        warmup=args.warmup,
        settle_time=args.settle_time,
        max_submit_workers=(
            int(args.max_submit_workers)
            if int(args.max_submit_workers) > 0
            else min(args.clients, 8)
        ),
        seed=args.seed,
        log_dir=Path(args.log_dir),
        clean=not args.no_clean,
        node_range=args.node_range,
        area_width=args.area_width,
        area_height=args.area_height,
        min_velocity=args.min_velocity,
        max_velocity=args.max_velocity,
        mobility_start=args.mobility_start,
        no_mobility=args.no_mobility,
        plot=args.plot,
        network_sample_interval=args.network_sample_interval,
        attack=args.attack,
        attack_loss_probability=args.attack_loss_probability,
        attack_tpre=args.attack_tpre,
        attack_tatk=args.attack_tatk,
        attack_tpost=args.attack_tpost,
        attack_target_count=args.attack_target_count,
        target_composition=args.target_composition,
        target_role=args.target_role,
        attack_load_rate=args.attack_load_rate,
        load_source_composition=(args.load_source_composition or args.target_composition),
        load_destination_composition=(args.load_destination_composition or args.target_composition),
        load_destination_count=args.load_destination_count,
        load_destination_targets=(
            tuple(name.strip() for name in args.load_destination_targets.split(",") if name.strip())
            if args.load_destination_targets is not None else None
        ),
        isolation_mode=args.isolation_mode,
        isolation_reachable_power=args.isolation_reachable_power,
        isolation_loss_probability=args.isolation_loss_probability,
        isolation_targets=(
            tuple(name.strip() for name in args.isolation_targets.split(",") if name.strip())
            if args.isolation_targets is not None else None
        ),
        keep_debug_logs=args.keep_debug_logs,
        weight_epoch_size=args.weight_epoch_size,
        max_voting_power_share=args.max_voting_power_share,
        byzantine_config=(Path(args.byzantine_config) if args.byzantine_config else None),
        run_fingerprint=args.run_fingerprint,
        relay_through_settle=args.relay_through_settle,
        relay_policy=args.relay_policy,
        relay_probability=args.relay_probability,
        relay_delay_s=args.relay_delay_s,
        relay_targets=(tuple(name.strip() for name in args.relay_targets.split(","))
                       if args.relay_targets is not None else None),
        static_topology=args.static_topology,
        propagation_exp=args.propagation_exp,
        max_bundles_per_exchange=args.max_bundles_per_exchange,
        max_bytes_per_exchange=args.max_bytes_per_exchange,
        continuous_contact=getattr(args, "continuous_contact", True),
        legacy_vaccine_pruning=(
            args.attack == "none" and not args.byzantine_config
            if getattr(args, "legacy_vaccine_pruning", None) is None
            else args.legacy_vaccine_pruning
        ),
        max_store_bundles=args.max_store_bundles,
        max_store_bytes=args.max_store_bytes,
        quorum_policy=args.quorum_policy,
        quorum_deadline=args.quorum_deadline,
        bundle_ttl=float(getattr(args, "bundle_ttl", 900.0)),
        mobility_profile=args.mobility_profile,
        wifi_mode=args.wifi_mode,
        channel=(
            args.channel
            if args.channel is not None
            else default_channel_for_wifi_mode(args.wifi_mode)
        ),
        bw_mhz=args.bw_mhz,
        radio_model_version=args.radio_model_version,
        radio_aggregate_limit=args.radio_aggregate_limit,
    )

    config.validate()
    return config


def prepare_log_dir(config: MeshPayBenchmarkConfig) -> Path:
    if config.clean and config.log_dir.exists():
        shutil.rmtree(config.log_dir)

    config.log_dir.mkdir(parents=True, exist_ok=True)
    (config.log_dir / "stores").mkdir(parents=True, exist_ok=True)

    return config.log_dir


def router_file_for(routing: str) -> Path:
    router_file = ROUTER_FILES[routing]

    if not router_file.exists():
        raise FileNotFoundError(f"router file not found: {router_file}")

    return router_file


def resolve_byzantine_metadata(config: MeshPayBenchmarkConfig) -> dict[str, Any]:
    client_names = [f"sta{i}" for i in range(1, config.clients + 1)]
    authority_names = [f"auth{i}" for i in range(1, config.authorities + 1)]
    plan = load_byzantine_plan(config.byzantine_config)
    stakes = plan.authority_stakes or None
    max_share = config.max_voting_power_share
    if stakes:
        total_s = sum(stakes.values())
        if total_s > 0:
            highest_s = max(stakes.values()) / total_s
            if highest_s > max_share:
                max_share = highest_s
                object.__setattr__(config, "max_voting_power_share", max_share)

    registry = WeightRegistry(
        Path(config.log_dir) / "weighted_quorum_state.json",
        authority_names,
        epoch_size=config.weight_epoch_size,
        max_power_share=max_share,
        stakes=stakes,
    )
    snapshot = registry.initialize()
    resolved = plan.resolve(
        client_names,
        authority_names,
        snapshot.weights,
        config.seed,
    )
    resolved["source_config"] = (
        str(config.byzantine_config) if config.byzantine_config is not None else None
    )
    resolved["authorities"]["epoch"] = snapshot.epoch
    resolved["authorities"]["committee_digest"] = snapshot.committee_digest
    if stakes:
        resolved["authorities"]["stakes"] = dict(stakes)
    return resolved


def config_with_byzantine_metadata(
    config: MeshPayBenchmarkConfig,
    byzantine_metadata: dict[str, Any],
    attack_target_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data = config.to_dict()
    data["byzantine"] = byzantine_metadata
    data["attack_target_plan"] = attack_target_plan
    return data


def resolve_attack_target_plan(
    config: MeshPayBenchmarkConfig,
    byzantine_metadata: dict[str, Any],
) -> dict[str, Any]:
    users = [f"sta{i}" for i in range(1, config.clients + 1)]
    authorities = [f"auth{i}" for i in range(1, config.authorities + 1)]
    catalog = actor_catalog(users, authorities, byzantine_metadata)
    result: dict[str, Any] = {
        "schema_version": 1,
        "attack": config.attack,
        "catalog": catalog,
        "primary": None,
        "load_sources": None,
        "load_destination_authorities": None,
    }
    if config.attack == "none":
        return result

    if config.attack == "authority-isolation":
        authority_rows = [row for row in catalog if row["role"] == "authority"]
        eligible = [
            row["name"] for row in authority_rows
            if config.target_composition == "mixed"
            or row["actor_class"] == config.target_composition
        ]
        explicit = config.isolation_targets
        selection = select_isolated_authorities(
            authorities,
            byzantine_metadata["authorities"]["weights"],
            config.isolation_reachable_power,
            config.seed,
            explicit_targets=explicit,
            eligible_targets=eligible,
            target_composition=config.target_composition,
            actor_classes={row["name"]: row["actor_class"] for row in authority_rows},
        )
        records = classify_names(selection["isolated_authorities"], catalog)
        result["primary"] = {
            **selection,
            "target_role": "authority",
            "selected_target_count": len(records),
            "targets": [row["name"] for row in records],
            "target_records": records,
            "requested_composition": config.target_composition,
            "realized_composition": composition_of(records),
        }
    elif config.attack in {"relay", "packetloss"} and config.relay_targets is not None:
        records = classify_names(config.relay_targets, catalog)
        if any(row["role"] != "user" for row in records):
            raise ValueError("relay targets must be user stations")
        composition = composition_of(records)
        if config.target_composition != "mixed" and composition[config.target_composition] != len(records):
            raise ValueError("explicit relay targets violate requested actor composition")
        if config.target_composition == "mixed" and not all(composition.values()):
            raise ValueError("mixed relay targets require both actor classes")
        if str(config.attack_target_count) not in {"auto", "all", str(len(records))}:
            raise ValueError("explicit relay target count differs from --attack-target-count")
        result["primary"] = {
            "selection": "explicit_relay_targets", "seed": config.seed,
            "label": f"{config.attack}:primary", "target_composition": config.target_composition,
            "target_role": "user", "requested_target_count": config.attack_target_count,
            "selected_target_count": len(records), "requested_composition": composition,
            "realized_composition": composition, "eligible_count": config.clients,
            "targets": [row["name"] for row in records], "target_records": records,
        }
    else:
        result["primary"] = select_actor_targets(
            catalog,
            composition=config.target_composition,
            role="user" if config.attack == "relay" else config.target_role,
            target_count=config.attack_target_count,
            seed=config.seed,
            label=f"{config.attack}:primary",
        )
    if config.attack in {"load", "packetloss-load"}:
        result["load_sources"] = select_actor_targets(
            catalog,
            composition=config.load_source_composition,
            role="user",
            target_count=config.attack_target_count,
            seed=config.seed,
            label=f"{config.attack}:load-sources",
        )
        if config.load_destination_targets:
            targets = list(config.load_destination_targets)
            target_records = [row for row in catalog if row.get("name") in targets]
            result["load_destination_authorities"] = {
                "label": f"{config.attack}:load-destinations",
                "target_composition": "explicit",
                "target_role": "authority",
                "targets": targets,
                "target_records": target_records,
                "count": len(targets),
            }
        else:
            result["load_destination_authorities"] = select_actor_targets(
                catalog,
                composition=config.load_destination_composition,
                role="authority",
                target_count=config.load_destination_count,
                seed=config.seed,
                label=f"{config.attack}:load-destinations",
            )
    return result


def write_metadata(
    config: MeshPayBenchmarkConfig,
    byzantine_metadata: dict[str, Any],
    attack_target_plan: dict[str, Any] | None = None,
) -> None:
    metadata_path = config.log_dir / "benchmark_config.json"

    with metadata_path.open("w", encoding="utf-8") as f:
        json.dump(
            config_with_byzantine_metadata(config, byzantine_metadata, attack_target_plan),
            f, indent=2, sort_keys=True,
        )
        f.write("\n")

    with (config.log_dir / "byzantine_metadata.json").open("w", encoding="utf-8") as f:
        json.dump(byzantine_metadata, f, indent=2, sort_keys=True)
        f.write("\n")


    


def _finish_radio_generation_window(config, traffic_deadline: float) -> None:
    """Keep the declared v2 generation window after its final scheduled payment.

    At 2/s the last of 1080 slots is at 539.5 s. Settlement begins at 540 s,
    rather than immediately after that submission. No further work is injected.
    """
    if getattr(config, "radio_model_version", 1) == 2:
        remaining = traffic_deadline - time.time()
        if remaining > 0:
            time.sleep(remaining)


def run_payment_traffic(
    runtime: MeshPayRuntime,
    clients,
    config: MeshPayBenchmarkConfig,
    attack_controller: BenchmarkAttack | None = None,
) -> tuple[float, float, RawNetworkStatsCollector]:
    """Generate payments between virtual accounts based on time and rate."""

    rng = random.Random(config.seed)

    info("*** Starting virtual-account payment traffic\n")

    client_by_name = {
        client.name: client
        for client in clients
    }

    all_accounts: list[str] = []

    for client in clients:
        for index in range(1, config.accounts_per_station + 1):
            account_id = make_account_id(client.name, index)
            all_accounts.append(account_id)

    if len(all_accounts) < 2:
        raise ValueError("Need at least two virtual accounts")

    # Spread the first wave of submissions across physical stations.
    # Without this, all_accounts starts as sta1/u00001, sta1/u00002, ...
    # and the benchmark hammers one Mininet node shell with concurrent injects.
    rng.shuffle(all_accounts)

    # Set traffic to run for the full benchmark duration (no tail)
    if config.attack != "none":
        traffic_duration = min(config.duration, config.attack_tpre + config.attack_tatk + config.attack_tpost)
    else:
        traffic_duration = config.duration

    info(f"*** Physical client stations: {len(clients)}\n")
    info(f"*** Accounts per station:    {config.accounts_per_station}\n")
    info(f"*** Total virtual accounts:  {len(all_accounts)}\n")
    info(f"*** Payment rate:            {config.payment_rate} tx/s\n")
    info(f"*** Traffic duration:        {traffic_duration:.2f}s\n")

    profile = load_byzantine_plan(config.byzantine_config).authority_profile
    clock = actor_clock(config.attack, profile.activation.value, config.attack_tpre,
                        config.attack_tatk, traffic_duration)
    if config.relay_through_settle:
        attack_controller.begin_persistent_relay()
    started_at = time.time()
    traffic_deadline = started_at + traffic_duration
    runtime.configure_byzantine_phase_schedule(
        started_at=started_at,
        attack=clock,
        tpre=config.attack_tpre,
        tatk=config.attack_tatk,
    )

    # Start the network stats collector
    stats_collector = RawNetworkStatsCollector(
        log_dir=config.log_dir,
        nodes=list(clients) + list(runtime.authorities),
        interval=config.network_sample_interval,
        benchmark_started_at=started_at
    )
    traffic_completed = False
    collector_started = False

    try:
        stats_collector.start()
        collector_started = True

        if attack_controller is not None and not config.relay_through_settle:
            attack_controller.start(started_at)

        traffic_lock = threading.Lock()
        submit_locks = {client.name: threading.Lock() for client in clients}
        currently_submitting = set()
        available_senders = deque(all_accounts)
        submitted_success = 0
        submitted_total = 0
        last_backpressure_log = 0.0
        next_submit_at = started_at
        submit_interval = 1.0 / config.payment_rate

        def byzantine_phase(now: float) -> str:
            return phase_at(clock, max(0.0, now - started_at),
                            config.attack_tpre, config.attack_tatk)

        def worker_task(sender, recipient):
            nonlocal submitted_success, submitted_total
            host = sender.split("/", 1)[0]
            try:
                # Serialise payment submission per physical source node.  A single
                # Mininet node shell cannot safely run multiple node.cmd() calls at
                # once, and each payment injection uses that shell to contact the
                # in-memory DTN daemon.
                with submit_locks[host]:
                    runtime.pay_account(
                        sender_account=sender,
                        recipient_account=recipient,
                        amount=config.amount,
                        byzantine_phase=byzantine_phase(time.time()),
                    )
                with traffic_lock:
                    submitted_success += 1
            except Exception as exc:
                runtime.record_event(
                    {
                        "event": "payment_submit_failed",
                        "sender": sender,
                        "recipient": recipient,
                        "amount": config.amount,
                        "error": f"{type(exc).__name__}: {exc!r}",
                    }
                )
            finally:
                client = client_by_name[host]
                with client._lock:
                    can_reuse = client.can_pay_from(sender, config.amount)
                with traffic_lock:
                    currently_submitting.discard(sender)
                    if can_reuse:
                        available_senders.append(sender)

        max_workers = max(1, int(config.max_submit_workers))
        info(f"*** Using ThreadPoolExecutor with {max_workers} workers\n")

        target_payments = int(config.payment_rate * traffic_duration)

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            while True:
                now = time.time()
                
                # Check if traffic generation phase is over
                if submitted_total >= target_payments or now >= traffic_deadline:
                    break

                # Enforce the target payment rate
                if now < next_submit_at:
                    time.sleep(min(next_submit_at - now, 0.05))
                    continue

                sender_account = None
                while True:
                    with traffic_lock:
                        candidate = available_senders.popleft() if available_senders else None

                    if candidate is None:
                        break

                    host = candidate.split("/", 1)[0]
                    client = client_by_name[host]
                    with client._lock:
                        can_pay = client.can_pay_from(candidate, config.amount)

                    if can_pay:
                        sender_account = candidate
                        break

                if sender_account is None:
                    now = time.time()
                    with traffic_lock:
                        if now - last_backpressure_log > 0.5:
                            runtime.record_event(
                                {
                                    "event": "payment_backpressure",
                                    "submitted": submitted_success,
                                    "reason": "no virtual account is currently available",
                                }
                            )
                            last_backpressure_log = now
                    time.sleep(0.01)
                    continue

                recipient_account = rng.choice(all_accounts)
                while recipient_account == sender_account:
                    recipient_account = rng.choice(all_accounts)

                with traffic_lock:
                    currently_submitting.add(sender_account)
                    submitted_total += 1

                    next_submit_at += submit_interval

                    # If we somehow fell massively behind (e.g. > 1 second), prevent infinite blast:
                    if next_submit_at < time.time() - 1.0:
                        next_submit_at = time.time()

                executor.submit(worker_task, sender_account, recipient_account)
        submission_finished_at = time.time()

        runtime.record_event(
            {
                "event": "payment_submission_finished",
                "submitted": submitted_success,
                "submission_duration_s": submission_finished_at - started_at,
                "physical_client_stations": len(clients),
                "accounts_per_station": config.accounts_per_station,
                "total_virtual_accounts": len(all_accounts),
            }
        )

        _finish_radio_generation_window(config, traffic_deadline)
        ended_at = time.time()

        traffic_completed = True
        return started_at, ended_at, stats_collector
    finally:
        if collector_started and not traffic_completed:
            stats_collector.stop()

def print_summary(report: dict) -> None:
    pm = report["payment_metrics"]
    nm = report.get("network_metrics", {})
    summary = pm["summary"]
    quorum = pm["latency_ms"]["time_to_quorum"]
    accepted = pm["latency_ms"]["time_to_acceptance"]

    info("\n*** MeshPay payment benchmark summary\n")
    info(f"payments_created:                  {summary['payments_created']}\n")
    info(f"payments_confirmed:                {summary['payments_confirmed']}\n")
    info(f"payments_unconfirmed:              {summary['payments_unconfirmed']}\n")
    info(f"payments_accepted:                 {summary['payments_accepted']}\n")
    info(f"payments_unaccepted:               {summary['payments_unaccepted']}\n")
    info(f"payment_acceptance_rate_percent:   {summary['payment_acceptance_rate_percent']:.2f}%\n")

    info(f"created_tps:                       {summary['created_tps']:.4f}\n")
    info(f"confirmed_tps:                     {summary['confirmed_tps']:.4f}\n")
    info(f"accepted_tps:                      {summary['accepted_tps']:.4f}\n")

    if nm and "summary" in nm:
        nm_sum = nm["summary"]
        info(f"tx_packets_per_second:             {nm_sum.get('tx_packets_rate', 0.0):.4f}\n")
        info(f"rx_packets_per_second:             {nm_sum.get('rx_packets_rate', 0.0):.4f}\n")
        info(f"tx_plus_rx_packets_per_second:     {nm_sum.get('tx_plus_rx_packets_rate', 0.0):.4f}\n")
        info(f"tx_bytes_per_second:               {nm_sum.get('tx_bytes_rate', 0.0):.4f}\n")
        info(f"rx_bytes_per_second:               {nm_sum.get('rx_bytes_rate', 0.0):.4f}\n")
        info(f"tx_plus_rx_bytes_per_second:       {nm_sum.get('tx_plus_rx_bytes_rate', 0.0):.4f}\n")

    if quorum["avg"] is not None:
        info(f"avg_time_to_quorum_ms: {quorum['avg']:.4f}\n")
        info(f"p50_time_to_quorum_ms: {quorum['p50']:.4f}\n")
        info(f"p95_time_to_quorum_ms: {quorum['p95']:.4f}\n")
    else:
        info("avg_time_to_quorum_ms: None\n")

    if accepted["avg"] is not None:
        info(f"avg_time_to_acceptance_ms: {accepted['avg']:.4f}\n")
        info(f"p50_time_to_acceptance_ms: {accepted['p50']:.4f}\n")
        info(f"p95_time_to_acceptance_ms: {accepted['p95']:.4f}\n")
    else:
        info("avg_time_to_acceptance_ms: None\n")


def _set_lightweight_dtn_metric_env() -> dict[str, str | None]:
    """Disable DTN hot-path debug files for socket-IPC benchmark mode.

    Payment metrics come from the runtime's buffered payment.log, flushed before
    collection.  Router injection and delivery use Unix-domain sockets, so
    events.jsonl and delivered.log are no longer needed during benchmark runs.
    """
    names = {
        "MESHPAY_DTN_EVENT_LOG": "0",
        "MESHPAY_DTN_DELIVERED_LOG": "0",
        "MESHPAY_DTN_EVENT_FILTER": "metrics",
        "MESHPAY_SKIP_DELIVERY_RECEIPTS": "1",
    }
    previous = {name: os.environ.get(name) for name in names}
    os.environ.update(names)
    return previous


def _restore_env(previous: dict[str, str | None]) -> None:
    for name, value in previous.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def topology(config: MeshPayBenchmarkConfig, *, trace_enabled: bool = False) -> None:
    router_file = router_file_for(config.routing)
    prepare_log_dir(config)
    byzantine_metadata = resolve_byzantine_metadata(config)
    if config.legacy_vaccine_pruning and (config.attack != "none" or config.byzantine_config is not None):
        raise ValueError("Legacy vaccine pruning is restricted to trusted no-attack benchmarks")
    attack_target_plan = resolve_attack_target_plan(config, byzantine_metadata)
    write_metadata(config, byzantine_metadata, attack_target_plan)
    if trace_enabled:
        from meshpay.experiments.benchmark.run_artifacts import write_new_json
        write_new_json(config.log_dir / "instrumentation_config.json", {
            "schema_version": 1, "enabled": True, "scenario_id": config.log_dir.name,
            "seed": config.seed, "trace_directory": str(config.log_dir / "traces"),
            "contact_layer": "transport", "physical_one_hop_verified": False,
            "transport_payload_goodput_schema_version": 1,
            "protocol_hop_trace_schema_version": 1,
            "kernel_radio_enabled": False,
            "directed_probes_enabled": False,
            "radio_frame_capture_enabled": False,
            "requested_radio": {
                "wifi_mode": config.wifi_mode,
                "channel": config.channel,
                "bw_mhz": config.bw_mhz,
                "ssid": "meshpayOfflineBenchMesh" if config.medium == "mesh" else "meshpayOfflineBench",
                "medium": config.medium,
            },
        })

    net, clients, authorities = create_wireless_network(config, byzantine_metadata)
    nodes = clients + authorities

    runtime = MeshPayRuntime(
        net=net,
        clients=clients,
        authorities=authorities,
        routing=config.routing,
        router_file=router_file,
        log_dir=config.log_dir,
        root_dir=ROOT_DIR,
        payment_poll_interval=dtn_config.DEFAULT_PAYMENT_POLL_INTERVAL,
        # Critical: keep the DTN daemon discovery mode aligned with the
        # Mininet-WiFi link type.  Without this, --medium adhoc accidentally
        # starts DTN routers in mesh mode, which can collapse delivery.
        medium=config.medium,
        trace_dir=config.log_dir / "traces" if trace_enabled else None,
        trace_seed=config.seed, trace_scenario_id=config.log_dir.name,
        trace_sample_interval=config.network_sample_interval,
        max_bundles_per_exchange=config.max_bundles_per_exchange,
        max_bytes_per_exchange=config.max_bytes_per_exchange,
        max_store_bundles=config.max_store_bundles,
        max_store_bytes=config.max_store_bytes,
        quorum_policy=config.quorum_policy,
        quorum_deadline=config.quorum_deadline,
        bundle_ttl=config.bundle_ttl,
    )

    attack_controller = None

    if config.attack != "none":
        attack_load_rate = (
            config.attack_load_rate
            if config.attack_load_rate > 0
            else config.payment_rate
        )
        attack_controller = BenchmarkAttack(
            runtime=runtime,
            all_nodes=nodes,
            client_nodes=clients,
            log_dir=config.log_dir,
            attack_type=config.attack,
            loss_probability=config.attack_loss_probability,
            tpre=config.attack_tpre,
            tatk=config.attack_tatk,
            tpost=config.attack_tpost,
            target_count=config.attack_target_count,
            target_plan=attack_target_plan,
            load_rate=attack_load_rate,
            seed=config.seed,
            authority_nodes=authorities,
            isolation_mode=config.isolation_mode,
            isolation_reachable_power=config.isolation_reachable_power,
            isolation_loss_probability=config.isolation_loss_probability,
            isolation_targets=config.isolation_targets,
            weight_registry=clients[0].weight_registry,
            mobility_disabled=config.no_mobility,
            relay_policy=config.relay_policy,
            relay_probability=config.relay_probability,
            relay_delay_s=config.relay_delay_s,
        )

    started_at = time.time()
    ended_at = started_at
    traffic_ended_at = started_at
    stats_collector = None
    phase1_position_stop = threading.Event()
    phase1_position_thread = None
    phase1_capture = None

    previous_env = _set_lightweight_dtn_metric_env()
    continuous_env = "MESHPAY_DTN_CONTINUOUS_CONTACT"
    previous_env[continuous_env] = os.environ.get(continuous_env)
    os.environ[continuous_env] = "1" if config.continuous_contact else "0"
    vaccine_env = "MESHPAY_DTN_LEGACY_VACCINE_PRUNING"
    previous_env[vaccine_env] = os.environ.get(vaccine_env)
    os.environ[vaccine_env] = "1" if config.legacy_vaccine_pruning else "0"

    try:
        if trace_enabled and os.environ.get("MESHPAY_PHASE1_CAPTURE") == "1":
            from meshpay.telemetry.tcp_diagnostics import HandshakeCapture
            phase1_capture = HandshakeCapture(config.log_dir / "phase1_handshakes")
            phase1_capture.start(nodes)
        runtime.start()
        if trace_enabled and os.environ.get("MESHPAY_PHASE1_DIAGNOSTICS") == "1":
            from meshpay.telemetry.tcp_diagnostics import sample_positions
            phase1_position_thread = threading.Thread(
                target=sample_positions, args=(nodes, config.log_dir / "phase1_positions.jsonl",
                                               phase1_position_stop), daemon=True)
            phase1_position_thread.start()

        if config.warmup > 0:
            info(f"*** Warm-up: waiting {config.warmup:.2f}s\n")
            time.sleep(config.warmup)

        from meshpay.experiments.mobility.direct_probe import probe_session
        with probe_session(runtime, config, trace_enabled):
            started_at, traffic_ended_at, stats_collector = run_payment_traffic(
                runtime=runtime,
                clients=clients,
                config=config,
                attack_controller=attack_controller,
            )

        settle_started_at = time.time()
        if config.settle_time > 0:
            info(f"*** DTN settle/drain: waiting {config.settle_time:.2f}s after traffic stops\n")
            time.sleep(config.settle_time)

        ended_at = time.time()
        if config.relay_through_settle:
            attack_controller.end_persistent_relay()

        if stats_collector is not None:
            stats_collector.stop()
            stats_collector = None

        if attack_controller is not None:
            attack_controller.wait(timeout=5.0)

        # Runtime records payment events in memory to avoid payment.log writes
        # on the hot path.  Flush once before the existing metrics collector
        # reads payment.log.
        runtime.flush_payment_log()

        payment_metrics = collect_payment_metrics(
            log_dir=config.log_dir,
            started_at=started_at,
            ended_at=ended_at,
        )

        network_metrics = collect_network_metrics(
            log_dir=config.log_dir,
            started_at=started_at,
            ended_at=ended_at,
            actor_catalog=attack_target_plan["catalog"],
        )

        report = {
            "payment_metrics": payment_metrics,
            "network_metrics": network_metrics,
            "config": config_with_byzantine_metadata(
                config, byzantine_metadata, attack_target_plan,
            ),
            "timing": {
                "started_at": started_at,
                "traffic_started_at": started_at,
                "traffic_ended_at": traffic_ended_at,
                "traffic_duration_s": max(traffic_ended_at - started_at, 0.0),
                "settle_started_at": settle_started_at,
                "settle_ended_at": ended_at,
                "ended_at": ended_at,
                "settle_time_s": config.settle_time,
                "network_raw_covers_settle": True,
            }
        }

        final_snapshot = clients[0].weight_registry.current_snapshot()
        report["weighted_quorum"] = {
            "epoch": final_snapshot.epoch,
            "committee_digest": final_snapshot.committee_digest,
            "weights": final_snapshot.weights,
            "total_weight_units": final_snapshot.total_weight_units,
            "epoch_size": config.weight_epoch_size,
            "max_voting_power_share": config.max_voting_power_share,
        }
        report["byzantine_safety"] = runtime.safety_report()
        with (config.log_dir / "byzantine_safety.json").open("w", encoding="utf-8") as f:
            json.dump(report["byzantine_safety"], f, indent=2, sort_keys=True)
            f.write("\n")

        if attack_controller is not None:
            report["attack"] = attack_controller.metadata()

        write_reports(report, config.log_dir)
        print_summary(report)

        info(f"\n*** Reports saved to: {config.log_dir}\n")
        info(f"*** JSON: {config.log_dir / 'benchmark.json'}\n")
        info(f"*** CSV:  {config.log_dir / 'benchmark.csv'}\n")

    finally:
        phase1_position_stop.set()
        if phase1_position_thread is not None:
            phase1_position_thread.join(timeout=3.0)
        _restore_env(previous_env)

        if stats_collector is not None:
            stats_collector.stop()

        if attack_controller is not None:
            attack_controller.cleanup()

        if phase1_capture is not None:
            phase1_capture.stop()
        runtime.stop()
        info("*** Stopping network\n")
        net.stop()
        cleanup_logs(config)


def cleanup_logs(config: MeshPayBenchmarkConfig) -> None:
    if config.keep_debug_logs:
        return

    info("*** Cleaning up debug logs to save storage\n")
    log_dir = config.log_dir

    # 1. Delete all daemon logs in log_dir (except payment.log)
    for p in log_dir.glob("*.log"):
        if p.name != "payment.log":
            try:
                p.unlink()
            except Exception as e:
                info(f"Failed to delete daemon log {p}: {e}\n")

    # 2. Delete lightweight store metric logs after reports are written.
    #    No bundle JSON files are expected in the refactored in-memory store.
    stores_dir = log_dir / "stores"
    if stores_dir.exists():
        for p in stores_dir.rglob("*"):
            if p.is_file():
                suffix = p.suffix.lower()
                if suffix == ".jsonl":
                    continue
                if suffix in (".json", ".txt", ".log"):
                    try:
                        p.unlink()
                    except Exception as e:
                        info(f"Failed to delete stores file {p}: {e}\n")


def main() -> None:
    setLogLevel("info")

    args = parse_args()
    config = build_config(args)

    topology(config, trace_enabled=args.trace)


if __name__ == "__main__":
    main()
