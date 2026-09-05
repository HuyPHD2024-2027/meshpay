#!/usr/bin/env python3
"""Validate Byzantine matrix coverage and compute seed-level summaries."""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable


DEFAULT_METRICS = (
    "payment_confirmation_rate_percent",
    "payment_acceptance_rate_percent",
    "avg_time_to_quorum_ms",
    "backlog_at_restoration",
    "network_tx_bytes_per_second",
    "malicious_tx_bytes",
)


def load_rows(paths: Iterable[Path]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError(f"summary must contain a JSON list: {path}")
        rows.extend(dict(row) for row in data)
    return rows


def _condition_key(row: dict[str, Any]) -> tuple:
    return (
        row.get("param.attack", "none"),
        row.get("param.routing"),
        row.get("param.byzantine_config"),
        row.get("param.target_composition", "honest"),
        row.get("param.target_role", "both"),
    )


def _float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def summarize(
    rows: list[dict[str, Any]],
    metrics: Iterable[str] = DEFAULT_METRICS,
    expected_seeds: Iterable[int] | None = None,
) -> dict[str, Any]:
    metrics = tuple(metrics)
    grouped: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[_condition_key(row)].append(row)

    conditions: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    for key, group in sorted(grouped.items(), key=lambda item: str(item[0])):
        valid = [row for row in group if row.get("run_valid", row.get("exit_code") in (0, None))]
        for row in group:
            if row not in valid:
                invalid.append({"run_id": row.get("run_id"), "reason": "run_valid=false"})
        condition = {
            "attack": key[0],
            "routing": key[1],
            "byzantine_config": key[2],
            "target_composition": key[3],
            "target_role": key[4],
            "seed_count": len({row.get("param.seed") for row in valid}),
            "observed_seeds": sorted({row.get("param.seed") for row in valid}),
            "run_count": len(valid),
            "metrics": {},
        }
        if expected_seeds is not None:
            expected = sorted(set(int(seed) for seed in expected_seeds))
            condition["expected_seeds"] = expected
            condition["missing_seeds"] = [
                seed for seed in expected if seed not in condition["observed_seeds"]
            ]
        for metric in metrics:
            values = [value for row in valid if (value := _float(row.get(metric))) is not None]
            mean = sum(values) / len(values) if values else None
            if len(values) > 1:
                variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
                half_width = 1.96 * math.sqrt(variance / len(values))
            else:
                half_width = None
            condition["metrics"][metric] = {
                "n": len(values),
                "mean": mean,
                "ci95_low": mean - half_width if mean is not None and half_width is not None else mean,
                "ci95_high": mean + half_width if mean is not None and half_width is not None else mean,
                "note": "95% normal approximation over independent seeds; payments are not replicates.",
            }
        conditions.append(condition)

    return {
        "schema_version": 1,
        "input_rows": len(rows),
        "valid_rows": sum(item["run_count"] for item in conditions),
        "invalid_rows": len(invalid),
        "conditions": conditions,
        "invalid_runs": invalid,
    }


def write_outputs(result: dict[str, Any], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    csv_path = output.with_suffix(".csv")
    rows = []
    for condition in result["conditions"]:
        base = {key: condition[key] for key in (
            "attack", "routing", "byzantine_config", "target_composition", "target_role",
            "seed_count", "observed_seeds", "expected_seeds", "missing_seeds", "run_count",
        )}
        for metric, values in condition["metrics"].items():
            rows.append({**base, "metric": metric, **values})
    if rows:
        with csv_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=sorted(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-seeds", default="")
    args = parser.parse_args()
    expected = (
        [int(item) for item in args.expected_seeds.split(",") if item.strip()]
        if args.expected_seeds else None
    )
    write_outputs(summarize(load_rows(args.summary), expected_seeds=expected), args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
