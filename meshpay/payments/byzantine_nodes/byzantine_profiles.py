"""Configuration and deterministic assignment for Byzantine MeshPay actors."""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import random
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Sequence


class ActorRole(str, Enum):
    USER = "user"
    AUTHORITY = "authority"


class ActivationPhase(str, Enum):
    ALWAYS = "always"
    PRE_ATTACK = "pre_attack"
    DURING_ATTACK = "during_attack"
    POST_ATTACK = "post_attack"


class UserBehavior(str, Enum):
    HONEST = "honest"
    DOUBLE_SPEND = "double_spend"
    REPLAY = "replay"
    INVALID_SIGNATURE = "invalid_signature"
    OVERSPEND = "overspend"
    WITHHOLD_CONFIRMATION = "withhold_confirmation"
    FLOOD = "flood"


class AuthorityBehavior(str, Enum):
    HONEST = "honest"
    SILENT = "silent"
    SELECTIVE_WITHHOLD = "selective_withhold"
    DELAY = "delay"
    EQUIVOCATE = "equivocate"
    SIGN_INVALID = "sign_invalid"
    STALE_EPOCH = "stale_epoch"
    CORRUPT_VOTE = "corrupt_vote"


_ROLE_BEHAVIORS = {
    ActorRole.USER: {item.value for item in UserBehavior},
    ActorRole.AUTHORITY: {item.value for item in AuthorityBehavior},
}


