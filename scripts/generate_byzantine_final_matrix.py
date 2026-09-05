#!/usr/bin/env python3
"""Generate deterministic configuration files for the Task 07 study matrix."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "configs" / "byzantine_final_matrix"

USERS = (
    ("u00", 0.00),
    ("u10", 0.10),
    ("u25", 0.25),
    ("u34", 0.34),
    ("u50", 0.50),
    ("u75", 0.75),
)
AUTHORITY_REGIMES = (
    ("a00", 0),
    ("a12p5", 1),
    ("a25", 2),
    ("a37p5", 3),
    ("a50", 4),
)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def base(*, user_selection: dict[str, Any], authority_selection: dict[str, Any],
         user_profile: dict[str, Any], authority_profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "seed": 21,
        "users": {"selection": user_selection, "profile": user_profile},
        "authorities": {"selection": authority_selection, "profile": authority_profile},
    }


def generate(output: Path) -> dict[str, Any]:
    output.mkdir(parents=True, exist_ok=True)
    honest_user = {"behavior": "honest"}
    honest_authority = {"behavior": "honest"}
    user_configs: list[str] = []
    authority_configs: list[str] = []

    for label, fraction in USERS:
        path = output / f"user_{label}.json"
        write_json(path, base(
            user_selection={"fraction": fraction},
            authority_selection={"count": 0},
            user_profile={
                "behavior": "replay", "activation": "always", "probability": 1.0,
                "parameters": {"replay_count": 1},
            } if fraction else honest_user,
            authority_profile=honest_authority,
        ))
        user_configs.append(str(path))

    for behavior in ("silent", "equivocate"):
        for label, count in AUTHORITY_REGIMES:
            path = output / f"authority_{behavior}_{label}.json"
            write_json(path, base(
                user_selection={"count": 0},
                authority_selection={"count": count},
                user_profile=honest_user,
                authority_profile={
                    "behavior": behavior, "activation": "always", "probability": 1.0,
                    "parameters": {"collusion_group": f"task07-{behavior}-{label}"},
                } if count else honest_authority,
            ))
            authority_configs.append(str(path))

    interaction_path = output / "interaction_below_bound.json"
    write_json(interaction_path, base(
        user_selection={"count": 2},
        authority_selection={"count": 2},
        user_profile={
            "behavior": "replay", "activation": "always", "probability": 1.0,
            "parameters": {"replay_count": 1},
        },
        authority_profile={
            "behavior": "silent", "activation": "always", "probability": 1.0,
            "parameters": {"collusion_group": "task07-interaction-below-bound"},
        },
    ))

    manifest = {
        "schema_version": 1,
        "topology": {
            "clients": 8,
            "authorities": 8,
            "range": 1000,
            "medium": "mesh",
            "mobility": "disabled",
            "payment_rate": 2,
            "duration": 60,
            "warmup": 5,
            "settle_time": 30,
            "seeds": [21, 22, 23, 24, 25],
            "routers": ["epidemic", "spray-and-wait", "prophet"],
        },
        "studies": {
            "user_scaling": {"configs": user_configs, "expected_runs": 90},
            "authority_threshold": {"configs": authority_configs, "expected_runs": 150},
            "attack_interaction": {
                "config": str(interaction_path),
                "attacks": ["packetloss", "authority-isolation", "load"],
                "target_compositions": ["honest", "byzantine", "mixed"],
                "expected_runs": 135,
            },
        },
        "total_expected_runs": 375,
        "note": (
            "For eight equal-weight authorities: 0, 1, 2, 3, and 4 selected "
            "authorities initially correspond to 0%, 12.5%, 25%, 37.5%, and 50% "
            "Byzantine authority weight. Resolved metadata remains authoritative "
            "after dynamic epoch weight updates."
        ),
    }
    write_json(output / "manifest.json", manifest)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    manifest = generate(args.output.resolve())
    print(json.dumps({
        "output": str(args.output.resolve()),
        "total_expected_runs": manifest["total_expected_runs"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
