"""Compile declarative E0–E4 scenarios to benchmark runs with paired control targets."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from meshpay.benchmark.experiment_scenarios import REGISTRY, ScenarioSpec, resolve_config
from meshpay.benchmark.relay_placement import control_relay_placement


def e0_workload_override(config: dict[str, Any], spec: ScenarioSpec, *,
                         payment_rate: float | None = None,
                         duration: float | None = None) -> dict[str, Any]:
    """Keep workload calibration explicit and limited to benign E0 runs."""
    if payment_rate is None and duration is None:
        return config
    if spec.experiment != "E0" or spec.attack != "none":
        raise ValueError("workload overrides require a benign E0 scenario")
    updated = dict(config)
    for name, value in (("payment_rate", payment_rate), ("duration", duration)):
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
            updated[name] = float(value)
    return updated


def review_e0_reference_workload(config: dict[str, Any], report: dict[str, Any],
                                 trace: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    """Assess whether a benign compact E0 run is a reference-rate candidate.

    A calibration run remains useful evidence when it fails these checks; the
    result is separate from protocol validity and from physical capacity.
    """
    traffic_end = report["timing"]["traffic_ended_at"]
    created = {e["order_id"]: e["time"] for e in events if e.get("event") == "payment_created"}
    confirmed = {e["order_id"]: e["time"] for e in events if e.get("event") == "confirmation_created"}
    accepted = {e["order_id"]: e["time"] for e in events if e.get("event") == "payment_accepted"}
    count = len(created)
    backlog_at_stop = sum(start <= traffic_end and (order not in confirmed or confirmed[order] > traffic_end)
                          for order, start in created.items())
    observed = trace.get("observations", {})
    by_deadline = observed.get("certified_by_deadline")
    duration = traffic_end - report["timing"]["started_at"]
    bins = report["payment_metrics"]["time_bins_10s"]
    middle_queue = [row["outstanding_payments"] for row in bins
                    if duration / 3 <= (row["relative_start_s"] + row["relative_end_s"]) / 2
                    < 2 * duration / 3]
    late_queue = [row["outstanding_payments"] for row in bins
                  if 2 * duration / 3 <= (row["relative_start_s"] + row["relative_end_s"]) / 2
                  <= duration]
    middle_mean = sum(middle_queue) / len(middle_queue) if middle_queue else None
    late_mean = sum(late_queue) / len(late_queue) if late_queue else None
    checks = {
        "trace_pass": trace.get("trace_status") == "PASS",
        "deadline_horizon": trace.get("checks", {}).get("deadline_observation_tail") is True,
        "nontrivial_workload": count >= 10,
        "deadline_completion_at_least_95_percent": isinstance(by_deadline, int)
        and count > 0 and by_deadline / count >= 0.95,
        "non_growing_late_queue": middle_mean is not None and late_mean is not None
        and late_mean <= middle_mean + 1,
        "run_end_acceptance_at_least_95_percent": count > 0 and len(accepted) / count >= 0.95,
        "raw_count_agreement": count == report["payment_metrics"]["summary"]["payments_created"]
        and len(confirmed) == report["payment_metrics"]["summary"]["payments_confirmed"]
        and len(accepted) == report["payment_metrics"]["summary"]["payments_accepted"],
    }
    tail_start = traffic_end - 60
    tail_confirmed = sum(tail_start <= timestamp <= traffic_end for timestamp in confirmed.values())
    return {
        "status": "CANDIDATE" if all(checks.values()) else "NOT_REFERENCE",
        "checks": checks,
        "measurements": {"payments_created": count, "certified_by_120s": by_deadline,
                         "payments_confirmed_by_run_end": len(confirmed),
                         "payments_accepted_by_run_end": len(accepted),
                         "unconfirmed_at_traffic_stop": backlog_at_stop,
                         "middle_third_mean_outstanding": middle_mean,
                         "late_third_mean_outstanding": late_mean,
                         "last_60s_traffic_window_confirmed_tps": tail_confirmed / 60,
                         "offered_payment_rate": config["payment_rate"]},
        "scope": "application workload reference candidate; not physical spare capacity or full scientific eligibility",
    }


def scenario_assignment(spec: ScenarioSpec, seed: int,
                        control_dir: Path | None = None,
                        profile: str = "legacy") -> dict[str, Any]:
    return {
        "scenario_id": spec.scenario_id,
        "experiment": spec.experiment,
        "topology": spec.topology,
        "mobility": spec.mobility,
        "attack": spec.attack,
        "relay_policy": spec.relay_policy,
        "relay_count": spec.relay_count,
        "seed": int(seed),
        "pair_id": f"{spec.topology}:{spec.mobility}:{seed}",
        "paired_control_id": str(Path(control_dir).resolve()) if control_dir else None,
        "profile": profile,
    }


def compile_scenario_config(base_config: dict[str, Any], spec: ScenarioSpec, seed: int,
                            control_dir: Path | None = None,
                            profile: str = "legacy") -> tuple[dict[str, Any], dict[str, Any] | None, list[str]]:
    """Compile a scenario specification into an executable benchmark configuration.

    Attack runs resolve their target relays from the paired benign control run
    (static runs via the sampled cut graph; mobile runs via observed transit exposure).
    """
    config, blockers = resolve_config(base_config, spec, seed, profile=profile)
    placement: dict[str, Any] | None = None

    if spec.attack != "none":
        if control_dir is None:
            blockers.append("attack scenario requires a paired benign control run directory")
        else:
            control_path = Path(control_dir)
            if not control_path.is_dir() or not (control_path / "benchmark_config.json").is_file():
                blockers.append(f"control directory invalid or missing benchmark_config: {control_dir}")
            else:
                try:
                    control_config = json.loads((control_path / "benchmark_config.json").read_text())
                    if profile == "scale28":
                        pair_fields = ("clients", "authorities", "medium", "node_range",
                                       "area_width", "area_height", "no_mobility",
                                       "static_topology", "seed", "routing", "payment_rate",
                                       "duration", "weight_epoch_size", "min_velocity",
                                       "max_velocity", "mobility_start")
                        mismatched = [field for field in pair_fields
                                      if control_config.get(field) != config.get(field)]
                        if mismatched:
                            raise ValueError(f"paired control configuration differs: {', '.join(mismatched)}")
                    count = spec.relay_count or 1
                    placement = control_relay_placement(control_path, seed=seed, count=count)
                    if spec.attack == "packetloss":
                        # E3 packet-loss control impairs the same node as the relay attack.
                        targets = placement["strategic_targets"]
                        placement["placement"] = "strategic"
                    else:
                        is_random = "random" in spec.scenario_id
                        placement["placement"] = "random" if is_random else "strategic"
                        targets = placement["random_targets"] if is_random else placement["strategic_targets"]
                    placement["selected_targets"] = targets
                    config["relay_targets"] = targets
                except (OSError, KeyError, ValueError) as exc:
                    blockers.append(f"control relay placement failed: {type(exc).__name__}: {exc}")

    return config, placement, sorted(set(blockers))
