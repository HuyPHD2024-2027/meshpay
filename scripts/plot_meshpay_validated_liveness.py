#!/usr/bin/env python3
"""Plot deadline certification from validated independent real runs by claim scope."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import random
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def collect(run_dirs: list[Path], minimum_seeds: int = 5,
            claim: str = "scientific") -> dict[str, list[tuple[int, float]]]:
    if claim not in {"scientific", "observed_payment_outcomes"}:
        raise ValueError(f"unsupported claim: {claim}")
    groups: dict[str, list[tuple[int, float]]] = defaultdict(list)
    for run_dir in run_dirs:
        review = json.loads((run_dir / "scientific_validation.json").read_text())
        if claim == "scientific":
            if review.get("scientific_eligibility") != "PASS":
                raise ValueError(f"scientifically ineligible run: {run_dir}")
        assignment = json.loads((run_dir / "scenario_assignment.json").read_text())
        if claim != "scientific":
            from meshpay.benchmark.scientific_validation import review_experiment_run
            current = review_experiment_run(run_dir, assignment["experiment"])
            if (review.get("claim_eligibility", {}).get(claim) != "PASS"
                    or current.get("claim_eligibility", {}).get(claim) != "PASS"):
                raise ValueError(f"observed-outcome ineligible run: {run_dir}")
            if assignment["scenario_id"] == "e0_compact_static":
                workload = json.loads((run_dir / "e0_workload_review.json").read_text())
                if workload.get("status") != "CANDIDATE":
                    raise ValueError(f"E0 reference workload failed: {run_dir}")
        config = json.loads((run_dir / "benchmark_config.json").read_text())
        trace = json.loads((run_dir / "trace_review.json").read_text())
        if assignment.get("seed") != config.get("seed") or trace.get("trace_status") != "PASS":
            raise ValueError(f"scenario, seed, or trace mismatch: {run_dir}")
        value = trace.get("observations", {}).get("certification_probability")
        if not isinstance(value, (int, float)) or not 0 <= value <= 1:
            raise ValueError(f"unavailable deadline outcome: {run_dir}")
        groups[assignment["scenario_id"]].append((config["seed"], float(value)))
    if not groups or any(len(rows) < minimum_seeds or len({seed for seed, _ in rows}) != len(rows)
                         for rows in groups.values()):
        raise ValueError("each scenario needs at least five independent validated seeds")
    return groups


def bootstrap_interval(values: list[float], seed: int = 2026) -> tuple[float, float]:
    rng = random.Random(seed)
    means = sorted(statistics.mean(rng.choices(values, k=len(values))) for _ in range(2000))
    return means[49], means[1949]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--claim", choices=("scientific", "observed_payment_outcomes"),
                        default="scientific")
    args = parser.parse_args()
    groups = collect(args.run_dir, claim=args.claim)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    labels = sorted(groups)
    means = [statistics.mean(value for _, value in groups[label]) for label in labels]
    bounds = [bootstrap_interval([value for _, value in groups[label]]) for label in labels]
    fig, ax = plt.subplots(figsize=(max(6, len(labels) * 1.2), 4))
    ax.bar(labels, means, yerr=[[mean - lo for mean, (lo, hi) in zip(means, bounds)],
                                 [hi - mean for mean, (lo, hi) in zip(means, bounds)]], capsize=4)
    ax.set_ylabel("Certification by 120 s (per-run mean)")
    ax.set_title("Observed payment outcomes" if args.claim == "observed_payment_outcomes"
                 else "Validated conditional liveness")
    ax.set_ylim(0, 1)
    ax.tick_params(axis="x", rotation=35)
    fig.tight_layout()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=180)
    plt.close(fig)
    print(json.dumps({"figure": str(args.output), "claim": args.claim, "scenarios": labels,
                      "independent_runs": {key: len(rows) for key, rows in groups.items()}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
