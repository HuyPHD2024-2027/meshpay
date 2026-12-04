"""Deterministic, actor-aware target selection for benchmark meshpay.attacks."""

from __future__ import annotations

import hashlib
import random
from typing import Any, Mapping, Sequence


TARGET_COMPOSITIONS = {"honest", "byzantine", "mixed"}
TARGET_ROLES = {"user", "authority", "both"}


def _stable_seed(seed: int, label: str) -> int:
    digest = hashlib.sha256(f"{int(seed)}:{label}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def parse_count(value: str | int, population: int) -> int:
    text = str(value).strip().lower()
    if text == "auto":
        return max(0, population // 3)
    if text == "all":
        return population
    count = int(value)
    if count < 0:
        raise ValueError("attack target count must be auto, all, or non-negative")
    return min(count, population)


def actor_catalog(
    user_names: Sequence[str],
    authority_names: Sequence[str],
    byzantine_metadata: Mapping[str, Any],
) -> list[dict[str, str]]:
    byzantine_users = set(byzantine_metadata.get("users", {}).get("byzantine", ()))
    byzantine_authorities = set(
        byzantine_metadata.get("authorities", {}).get("byzantine", ())
    )
    return [
        {
            "name": str(name),
            "role": "user",
            "actor_class": "byzantine" if name in byzantine_users else "honest",
        }
        for name in user_names
    ] + [
        {
            "name": str(name),
            "role": "authority",
            "actor_class": "byzantine" if name in byzantine_authorities else "honest",
        }
        for name in authority_names
    ]


def select_actor_targets(
    catalog: Sequence[Mapping[str, str]],
    *,
    composition: str,
    role: str,
    target_count: str | int,
    seed: int,
    label: str = "attack",
) -> dict[str, Any]:
    """Resolve a class/role-constrained target set.

    Mixed means a balanced selection with both classes represented. Odd target
    counts assign the extra slot deterministically from the run seed.
    """
    composition = str(composition).strip().lower()
    role = str(role).strip().lower()
    if composition not in TARGET_COMPOSITIONS:
        raise ValueError(f"target composition must be one of {sorted(TARGET_COMPOSITIONS)}")
    if role not in TARGET_ROLES:
        raise ValueError(f"target role must be one of {sorted(TARGET_ROLES)}")

    eligible = [
        dict(row) for row in catalog
        if role == "both" or row.get("role") == role
    ]
    if not eligible:
        raise ValueError(f"no actors are eligible for target role {role}")

    pools = {
        actor_class: [row for row in eligible if row.get("actor_class") == actor_class]
        for actor_class in ("honest", "byzantine")
    }
    rng = random.Random(_stable_seed(seed, label))
    for actor_class in pools:
        rng.shuffle(pools[actor_class])

    requested = {"honest": 0, "byzantine": 0}
    if composition in {"honest", "byzantine"}:
        if not pools[composition] and str(target_count).strip() != "0":
            raise ValueError(f"no {composition} {role} actors are available for targeting")
        count = parse_count(target_count, len(pools[composition]))
        requested[composition] = count
    else:
        if not pools["honest"] or not pools["byzantine"]:
            raise ValueError(f"mixed targeting requires both honest and byzantine {role} actors to be present")
        count = parse_count(target_count, len(eligible))
        if count == 1:
            raise ValueError("mixed targeting requires at least two targets")
        requested["honest"] = count // 2
        requested["byzantine"] = count // 2
        if count % 2:
            extra = ("honest", "byzantine")[rng.randrange(2)]
            requested[extra] += 1

        if requested["honest"] > len(pools["honest"]):
            deficit = requested["honest"] - len(pools["honest"])
            requested["honest"] = len(pools["honest"])
            requested["byzantine"] = min(len(pools["byzantine"]), requested["byzantine"] + deficit)
        elif requested["byzantine"] > len(pools["byzantine"]):
            deficit = requested["byzantine"] - len(pools["byzantine"])
            requested["byzantine"] = len(pools["byzantine"])
            requested["honest"] = min(len(pools["honest"]), requested["honest"] + deficit)

    for actor_class, required in requested.items():
        available = len(pools[actor_class])
        if required > available:
            raise ValueError(
                f"requested {required} {actor_class} {role} targets but only "
                f"{available} are available"
            )

    selected = (
        pools["honest"][:requested["honest"]]
        + pools["byzantine"][:requested["byzantine"]]
    )
    rng.shuffle(selected)
    realized = {
        actor_class: sum(row["actor_class"] == actor_class for row in selected)
        for actor_class in ("honest", "byzantine")
    }
    return {
        "selection": "actor_aware_deterministic",
        "seed": int(seed),
        "label": label,
        "target_composition": composition,
        "target_role": role,
        "requested_target_count": target_count,
        "selected_target_count": len(selected),
        "requested_composition": requested,
        "realized_composition": realized,
        "eligible_count": len(eligible),
        "targets": [row["name"] for row in selected],
        "target_records": selected,
    }


def classify_names(
    names: Sequence[str], catalog: Sequence[Mapping[str, str]]
) -> list[dict[str, str]]:
    by_name = {str(row["name"]): dict(row) for row in catalog}
    unknown = sorted(set(names) - set(by_name))
    if unknown:
        raise ValueError(f"unknown attack targets: {', '.join(unknown)}")
    return [by_name[str(name)] for name in names]


def composition_of(records: Sequence[Mapping[str, str]]) -> dict[str, int]:
    return {
        actor_class: sum(row.get("actor_class") == actor_class for row in records)
        for actor_class in ("honest", "byzantine")
    }
