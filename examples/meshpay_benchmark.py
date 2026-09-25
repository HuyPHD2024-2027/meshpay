#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict

ROOT_DIR = Path(__file__).resolve().parents[1]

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

from attacks.controller import BenchmarkAttack
from attacks.actor_targeting import (
    actor_catalog,
    classify_names,
    composition_of,
    select_actor_targets,
)
from attacks.authority_isolation import select_isolated_authorities
from attacks.targeted_load import required_accounts_per_station_for_targeted_load
from meshpay.benchmark.payment_metrics import collect_payment_metrics
from meshpay.benchmark.network_metrics import collect_network_metrics
from meshpay.benchmark.report import write_reports
from meshpay.cli.meshpay_cli import MeshPayRuntime
from meshpay.offline.nodes.authority import Authority
from meshpay.offline.nodes.client import Client
from meshpay.offline.byzantine_nodes import (
    ByzantineAuthority,
    ByzantineClient,
    load_byzantine_plan,
)
from meshpay.offline.virtual_accounts import make_account_id
from meshpay.offline.weighted_quorum import WeightRegistry
from dtn import config as dtn_config

DEFAULT_LOG_DIR = ROOT_DIR / "logs" / "benchmarks" / "meshpay_offline"

ROUTER_FILES = {
    "epidemic": ROOT_DIR / "dtn" / "epidemic.py",
    "spray-and-wait": ROOT_DIR / "dtn" / "spray_and_wait.py",
    "prophet": ROOT_DIR / "dtn" / "prophet.py",
}

