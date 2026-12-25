"""Typed single-run payment benchmark configuration; legacy defaults preserved."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict

from meshpay.payments.byzantine_nodes import load_byzantine_plan

from meshpay.paths import ROOT as ROOT_DIR, ROUTING_ROOT
ROUTER_FILES = {name: ROUTING_ROOT / filename for name, filename in {
    'epidemic': 'epidemic.py', 'spray-and-wait': 'spray_and_wait.py', 'prophet': 'prophet.py',
    'rapid_deadline': 'rapid_deadline.py',
}.items()}
VALID_WIFI_MODES = ("g", "ax2", "ax5", "ax")


def default_channel_for_wifi_mode(wifi_mode: str) -> int:
    """Return the default regulatory-valid channel for *wifi_mode*."""
    if wifi_mode == "ax5":
        return 36
    if wifi_mode == "ax":
        return 21
    return 5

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
    relay_policy: str = "honest"
    relay_probability: float = 0.0
    relay_delay_s: float = 0.0
    relay_targets: tuple[str, ...] | None = None
    static_topology: str = "line"
    propagation_exp: float = 3.2
    max_bundles_per_exchange: int = 64
    max_bytes_per_exchange: int = 1048576
    continuous_contact: bool = True
    legacy_vaccine_pruning: bool = False
    max_store_bundles: int = 0
    max_store_bytes: int = 0
    quorum_policy: str = "off"
    quorum_deadline: float = 60.0
    bundle_ttl: float = 900.0
    mobility_profile: str = "uniform"
    wifi_mode: str = "g"
    channel: int = 5
    bw_mhz: int = 20
    radio_model_version: int = 1
    radio_aggregate_limit: int = 16
    relay_through_settle: bool = False

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["log_dir"] = str(self.log_dir)
        data["byzantine_config"] = (
            str(self.byzantine_config) if self.byzantine_config is not None else None
        )
        return data

    def validate(self) -> None:
        if self.legacy_vaccine_pruning and (self.attack != "none" or self.byzantine_config is not None):
            raise ValueError("Legacy vaccine pruning is restricted to trusted no-attack benchmarks")
        if self.radio_model_version not in (1, 2):
            raise ValueError("--radio-model-version must be 1 or 2")
        if not 1 <= self.radio_aggregate_limit <= 64:
            raise ValueError("--radio-aggregate-limit must be in [1, 64]")
        if self.radio_model_version == 2 and self.wifi_mode != "ax5":
            raise ValueError("radio model v2 requires --wifi-mode ax5")
        if (not math.isfinite(self.propagation_exp)
                or not 2.0 <= self.propagation_exp <= 6.0):
            raise ValueError("--propagation-exp must be finite and in [2, 6]")
        if self.max_bundles_per_exchange < 1:
            raise ValueError("--max-bundles-per-exchange must be >= 1")
        if self.max_bytes_per_exchange < 1024:
            raise ValueError("--max-bytes-per-exchange must be >= 1024")
        if self.max_store_bundles < 0:
            raise ValueError("--max-store-bundles must be >= 0")
        if self.max_store_bytes < 0:
            raise ValueError("--max-store-bytes must be >= 0")
        if self.quorum_policy not in {"off", "deadline_only", "unauth_vaccine", "merge", "merge_prune", "full"}:
            raise ValueError("--quorum-policy unsupported")
        if self.quorum_deadline <= 0:
            raise ValueError("--quorum-deadline must be > 0")
        if self.mobility_profile not in {
            "uniform",
            "mixed_bimodal",
            "static_auth_mobile_client",
            "fast_auth_slow_client",
        }:
            raise ValueError("--mobility-profile unsupported")
        if self.wifi_mode not in VALID_WIFI_MODES:
            raise ValueError("--wifi-mode must be one of: g, ax2, ax5, ax")
        if self.bw_mhz not in {20, 40, 80}:
            raise ValueError("--bw-mhz must be one of: 20, 40, 80")
        if self.channel <= 0:
            raise ValueError(f"--channel {self.channel} is not valid for --wifi-mode {self.wifi_mode}")
        from mn_wifi.frequency import Frequency
        if Frequency(self.wifi_mode, self.channel).freq is None:
            raise ValueError(f"--channel {self.channel} is not valid for --wifi-mode {self.wifi_mode}")
        if self.wifi_mode == "ax" and self.medium == "adhoc":
            raise ValueError(
                "--wifi-mode ax (6 GHz) is not supported with --medium adhoc (IBSS); "
                "use --wifi-mode ax5 --channel 36 or --wifi-mode ax2"
            )
        from meshpay.attacks.relay_policy import RelayPolicyConfig
        RelayPolicyConfig(self.relay_policy, self.relay_probability, self.relay_delay_s, self.seed)
        if self.relay_through_settle and (
            self.attack != "relay" or self.attack_tpre or self.attack_tpost
            or self.attack_tatk != self.duration
        ):
            raise ValueError("--relay-through-settle requires a full-duration relay window with zero pre/post")
        if self.attack == "relay" and self.relay_policy == "honest":
            raise ValueError("--attack relay requires a non-honest --relay-policy")
        if self.attack != "relay" and self.relay_policy != "honest":
            raise ValueError("relay policy requires --attack relay")
        if self.relay_targets is not None:
            # Explicit user targets serve relay attacks and the matched E3
            # packet-loss control applied to the same node.
            if self.attack not in {"relay", "packetloss"} or not self.relay_targets or len(set(self.relay_targets)) != len(self.relay_targets):
                raise ValueError("--relay-targets requires a relay or packetloss attack and unique nonempty targets")
            if any(not name or not name.startswith("sta") for name in self.relay_targets):
                raise ValueError("--relay-targets must name user stations")
        if self.routing not in ROUTER_FILES:
            raise ValueError(f"unsupported routing protocol: {self.routing}")

        if self.medium not in {"adhoc", "mesh"}:
            raise ValueError("--medium must be one of: adhoc, mesh")
        from meshpay.experiments.benchmark.scenarios import STATIC_TOPOLOGIES
        if self.static_topology not in STATIC_TOPOLOGIES:
            raise ValueError("unsupported --static-topology")
        if self.static_topology == "c1_bridge_5" and (
                not self.no_mobility or self.clients != 2 or self.authorities != 3
                or self.medium != "adhoc"):
            raise ValueError("c1_bridge_5 requires static ad-hoc mode, two clients and three authorities")
        if self.static_topology == "compact_grid_24" and (
                not self.no_mobility or self.clients != 16 or self.authorities != 8
                or self.medium != "adhoc" or self.area_width < 42 or self.area_height < 32):
            raise ValueError("compact_grid_24 requires static ad-hoc mode, 16 clients, 8 authorities and area >= 42 x 32 m")
        if self.static_topology == "compact_grid_25" and (
                not self.no_mobility or self.clients != 21 or self.authorities != 4
                or self.medium != "adhoc" or self.area_width < 120 or self.area_height < 120):
            raise ValueError("compact_grid_25 requires static ad-hoc mode, 21 clients, 4 authorities and area >= 120 x 120 m")
        if self.static_topology == "compact_grid_28" and (
                not self.no_mobility or self.clients != 20 or self.authorities != 8
                or self.medium != "adhoc" or self.area_width < 180 or self.area_height < 120):
            raise ValueError("compact_grid_28 requires static ad-hoc mode, 20 clients, 8 authorities and area >= 180 x 120 m")
        if self.static_topology in {"bridge_28", "redundant_bridge_28"} and (
                not self.no_mobility or self.clients != 20 or self.authorities != 8
                or self.medium != "adhoc" or self.area_width < 200 or self.area_height < 160):
            raise ValueError(f"{self.static_topology} requires static ad-hoc mode, 20 clients, 8 authorities and area >= 200 x 160 m")
        if self.static_topology in {"redundant_diamond", "redundant_diamond_close", "bridge"} and (
                not self.no_mobility or self.clients != 3 or self.medium != "adhoc"):
            raise ValueError(f"{self.static_topology} requires static ad-hoc mode and exactly 3 clients")
        if self.static_topology == "range_boundary" and (
                not self.no_mobility or self.clients != 3 or self.authorities != 4
                or self.medium != "adhoc" or self.area_width < 160 or self.area_height < 60):
            raise ValueError("range_boundary requires static ad-hoc mode, 3 clients, 4 authorities and area >= 160 x 60 m")
        if self.static_topology == "sparse" and (not self.no_mobility or self.medium != "adhoc"):
            raise ValueError("sparse requires static ad-hoc mode")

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

        for name in ("node_range", "area_width", "area_height", "min_velocity", "max_velocity", "mobility_start"):
            if not math.isfinite(getattr(self, name)):
                raise ValueError(f"--{name.replace('_', '-')} must be finite")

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

        if self.attack not in {"none", "packetloss", "load", "packetloss-load", "authority-isolation", "relay"}:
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