@dataclass(frozen=True)
class ActorProfile:
    role: ActorRole
    behavior: str
    activation: ActivationPhase = ActivationPhase.ALWAYS
    probability: float = 1.0
    delay_seconds: float = 0.0
    rate_per_second: float = 0.0
    parameters: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        role = ActorRole(self.role)
        activation = ActivationPhase(self.activation)
        object.__setattr__(self, "role", role)
        object.__setattr__(self, "activation", activation)
        if self.behavior not in _ROLE_BEHAVIORS[role]:
            raise ValueError(f"unsupported {role.value} behavior: {self.behavior}")
        if not 0.0 <= float(self.probability) <= 1.0:
            raise ValueError("behavior probability must be between 0 and 1")
        if float(self.delay_seconds) < 0.0 or float(self.rate_per_second) < 0.0:
            raise ValueError("delay and rate must be non-negative")

    @classmethod
    def from_dict(cls, role: ActorRole, data: Mapping[str, Any] | None) -> "ActorProfile":
        data = dict(data or {})
        default_behavior = UserBehavior.HONEST.value if role is ActorRole.USER else AuthorityBehavior.HONEST.value
        return cls(
            role=role,
            behavior=str(data.get("behavior", default_behavior)),
            activation=ActivationPhase(str(data.get("activation", ActivationPhase.ALWAYS.value))),
            probability=float(data.get("probability", 1.0)),
            delay_seconds=float(data.get("delay_seconds", 0.0)),
            rate_per_second=float(data.get("rate_per_second", 0.0)),
            parameters=dict(data.get("parameters", {})),
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["role"] = self.role.value
        data["activation"] = self.activation.value
        data["parameters"] = dict(self.parameters)
        return data


@dataclass(frozen=True)
class SelectionSpec:
    names: tuple[str, ...] = ()
    count: int | None = None
    fraction: float | None = None

    def __post_init__(self) -> None:
        selectors = int(bool(self.names)) + int(self.count is not None) + int(self.fraction is not None)
        if selectors > 1:
            raise ValueError("use only one of names, count, or fraction")
        if self.count is not None and self.count < 0:
            raise ValueError("actor count must be non-negative")
        if self.fraction is not None and not 0.0 <= self.fraction <= 1.0:
            raise ValueError("actor fraction must be between 0 and 1")
        if len(self.names) != len(set(self.names)):
            raise ValueError("actor names must be unique")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "SelectionSpec":
        data = dict(data or {})
        raw_names = data.get("names", ())
        if isinstance(raw_names, str):
            raw_names = [name.strip() for name in raw_names.split(",") if name.strip()]
        return cls(
            names=tuple(str(name) for name in raw_names),
            count=int(data["count"]) if data.get("count") is not None else None,
            fraction=float(data["fraction"]) if data.get("fraction") is not None else None,
        )

    def requested(self) -> dict[str, Any]:
        if self.names:
            return {"mode": "names", "value": list(self.names)}
        if self.count is not None:
            return {"mode": "count", "value": self.count}
        return {"mode": "fraction", "value": self.fraction or 0.0}


def _seed_for(seed: int, label: str) -> int:
    digest = hashlib.sha256(f"{int(seed)}:{label}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def actor_seed(seed: int, role: ActorRole | str, actor_name: str) -> int:
    """Return a stable per-actor seed independent of Python hash randomization."""
    return _seed_for(seed, f"{ActorRole(role).value}:{actor_name}")


def _validate_candidates(candidates: Sequence[str]) -> tuple[str, ...]:
    names = tuple(str(name) for name in candidates)
    if len(names) != len(set(names)):
        raise ValueError("candidate actor names must be unique")
    return names


def select_actor_names(candidates: Sequence[str], spec: SelectionSpec, seed: int, label: str) -> tuple[str, ...]:
    names = _validate_candidates(candidates)
    if spec.names:
        unknown = sorted(set(spec.names) - set(names))
        if unknown:
            raise ValueError(f"unknown {label} actors: {', '.join(unknown)}")
        return tuple(spec.names)
    count = spec.count
    if count is None:
        count = int(math.ceil((spec.fraction or 0.0) * len(names)))
    if count > len(names):
        raise ValueError(f"requested {count} {label} actors but only {len(names)} exist")
    shuffled = list(names)
    random.Random(_seed_for(seed, label)).shuffle(shuffled)
    return tuple(shuffled[:count])


def select_weighted_authorities(
    candidates: Sequence[str],
    weights: Mapping[str, int],
    spec: SelectionSpec,
    seed: int,
) -> tuple[str, ...]:
    names = _validate_candidates(candidates)
    missing = [name for name in names if name not in weights]
    if missing:
        raise ValueError(f"missing authority weights: {', '.join(missing)}")
    total = sum(int(weights[name]) for name in names)
    if total <= 0:
        raise ValueError("total authority weight must be positive")
    if spec.names or spec.count is not None:
        return select_actor_names(names, spec, seed, "authority")
    target = float(spec.fraction or 0.0)
    if not names or target == 0.0:
        return ()

    seeded = list(names)
    random.Random(_seed_for(seed, "authority-weight")).shuffle(seeded)
    rank = {name: index for index, name in enumerate(seeded)}
    if len(names) <= 16:
        subsets = (
            subset
            for size in range(len(names) + 1)
            for subset in itertools.combinations(names, size)
        )
        return min(
            subsets,
            key=lambda subset: (
                abs(sum(int(weights[name]) for name in subset) / total - target),
                len(subset),
                tuple(sorted(rank[name] for name in subset)),
            ),
        )

    ordered = sorted(names, key=lambda name: (-int(weights[name]), rank[name]))
    chosen: list[str] = []
    chosen_weight = 0
    for name in ordered:
        before = abs(chosen_weight / total - target)
        after = abs((chosen_weight + int(weights[name])) / total - target)
        if after <= before:
            chosen.append(name)
            chosen_weight += int(weights[name])
    return tuple(chosen)


@dataclass(frozen=True)
class ByzantinePlan:
    user_selection: SelectionSpec = field(default_factory=SelectionSpec)
    authority_selection: SelectionSpec = field(default_factory=SelectionSpec)
    user_profile: ActorProfile = field(
        default_factory=lambda: ActorProfile(ActorRole.USER, UserBehavior.HONEST.value)
    )
    authority_profile: ActorProfile = field(
        default_factory=lambda: ActorProfile(ActorRole.AUTHORITY, AuthorityBehavior.HONEST.value)
    )
    seed: int | None = None
    authority_stakes: Mapping[str, int] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "ByzantinePlan":
        data = dict(data or {})
        users = dict(data.get("users", {}))
        authorities = dict(data.get("authorities", {}))
        raw_stakes = dict(authorities.get("stakes", data.get("stakes", {})))
        authority_stakes = {str(k): int(v) for k, v in raw_stakes.items()}
        return cls(
            user_selection=SelectionSpec.from_dict(users.get("selection")),
            authority_selection=SelectionSpec.from_dict(authorities.get("selection")),
            user_profile=ActorProfile.from_dict(ActorRole.USER, users.get("profile")),
            authority_profile=ActorProfile.from_dict(ActorRole.AUTHORITY, authorities.get("profile")),
            seed=int(data["seed"]) if data.get("seed") is not None else None,
            authority_stakes=authority_stakes,
        )

    def resolve(
        self,
        user_names: Sequence[str],
        authority_names: Sequence[str],
        authority_weights: Mapping[str, int],
        run_seed: int,
    ) -> dict[str, Any]:
        seed = self.seed if self.seed is not None else int(run_seed)
        byzantine_users = select_actor_names(user_names, self.user_selection, seed, "user")
        byzantine_authorities = select_weighted_authorities(
            authority_names, authority_weights, self.authority_selection, seed
        )
        total_weight = sum(int(authority_weights[name]) for name in authority_names)
        byzantine_weight = sum(int(authority_weights[name]) for name in byzantine_authorities)
        return {
            "schema_version": 1,
            "seed": seed,
            "behavior_implementation": {
                "users": "implemented",
                "authorities": "implemented",
            },
            "users": {
                "requested": self.user_selection.requested(),
                "profile": self.user_profile.to_dict(),
                "byzantine": list(byzantine_users),
                "honest": [name for name in user_names if name not in byzantine_users],
                "count": len(byzantine_users),
                "population": len(user_names),
                "fraction": len(byzantine_users) / len(user_names) if user_names else 0.0,
                "actors": {
                    name: {
                        "seed": actor_seed(seed, ActorRole.USER, name),
                        "profile": self.user_profile.to_dict(),
                    }
                    for name in byzantine_users
                },
            },
            "authorities": {
                "requested": self.authority_selection.requested(),
                "profile": self.authority_profile.to_dict(),
                "byzantine": list(byzantine_authorities),
                "honest": [name for name in authority_names if name not in byzantine_authorities],
                "count": len(byzantine_authorities),
                "population": len(authority_names),
                "fraction": len(byzantine_authorities) / len(authority_names) if authority_names else 0.0,
                "weights": {name: int(authority_weights[name]) for name in authority_names},
                "byzantine_weight_units": byzantine_weight,
                "total_weight_units": total_weight,
                "byzantine_weight_fraction": byzantine_weight / total_weight if total_weight else 0.0,
                "actors": {
                    name: {
                        "seed": actor_seed(seed, ActorRole.AUTHORITY, name),
                        "profile": self.authority_profile.to_dict(),
                        "weight_units": int(authority_weights[name]),
                    }
                    for name in byzantine_authorities
                },
            },
        }


def load_byzantine_plan(path: str | Path | None) -> ByzantinePlan:
    if path is None:
        return ByzantinePlan()
    config_path = Path(path)
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"Byzantine config does not exist: {config_path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid Byzantine config JSON: {config_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Byzantine config root must be a JSON object")
    return ByzantinePlan.from_dict(data)
