"""Declarative E0–E4 scenario definitions; values are requests, not results."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import Any

SPEED_BANDS = {"static": None, "low": (0.5, 2.0), "medium": (3.0, 5.0), "high": (8.0, 12.0)}


@dataclass(frozen=True)
class ScenarioSpec:
    scenario_id: str
    experiment: str
    topology: str
    mobility: str
    attack: str = "none"
    relay_policy: str = "honest"
    relay_count: int = 0
    authority_weights: str = "equal_frozen"
    deadline_s: int = 120
    drop_probability: float | None = None
    delay_s: float | None = None
    notes: str = ""

    def __post_init__(self):
        if self.experiment not in {"E0", "E1", "E2", "E3", "E4"}:
            raise ValueError("experiment must be E0 through E4")
        if self.topology not in {"compact", "bridge", "redundant_bridge", "sparse"}:
            raise ValueError("unsupported topology class")
        if self.mobility not in {"static", "low", "medium", "high"}:
            raise ValueError("unsupported mobility band")
        if self.attack not in {"none", "relay", "packetloss"}:
            raise ValueError("unsupported attack class")
        if not 0 <= self.relay_count <= 2 or self.deadline_s not in {60, 120, 300}:
            raise ValueError("relay count or deadline outside registered values")
        if self.attack == "none" and (self.relay_count or self.relay_policy != "honest"):
            raise ValueError("benign scenarios cannot declare a relay policy or target")
        if self.attack == "relay" and (self.relay_count < 1 or self.relay_policy == "honest"):
            raise ValueError("relay scenarios need a non-honest policy and at least one target")
        if self.attack == "packetloss" and self.relay_count:
            raise ValueError("packet-loss controls do not select Byzantine relays")
        if self.relay_policy == "probabilistic_drop" and (
                self.drop_probability is None or not 0 <= self.drop_probability <= 1):
            raise ValueError("probabilistic_drop requires drop_probability in [0,1]")
        if self.relay_policy == "delay" and (self.delay_s is None or self.delay_s < 0):
            raise ValueError("delay policy requires nonnegative delay_s")

    def as_dict(self) -> dict[str, Any]:
        return {key: value for key, value in self.__dict__.items()}


E0 = (
    ScenarioSpec("e0_compact_static", "E0", "compact", "static",
                 notes="Select non-saturating reference workload after real calibration."),
    ScenarioSpec("e0_sparse_static", "E0", "sparse", "static",
                 notes="Sparse stress case; not sole attack reference."),
)
E1 = tuple(ScenarioSpec(f"e1_{speed}", "E1", "compact", speed) for speed in
           ("static", "low", "medium", "high"))
E2 = tuple(ScenarioSpec(f"e2_{topology}_{placement}", "E2", topology, "static",
                        attack="relay", relay_policy="drop_all", relay_count=1,
                        notes=f"{placement} user relay; fixed pre-attack topology selector")
           for topology in ("bridge", "redundant_bridge")
           for placement in ("random", "strategic"))
E3 = tuple(ScenarioSpec(f"e3_{policy}", "E3", "bridge", "static", attack="relay",
                        relay_policy=policy, relay_count=1,
                        drop_probability=probability, delay_s=delay)
           for policy, probability, delay in (
               ("drop_transfer_order", None, None),
               ("drop_signed_transfer_order", None, None),
               ("probabilistic_drop", 0.5, None), ("delay", None, 5.0))) + (
    ScenarioSpec("e3_packetloss_control", "E3", "bridge", "static", attack="packetloss"),)
E4 = tuple(ScenarioSpec(f"e4_{mobility}_{count}", "E4", "redundant_bridge", mobility,
                        attack="relay" if count else "none",
                        relay_policy="drop_all" if count else "honest", relay_count=count)
           for mobility, count in product(("static", "low", "medium", "high"), (0, 1, 2)))

REGISTRY = {spec.scenario_id: spec for spec in E0 + E1 + E2 + E3 + E4}


def resolve_config(base: dict[str, Any], spec: ScenarioSpec, seed: int,
                   profile: str = "legacy") -> tuple[dict[str, Any], list[str]]:
    """Apply only supported factors; return explicit blockers for the rest."""
    if profile not in {"legacy", "scale28"}:
        raise ValueError(f"unsupported experiment profile: {profile}")
    config = dict(base)
    blockers: list[str] = []
    scaled = profile == "scale28"
    if spec.topology == "compact":
        static = spec.mobility == "static"
        config.update(clients=20 if scaled else 21, authorities=8 if scaled else 4,
                      medium="adhoc", area_width=180.0 if scaled else 120.0,
                      area_height=120.0,
                      no_mobility=static,
                      static_topology=("compact_grid_28" if scaled else "compact_grid_25")
                      if static else "line")
    elif spec.topology == "redundant_bridge":
        config.update(clients=20 if scaled else 3, authorities=8 if scaled else config.get("authorities", 4),
                      medium="adhoc", area_width=200.0,
                      area_height=160.0 if scaled else 200.0,
                      no_mobility=spec.mobility == "static",
                      static_topology=("redundant_bridge_28" if scaled else
                                       "redundant_diamond_close" if float(config.get("node_range", 80)) <= 30
                                       else "redundant_diamond") if spec.mobility == "static" else "line")
        if spec.mobility != "static" and not scaled:
            blockers.append("mobile redundant bridge has no verified alternate-path layout")
    elif spec.topology == "bridge":
        config.update(clients=20 if scaled else 3, authorities=8 if scaled else config.get("authorities", 4),
                      medium="adhoc", area_width=200.0,
                      area_height=160.0 if scaled else 200.0,
                      no_mobility=spec.mobility == "static",
                      static_topology="bridge_28" if scaled else "bridge")
        if spec.mobility != "static":
            blockers.append("bridge topology requires static layout")
    elif spec.topology == "sparse":
        if scaled:
            config.update(clients=20, authorities=8)
        required_width = 10 + ((config.get("clients", 2) + config.get("authorities", 4) - 1) * 60) + 40
        config.update(medium="adhoc", no_mobility=spec.mobility == "static",
                      static_topology="sparse",
                      area_width=max(float(config.get("area_width", 200.0)), float(required_width)))
        if spec.mobility != "static":
            blockers.append("sparse topology requires static layout")
    else:
        blockers.append(f"topology={spec.topology} has no verified implementation")
    speed = SPEED_BANDS[spec.mobility]
    if speed is not None:
        config.update(no_mobility=False, min_velocity=speed[0], max_velocity=speed[1])
    config["seed"] = int(seed)
    config["attack"] = spec.attack
    config["relay_policy"] = spec.relay_policy
    config["relay_probability"] = spec.drop_probability or 0.0
    config["relay_delay_s"] = spec.delay_s or 0.0
    config["attack_target_count"] = str(spec.relay_count or config.get("attack_target_count", "1"))
    if spec.attack != "none":
        config["attack_tpre"], config["attack_tatk"], config["attack_tpost"] = 60.0, 180.0, 120.0
        config["duration"] = max(float(config["duration"]), 360.0)
    elif spec.experiment in {"E2", "E3", "E4"}:
        config["duration"] = max(float(config.get("duration", 360.0)), 360.0)
    config["target_role"] = "user"
    config["target_composition"] = "honest"
    config["relay_targets"] = None
    if spec.attack == "packetloss":
        config["attack"] = "packetloss"
        config["attack_loss_probability"] = 0.5
        config["target_role"] = "user"
    if spec.authority_weights != "equal_frozen":
        blockers.append("only equal epoch weights are registered")
    expected_clients = 20 if scaled else 3
    if spec.topology in {"bridge", "redundant_bridge"} and config.get("clients") != expected_clients:
        blockers.append(f"{spec.topology} requires {expected_clients} users")
    if spec.deadline_s != 120:
        blockers.append("runner currently validates only the 120 s trace horizon")
    return config, sorted(set(blockers))


def expand_experiment(experiment: str) -> list[ScenarioSpec]:
    experiment = experiment.upper()
    if experiment not in {"E0", "E1", "E2", "E3", "E4"}:
        raise ValueError("experiment must be E0 through E4")
    return [spec for spec in REGISTRY.values() if spec.experiment == experiment]
