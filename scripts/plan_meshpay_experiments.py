#!/usr/bin/env python3
"""Expand E0–E4 declarations into an auditable seed-level run plan (no execution)."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from meshpay.benchmark.experiment_scenarios import REGISTRY, expand_experiment, resolve_config
from meshpay.benchmark.preflight import review_preflight
from meshpay.benchmark.run_artifacts import write_new_json


def parse_seeds(value: str) -> list[int]:
    try:
        seeds = [int(part.strip()) for part in value.split(",") if part.strip()]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("seeds must be comma-separated integers") from exc
    if not seeds or len(set(seeds)) != len(seeds):
        raise argparse.ArgumentTypeError("provide unique seed integers")
    return seeds


def build_plan(base: dict, experiments: list[str], seeds: list[int],
               profile: str = "legacy") -> dict:
    scenarios = [spec for experiment in experiments for spec in expand_experiment(experiment)]
    rows = []
    for spec in scenarios:
        for seed in seeds:
            config, blockers = resolve_config(base, spec, seed, profile=profile)
            canonical = json.dumps(config, sort_keys=True, separators=(",", ":"), allow_nan=False)
            fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
            rows.append({"scenario": spec.as_dict(), "seed": seed,
                         "pair_id": f"{spec.experiment}:{spec.topology}:{spec.mobility}:{seed}",
                         "run_id": f"{spec.scenario_id}_seed{seed}_{fingerprint[:10]}",
                         "config": config, "configuration_sha256": fingerprint,
                         "status": "BLOCKED" if blockers else "PLAN_ONLY",
                         "blockers": blockers,
                         "evidence_scope": "observed_payment_outcomes",
                         "limitations": ["continuous physical contact and residual capacity are not inferred from this plan"],
                         "execution": "not_started"})
    return {"schema_version": 1, "purpose": "conditional_liveness_seed_matrix_plan",
            "profile": profile,
            "experiments": experiments, "seeds": seeds, "independent_unit": "run_seed",
            "scenario_count": len(scenarios), "run_count": len(rows), "runs": rows,
            "scientific_results": None}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--experiments", default="E0,E1,E2,E3,E4")
    parser.add_argument("--profile", choices=("legacy", "scale28"), default="legacy")
    parser.add_argument("--seeds", required=True, type=parse_seeds)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    baseline = args.baseline.resolve()
    review = review_preflight(baseline)
    if review["preflight_status"] != "PASS":
        parser.error("baseline must pass benign preflight")
    experiments = [item.strip().upper() for item in args.experiments.split(",") if item.strip()]
    if not experiments or any(e not in {"E0", "E1", "E2", "E3", "E4"} for e in experiments):
        parser.error("experiments must be a comma-separated subset of E0,E1,E2,E3,E4")
    base = json.loads((baseline / "benchmark_config.json").read_text())
    plan = build_plan(base, experiments, args.seeds, profile=args.profile)
    plan["baseline_id"] = str(baseline)
    plan["baseline_preflight"] = review["preflight_status"]
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    write_new_json(output, plan)
    print(json.dumps({"plan": str(output), "scenario_count": plan["scenario_count"],
                      "run_count": plan["run_count"],
                      "plan_only": sum(r["status"] == "PLAN_ONLY" for r in plan["runs"]),
                      "blocked": sum(r["status"] == "BLOCKED" for r in plan["runs"]),
                      "scientific_results": None}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