@dataclass(frozen=True)
class MeshPayBenchmarkConfig:
    routing: str
    medium: str

    clients: int
    authorities: int
    accounts_per_station: int
    
    payment_rate: float
    amount: int
    initial_balance: int

    duration: float
    warmup: float
    settle_time: float
    max_submit_workers: int

    seed: int
    log_dir: Path
    clean: bool

    node_range: float
    area_width: float
    area_height: float
    min_velocity: float
    max_velocity: float
    mobility_start: float
    no_mobility: bool

    plot: bool
    network_sample_interval: float

    attack: str
    attack_loss_probability: float
    attack_tpre: float
    attack_tatk: float
    attack_tpost: float
    attack_target_count: str
    target_composition: str
    target_role: str
    attack_load_rate: float
    load_source_composition: str
    load_destination_composition: str
    load_destination_count: str
    load_destination_targets: tuple[str, ...] | None
    isolation_mode: str
    isolation_reachable_power: float
    isolation_loss_probability: float
    isolation_targets: tuple[str, ...] | None
    keep_debug_logs: bool
    weight_epoch_size: int
    max_voting_power_share: float
    byzantine_config: Path | None
    run_fingerprint: str | None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["log_dir"] = str(self.log_dir)
        data["byzantine_config"] = (
            str(self.byzantine_config) if self.byzantine_config is not None else None
        )
        return data

    def validate(self) -> None:
        if self.routing not in ROUTER_FILES:
            raise ValueError(f"unsupported routing protocol: {self.routing}")

        if self.medium not in {"adhoc", "mesh"}:
            raise ValueError("--medium must be one of: adhoc, mesh")

        if self.clients < 1:
            raise ValueError("--clients must be at least 2")

        if self.authorities < 1:
            raise ValueError("--authorities must be at least 1")

        if self.accounts_per_station < 1:
            raise ValueError("--accounts-per-station must be at least 1")

        if self.payment_rate <= 0:
            raise ValueError("--payment-rate must be greater than 0")

        if self.amount <= 0:
            raise ValueError("--amount must be greater than 0")

        if self.initial_balance < 0:
            raise ValueError("--initial-balance must be >= 0")

        if self.duration <= 0:
            raise ValueError("--duration must be greater than 0")

        if self.warmup < 0:
            raise ValueError("--warmup must be >= 0")

        if self.settle_time < 0:
            raise ValueError("--settle-time must be >= 0")

        if self.network_sample_interval <= 0:
            raise ValueError("--network-sample-interval must be greater than 0")

        if self.max_submit_workers < 1:
            raise ValueError("--max-submit-workers must be >= 1")

        if self.weight_epoch_size < 1:
            raise ValueError("--weight-epoch-size must be at least 1")

        if not 0.0 < self.max_voting_power_share <= 1.0:
            raise ValueError("--max-voting-power-share must be in (0, 1]")

        # Parse now so malformed Byzantine configuration fails before Mininet.
        load_byzantine_plan(self.byzantine_config)

        if self.node_range <= 0:
            raise ValueError("--node-range must be greater than 0")

        if self.area_width <= 0:
            raise ValueError("--area-width must be greater than 0")

        if self.area_height <= 0:
            raise ValueError("--area-height must be greater than 0")

        if self.min_velocity <= 0:
            raise ValueError("--min-velocity must be greater than 0")

        if self.max_velocity < self.min_velocity:
            raise ValueError("--max-velocity must be >= --min-velocity")

        if self.mobility_start < 0:
            raise ValueError("--mobility-start must be >= 0")

        if self.attack not in {"none", "packetloss", "load", "packetloss-load", "authority-isolation"}:
            raise ValueError("--attack must be one of: none, packetloss, load, packetloss-load, authority-isolation")

        if not 0.0 <= self.attack_loss_probability <= 1.0:
            raise ValueError("--attack-loss-probability must be between 0.0 and 1.0")

        if self.attack_tpre < 0:
            raise ValueError("--attack-tpre must be >= 0")

        if self.attack_tatk < 0:
            raise ValueError("--attack-tatk must be >= 0")

        if self.attack_tpost < 0:
            raise ValueError("--attack-tpost must be >= 0")

        if self.attack != "none" and self.attack_tatk <= 0:
            raise ValueError("--attack-tatk must be greater than 0 when attack is enabled")

        if self.attack != "none" and (
            self.attack_tpre + self.attack_tatk + self.attack_tpost
        ) > self.duration:
            raise ValueError(
                "--duration must be at least --attack-tpre + --attack-tatk + --attack-tpost"
            )

        if self.attack_load_rate < 0:
            raise ValueError("--attack-load-rate must be >= 0")

        if self.target_composition not in {"honest", "byzantine", "mixed"}:
            raise ValueError("--target-composition must be honest, byzantine, or mixed")
        if self.target_role not in {"user", "authority", "both"}:
            raise ValueError("--target-role must be user, authority, or both")
        for value, option in (
            (self.load_source_composition, "--load-source-composition"),
            (self.load_destination_composition, "--load-destination-composition"),
        ):
            if value not in {"honest", "byzantine", "mixed"}:
                raise ValueError(f"{option} must be honest, byzantine, or mixed")

        if self.isolation_mode not in {"cut", "loss", "range"}:
            raise ValueError("--isolation-mode must be one of: cut, loss, range")
        if not 0.0 <= self.isolation_reachable_power <= 1.0:
            raise ValueError("--isolation-reachable-power must be between 0.0 and 1.0")
        if not 0.0 <= self.isolation_loss_probability <= 1.0:
            raise ValueError("--isolation-loss-probability must be between 0.0 and 1.0")
        if self.attack == "authority-isolation" and self.isolation_mode == "range" and not self.no_mobility:
            raise ValueError("--isolation-mode range requires --no-mobility")

        attack_target_count = str(self.attack_target_count).strip().lower()
        if attack_target_count not in {"auto", "all"}:
            try:
                target_count = int(self.attack_target_count)
            except ValueError as exc:
                raise ValueError("--attack-target-count must be auto, all, or a non-negative integer") from exc

            if target_count < 0:
                raise ValueError("--attack-target-count must be auto, all, or a non-negative integer")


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
        choices=["none", "packetloss", "load", "packetloss-load", "authority-isolation"],
        help="Attack mode to run during the benchmark.",
    )

    parser.add_argument(
        "--attack-loss-probability",
        type=float,
        default=0.1,
        help="Random packet-loss probability for packetloss attacks.",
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
        help="Targeted MeshPay payment submissions per second during load attacks. 0 means use payment rate.",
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
        area_width=200.0,
        area_height=200.0,
        min_velocity=0.5,
        max_velocity=2.0,
        mobility_start=1.0,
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
    else:
        result["primary"] = select_actor_targets(
            catalog,
            composition=config.target_composition,
            role=config.target_role,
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


def station_params(
    index: int,
    ip: str,
    config: MeshPayBenchmarkConfig,
) -> dict:
    params = {
        "ip": ip,
        "range": config.node_range,
    }

    if config.no_mobility:
        # Simple deterministic layout.
        x = 10 + ((index - 1) * 30)
        y = 10
        params["position"] = f"{x:.2f},{y:.2f},0"
    else:
        params.update(
            {
                "min_x": 0,
                "max_x": config.area_width,
                "min_y": 0,
                "max_y": config.area_height,
                "min_v": config.min_velocity,
                "max_v": config.max_velocity,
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


def add_wireless_links(net: Mininet_wifi, nodes, medium: str) -> None:
    for node in nodes:
        intf = f"{node.name}-wlan0"

        if medium == "adhoc":
            net.addLink(
                node,
                cls=adhoc,
                intf=intf,
                ssid="meshpayOfflineBench",
                mode="g",
                channel=5,
                ht_cap="HT40+",
            )

        elif medium == "mesh":
            net.addLink(
                node,
                cls=mesh,
                intf=intf,
                ssid="meshpayOfflineBenchMesh",
                channel=5,
                ht_cap="HT40+",
            )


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
class NetworkStatsCollector(threading.Thread):
    def __init__(self, runtime: MeshPayRuntime, nodes, interval: float = 5.0):
        super().__init__(name="NetworkStatsCollector")
        self.runtime = runtime
        self.nodes = nodes
        self.interval = interval
        self.stop_event = threading.Event()
        self.daemon = True

    def _parse_dev_line(self, raw_output: str, iface: str) -> dict[str, int] | None:
        for line in raw_output.splitlines():
            if iface not in line:
                continue
            if ":" not in line:
                continue
            try:
                parts = line.split(":", 1)[1].split()
                if len(parts) >= 12:
                    return {
                        "rx_bytes": int(parts[0]),
                        "rx_packets": int(parts[1]),
                        "rx_errs": int(parts[2]),
                        "rx_drop": int(parts[3]),
                        "tx_bytes": int(parts[8]),
                        "tx_packets": int(parts[9]),
                        "tx_errs": int(parts[10]),
                        "tx_drop": int(parts[11]),
                    }
            except (ValueError, IndexError):
                pass
        return None

    def run(self) -> None:
        from meshpay.mininet_cmd import safe_node_cmd

        # First collection immediately
        timestamp = time.time()
        for node in self.nodes:
            iface = node.params.get("wlan", [f"{node.name}-wlan0"])[0]
            try:
                res = safe_node_cmd(node, f"cat /proc/net/dev | grep {iface}")
                stats = self._parse_dev_line(res, iface)
                if stats:
                    self.runtime.record_event(
                        {
                            "event": "network_stats",
                            "node": node.name,
                            "time": timestamp,
                            **stats,
                        }
                    )
            except Exception:
                pass

        # Subsequent collections every interval
        while not self.stop_event.wait(self.interval):
            timestamp = time.time()
            for node in self.nodes:
                iface = node.params.get("wlan", [f"{node.name}-wlan0"])[0]
                try:
                    res = safe_node_cmd(node, f"cat /proc/net/dev | grep {iface}")
                    stats = self._parse_dev_line(res, iface)
                    if stats:
                        self.runtime.record_event(
                            {
                                "event": "network_stats",
                                "node": node.name,
                                "time": timestamp,
                                **stats,
                            }
                        )
                except Exception:
                    pass

    def stop(self) -> None:
        self.stop_event.set()
        from meshpay.mininet_cmd import safe_node_cmd
        timestamp = time.time()
        for node in self.nodes:
            iface = node.params.get("wlan", [f"{node.name}-wlan0"])[0]
            try:
                res = safe_node_cmd(node, f"cat /proc/net/dev | grep {iface}")
                stats = self._parse_dev_line(res, iface)
                if stats:
                    self.runtime.record_event(
                        {
                            "event": "network_stats",
                            "node": node.name,
                            "time": timestamp,
                            **stats,
                        }
                    )
            except Exception:
                pass
        self.join(timeout=2.0)


class RawNetworkStatsCollector(threading.Thread):
    def __init__(self, log_dir: Path | str, nodes, interval: float = 1.0, benchmark_started_at: float = 0.0):
        super().__init__(name="RawNetworkStatsCollector")
        self.log_dir = Path(log_dir)
        self.nodes = nodes
        self.interval = interval
        self.benchmark_started_at = benchmark_started_at
        self.stop_event = threading.Event()
        self.daemon = True
        self.output_file = self.log_dir / "network_raw.jsonl"

    def _collect_once(self) -> None:
        from meshpay.mininet_cmd import safe_node_cmd
        timestamp = time.time()
        relative_timestamp = timestamp - self.benchmark_started_at
        
        records = []
        for node in self.nodes:
            iface = node.params.get("wlan", [f"{node.name}-wlan0"])[0]
            try:
                cmd = f"cat /sys/class/net/{iface}/statistics/rx_bytes " \
                      f"/sys/class/net/{iface}/statistics/tx_bytes " \
                      f"/sys/class/net/{iface}/statistics/rx_packets " \
                      f"/sys/class/net/{iface}/statistics/tx_packets " \
                      f"/sys/class/net/{iface}/statistics/rx_dropped " \
                      f"/sys/class/net/{iface}/statistics/tx_dropped " \
                      f"/sys/class/net/{iface}/statistics/rx_errors " \
                      f"/sys/class/net/{iface}/statistics/tx_errors"
                res = safe_node_cmd(node, cmd)
                lines = res.strip().splitlines()
                if len(lines) == 8:
                    records.append({
                        "node": node.name,
                        "iface": iface,
                        "time": timestamp,
                        "relative_time_s": relative_timestamp,
                        "rx_bytes": int(lines[0]),
                        "tx_bytes": int(lines[1]),
                        "rx_packets": int(lines[2]),
                        "tx_packets": int(lines[3]),
                        "rx_dropped": int(lines[4]),
                        "tx_dropped": int(lines[5]),
                        "rx_errors": int(lines[6]),
                        "tx_errors": int(lines[7]),
                    })
            except Exception:
                pass
        
        if records:
            try:
                with self.output_file.open("a", encoding="utf-8") as f:
                    for record in records:
                        f.write(json.dumps(record) + "\n")
            except Exception:
                pass

    def run(self) -> None:
        self._collect_once()
        while not self.stop_event.wait(self.interval):
            self._collect_once()

    def stop(self) -> None:
        self.stop_event.set()
        try:
            self._collect_once()
        except Exception:
            pass
        self.join(timeout=2.0)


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

    started_at = time.time()
    traffic_deadline = started_at + traffic_duration
    runtime.configure_byzantine_phase_schedule(
        started_at=started_at,
        attack=config.attack,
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
    stats_collector.start()

    if attack_controller is not None:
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
        if config.attack == "none":
            return "always"
        elapsed = max(0.0, now - started_at)
        if elapsed < config.attack_tpre:
            return "pre_attack"
        if elapsed < config.attack_tpre + config.attack_tatk:
            return "during_attack"
        return "post_attack"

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

    traffic_completed = False

    try:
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
        traffic_completed = True
    finally:
        if not traffic_completed:
            stats_collector.stop()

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

    ended_at = time.time()

    return started_at, ended_at, stats_collector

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


def topology(config: MeshPayBenchmarkConfig) -> None:
    router_file = router_file_for(config.routing)
    prepare_log_dir(config)
    byzantine_metadata = resolve_byzantine_metadata(config)
    attack_target_plan = resolve_attack_target_plan(config, byzantine_metadata)
    write_metadata(config, byzantine_metadata, attack_target_plan)

    net = Mininet_wifi(link=wmediumd, wmediumd_mode=interference)

    info("*** Creating MeshPay benchmark clients and authorities\n")
    clients, authorities = create_meshpay_nodes(net, config, byzantine_metadata)
    nodes = clients + authorities

    info("*** Configuring propagation model\n")
    net.setPropagationModel(model="logNormalShadowing", exp=3.2, variance=2.0)

    info("*** Configuring nodes\n")
    net.configureNodes()

    info(f"*** Configuring wireless medium={config.medium}\n")
    add_wireless_links(net, nodes, config.medium)

    if config.plot:
        net.plotGraph(
            max_x=int(config.area_width + 20),
            max_y=int(config.area_height + 20),
        )

    configure_mobility(net, config)

    info("*** Building network\n")
    net.build()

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
        )

    started_at = time.time()
    ended_at = started_at
    traffic_ended_at = started_at
    stats_collector = None

    previous_env = _set_lightweight_dtn_metric_env()

    try:
        runtime.start()

        if config.warmup > 0:
            info(f"*** Warm-up: waiting {config.warmup:.2f}s\n")
            time.sleep(config.warmup)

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
        _restore_env(previous_env)

        if stats_collector is not None:
            stats_collector.stop()

        if attack_controller is not None:
            attack_controller.cleanup()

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

    topology(config)


if __name__ == "__main__":
    main()
