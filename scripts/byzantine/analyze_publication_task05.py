#!/usr/bin/env python3
"""Build auditable Task 05 tables from validated Byzantine publication runs."""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "context" / "byzantine" / "result" / "05-analysis"
MANIFESTS = (
    ROOT / "logs/byzantine_publication/scenario_01/rate_8/stage1_manifest.json",
    ROOT / "logs/byzantine_publication/stage2_screen/rate_8/stage2_manifest.json",
    ROOT / "logs/byzantine_publication/stage3_screen/rate_8/stage3_manifest.json",
    ROOT / "logs/byzantine_publication/stage4_screen/rate_8/stage4_manifest.json",
    ROOT / "logs/byzantine_publication/stage5_screen/rate_8/stage5_manifest.json",
)
OPTIONAL_MANIFESTS = (
    ROOT
    / "logs/byzantine_publication/task05_censorship_confirmatory/rate_8/task05_censorship_confirmatory_manifest.json",
    ROOT
    / "logs/byzantine_publication/interaction_extension/rate_8/interaction_extension_manifest.json",
)
CORE_ARTIFACTS = (
    "benchmark_config.json",
    "byzantine_metadata.json",
    "payment.log",
    "network_raw.jsonl",
    "byzantine_safety.json",
    "benchmark.json",
)
TASK05_ARTIFACTS = CORE_ARTIFACTS + ("attack_metadata.json", "authority_reachability.jsonl")
CONDITION_FIELDS = (
    "stage",
    "scenario",
    "byzantine_weight_tag",
    "requested_byzantine_weight_fraction",
    "requested_initial_byzantine_weight_fraction",
    "requested_selected_authority_weight_fraction",
    "mode",
    "weight_mode",
    "authority_behavior",
    "user_behavior",
    "delay_seconds",
    "attack_load_rate_tps",
    "control_role",
    "loss_probability",
)
AGGREGATE_METRICS = (
    "whole_confirmation_rate_percent",
    "whole_acceptance_rate_percent",
    "whole_ttq_median_s",
    "whole_tta_median_s",
    "during_confirmation_rate_percent",
    "during_acceptance_rate_percent",
    "after_confirmation_rate_percent",
    "after_acceptance_rate_percent",
    "during_ttq_median_s",
    "during_tta_median_s",
    "after_ttq_median_s",
    "after_tta_median_s",
    "whole_quorum_censored",
    "whole_acceptance_censored",
    "backlog_at_restoration",
    "time_to_first_recovery_s",
    "time_to_recover_50_percent_three_bins_s",
    "time_to_recover_90_percent_three_bins_s",
    "time_to_backlog_clearance_s",
    "network_rx_plus_tx_bytes",
    "malicious_tx_plus_rx_bytes",
    "byzantine_weight_fraction_min",
    "byzantine_weight_fraction_max",
    "responsive_margin_fraction_min",
)
PAIRED_METRICS = (
    "whole_confirmation_rate_percent",
    "whole_acceptance_rate_percent",
    "whole_ttq_median_s",
    "whole_tta_median_s",
    "during_confirmation_rate_percent",
    "during_acceptance_rate_percent",
    "after_confirmation_rate_percent",
    "after_acceptance_rate_percent",
    "during_ttq_median_s",
    "during_tta_median_s",
    "after_ttq_median_s",
    "after_tta_median_s",
    "backlog_at_restoration",
    "time_to_recover_50_percent_three_bins_s",
    "time_to_recover_90_percent_three_bins_s",
    "network_rx_plus_tx_bytes",
    "km_quorum_median_s",
    "km_quorum_censored_fraction",
    "km_quorum_survival_5s",
    "km_quorum_survival_10s",
    "km_quorum_survival_20s",
    "km_quorum_survival_30s",
    "km_quorum_survival_45s",
    "km_quorum_survival_60s",
    "km_quorum_survival_90s",
)
T95 = {
    1: 12.706,
    2: 4.303,
    3: 3.182,
    4: 2.776,
    5: 2.571,
    6: 2.447,
    7: 2.365,
    8: 2.306,
    9: 2.262,
    10: 2.228,
    11: 2.201,
    12: 2.179,
    13: 2.160,
    14: 2.145,
    15: 2.131,
    16: 2.120,
    17: 2.110,
    18: 2.101,
    19: 2.093,
    20: 2.086,
    21: 2.080,
    22: 2.074,
    23: 2.069,
    24: 2.064,
    25: 2.060,
    26: 2.056,
    27: 2.052,
    28: 2.048,
    29: 2.045,
    30: 2.042,
}
KM_HORIZONS_S = (5, 10, 20, 30, 45, 60, 90)


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def condition_parts(entry: dict[str, Any], include_loss: bool = True) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field in CONDITION_FIELDS:
        if field == "loss_probability" and not include_loss:
            continue
        value = entry.get(field)
        if value is not None:
            result[field] = value
    return result


def condition_id(entry: dict[str, Any], include_loss: bool = True) -> str:
    return "|".join(f"{key}={value}" for key, value in condition_parts(entry, include_loss).items())


def phase_value(cohorts: dict[str, Any], phase: str, key: str) -> float | None:
    return finite((cohorts.get(phase) or {}).get(key))


def phase_latency(cohorts: dict[str, Any], phase: str, family: str, key: str) -> float | None:
    value = finite((((cohorts.get(phase) or {}).get(family) or {}).get(key)))
    return value / 1000.0 if value is not None else None


def km_seed_metrics(km: dict[str, Any]) -> dict[str, Any]:
    curve = list(km.get("curve", []))
    observations = int(km.get("observations", 0) or 0)
    censored = int(km.get("censored", 0) or 0)
    result: dict[str, Any] = {
        "km_quorum_observations": observations,
        "km_quorum_events": int(km.get("events", 0) or 0),
        "km_quorum_censored": censored,
        "km_quorum_censored_fraction": censored / observations if observations else None,
        "km_quorum_curve_points": len(curve),
        "km_quorum_max_followup_s": max((float(row["time_s"]) for row in curve), default=None),
        "km_quorum_final_survival": finite(curve[-1].get("survival_probability")) if curve else None,
        "km_quorum_median_s": None,
    }
    for row in curve:
        survival = finite(row.get("survival_probability"))
        if survival is not None and survival <= 0.5:
            result["km_quorum_median_s"] = finite(row.get("time_s"))
            break
    max_followup = result["km_quorum_max_followup_s"]
    for horizon in KM_HORIZONS_S:
        value = None
        if max_followup is not None and max_followup >= horizon:
            value = 1.0
            for row in curve:
                if float(row.get("time_s", 0.0)) > horizon:
                    break
                observed = finite(row.get("survival_probability"))
                if observed is not None:
                    value = observed
        result[f"km_quorum_survival_{horizon}s"] = value
    return result


def recovery_from_bins(
    bins: list[dict[str, Any]], restoration_offset_s: float, baseline_tps: float | None, fraction: float
) -> float | None:
    if baseline_tps is None or baseline_tps <= 0:
        return None
    eligible = [row for row in bins if finite(row.get("relative_start_s")) is not None and float(row["relative_start_s"]) >= restoration_offset_s]
    threshold = baseline_tps * fraction
    for index in range(max(0, len(eligible) - 2)):
        window = eligible[index : index + 3]
        if len(window) == 3 and all((finite(row.get("confirmed_tps")) or 0.0) >= threshold for row in window):
            return max(0.0, float(window[0]["relative_start_s"]) - restoration_offset_s)
    return None


def backlog_clearance_from_bins(bins: list[dict[str, Any]], restoration_offset_s: float) -> float | None:
    for row in bins:
        start = finite(row.get("relative_start_s"))
        backlog = finite(row.get("outstanding_payments", row.get("backlog_size")))
        if start is not None and start >= restoration_offset_s and backlog == 0:
            return start - restoration_offset_s
    return None


def payment_events(path: Path) -> tuple[dict[str, dict[str, Any]], set[str], set[str]]:
    created: dict[str, dict[str, Any]] = {}
    confirmed: set[str] = set()
    accepted: set[str] = set()
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            order_id = event.get("order_id")
            if not order_id:
                continue
            if event.get("event") == "payment_created":
                created[str(order_id)] = event
            elif event.get("event") == "confirmation_created":
                confirmed.add(str(order_id))
            elif event.get("event") == "payment_accepted":
                accepted.add(str(order_id))
    return created, confirmed, accepted


def extract_run(entry: dict[str, Any], manifest_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    run_dir = Path(entry["run_dir"])
    missing = [name for name in TASK05_ARTIFACTS if not (run_dir / name).exists()]
    core_missing = [name for name in CORE_ARTIFACTS if not (run_dir / name).exists()]
    row: dict[str, Any] = {
        "stage": entry["stage"],
        "scenario": entry["scenario"],
        "run_id": entry["run_id"],
        "seed": entry["seed"],
        "condition_id": condition_id(entry),
        "condition_without_loss_id": condition_id(entry, include_loss=False),
        "loss_probability": entry.get("loss_probability"),
        "offered_rate_tps": entry.get("offered_rate_tps"),
        "rate_source": entry.get("rate_source"),
        "evidence_role": entry.get("evidence_role", "exploratory_or_stage_defined"),
        "manifest_status": entry.get("status"),
        "manifest_reason": entry.get("reason"),
        "source_manifest": str(manifest_path),
        "source_run_dir": str(run_dir),
        "source_benchmark": str(run_dir / "benchmark.json"),
        "missing_artifacts": ";".join(missing),
        "task05_artifact_set_complete": not missing,
        "authority_reachability_available": (run_dir / "authority_reachability.jsonl").exists(),
    }
    row.update({field: entry.get(field) for field in CONDITION_FIELDS if field not in row})
    if core_missing or entry.get("status") != "complete":
        row["analysis_valid"] = False
        row["analysis_invalid_reason"] = "core_missing:" + ",".join(core_missing) if core_missing else "manifest_not_complete"
        return row, {}
    try:
        benchmark = read_json(run_dir / "benchmark.json")
        config = read_json(run_dir / "benchmark_config.json")
        byzantine = read_json(run_dir / "byzantine_metadata.json")
        safety = read_json(run_dir / "byzantine_safety.json")
    except (OSError, json.JSONDecodeError) as exc:
        row["analysis_valid"] = False
        row["analysis_invalid_reason"] = f"artifact_unreadable:{type(exc).__name__}"
        return row, {}
    fingerprint_match = config.get("run_fingerprint") == entry.get("fingerprint")
    row["fingerprint_match"] = fingerprint_match
    row["analysis_valid"] = fingerprint_match
    row["analysis_invalid_reason"] = "" if fingerprint_match else "fingerprint_mismatch"
    payment = benchmark.get("payment_metrics", {})
    summary = payment.get("summary", {})
    cohorts = payment.get("phase_cohorts", {}).get("cohorts_by_created_phase", {})
    latency = payment.get("latency_ms", {})
    network = benchmark.get("network_metrics", {}).get("summary", {})
    malicious = payment.get("malicious_payload_goodput", {})
    actions = payment.get("byzantine_actions", {})
    recovery = payment.get("recovery", {})
    timing = benchmark.get("timing", {})
    authority = byzantine.get("authorities", {})
    users = byzantine.get("users", {})
    weight_timeline = safety.get("weight_timeline", [])
    fractions = [finite(item.get("byzantine_weight_fraction")) for item in weight_timeline]
    fractions = [value for value in fractions if value is not None]
    margins: list[float] = []
    for item in weight_timeline:
        reachable = finite(item.get("reachable_weight_units"))
        total = finite(item.get("total_weight_units"))
        if reachable is not None and total:
            margins.append(reachable / total - 2.0 / 3.0)
    bins = payment.get("time_bins_10s", [])
    phase_timing = entry.get("timing", {})
    restoration_offset = float(phase_timing.get("pre_attack_s", 0)) + float(phase_timing.get("attack_s", 0))
    baseline_tps = finite(recovery.get("pre_attack_confirmation_tps"))
    whole_ttq = latency.get("time_to_quorum", {})
    whole_tta = latency.get("time_to_acceptance", {})
    km_metrics = km_seed_metrics(payment.get("kaplan_meier_time_to_quorum", {}))
    row.update(
        {
            "payments_created": summary.get("payments_created"),
            "payments_confirmed": summary.get("payments_confirmed"),
            "payments_accepted": summary.get("payments_accepted"),
            "whole_confirmation_rate_percent": summary.get("payment_confirmation_rate_percent"),
            "whole_acceptance_rate_percent": summary.get("payment_acceptance_rate_percent"),
            "whole_ttq_median_s": (finite(whole_ttq.get("median")) or 0.0) / 1000.0 if finite(whole_ttq.get("median")) is not None else None,
            "whole_tta_median_s": (finite(whole_tta.get("median")) or 0.0) / 1000.0 if finite(whole_tta.get("median")) is not None else None,
            "whole_quorum_censored": whole_ttq.get("censored_count"),
            "whole_acceptance_censored": whole_tta.get("censored_count"),
            "during_confirmation_rate_percent": phase_value(cohorts, "during", "confirmation_rate_by_run_end_percent"),
            "during_acceptance_rate_percent": phase_value(cohorts, "during", "acceptance_rate_by_run_end_percent"),
            "after_confirmation_rate_percent": phase_value(cohorts, "after", "confirmation_rate_by_run_end_percent"),
            "after_acceptance_rate_percent": phase_value(cohorts, "after", "acceptance_rate_by_run_end_percent"),
            "during_ttq_median_s": phase_latency(cohorts, "during", "time_to_quorum_ms", "median"),
            "during_tta_median_s": phase_latency(cohorts, "during", "time_to_acceptance_ms", "median"),
            "after_ttq_median_s": phase_latency(cohorts, "after", "time_to_quorum_ms", "median"),
            "after_tta_median_s": phase_latency(cohorts, "after", "time_to_acceptance_ms", "median"),
            "during_quorum_censored": (cohorts.get("during") or {}).get("payments_censored_for_quorum"),
            "during_acceptance_censored": (cohorts.get("during") or {}).get("payments_censored_for_acceptance"),
            "after_quorum_censored": (cohorts.get("after") or {}).get("payments_censored_for_quorum"),
            "after_acceptance_censored": (cohorts.get("after") or {}).get("payments_censored_for_acceptance"),
            "network_rx_plus_tx_bytes": network.get("network_rx_plus_tx_bytes_total"),
            "network_rx_plus_tx_packets": network.get("network_rx_plus_tx_packets_total"),
            "malicious_tx_bytes": malicious.get("tx_bytes", 0),
            "malicious_rx_bytes": malicious.get("rx_bytes", 0),
            "malicious_tx_plus_rx_bytes": (malicious.get("tx_bytes", 0) or 0) + (malicious.get("rx_bytes", 0) or 0),
            "malicious_tx_payloads": malicious.get("tx_payloads", 0),
            "byzantine_actions_attempted": actions.get("attempted", 0),
            "byzantine_actions_accepted_events": actions.get("accepted", 0),
            "byzantine_actions_rejected_events": actions.get("rejected", 0),
            "safety_assumption_holds": safety.get("assumption_holds"),
            "safety_violation_observed": safety.get("safety_violation_observed"),
            "byzantine_weight_fraction_initial": authority.get("byzantine_weight_fraction"),
            "byzantine_user_fraction": users.get("fraction"),
            "byzantine_user_count": users.get("count"),
            "user_population": users.get("population"),
            "byzantine_weight_fraction_min": min(fractions) if fractions else None,
            "byzantine_weight_fraction_max": max(fractions) if fractions else None,
            "responsive_margin_fraction_min": min(margins) if margins else None,
            "responsive_margin_sample_count": len(margins),
            "network_raw_covers_settle": timing.get("network_raw_covers_settle"),
            "backlog_at_restoration": recovery.get("backlog_at_restoration"),
            "time_to_first_recovery_s": recovery.get("time_to_first_post_restoration_confirmation_s"),
            "time_to_recover_50_percent_three_bins_s": recovery_from_bins(bins, restoration_offset, baseline_tps, 0.5),
            "time_to_recover_90_percent_three_bins_s": recovery_from_bins(bins, restoration_offset, baseline_tps, 0.9),
            "time_to_backlog_clearance_s": backlog_clearance_from_bins(bins, restoration_offset),
        }
    )
    row.update(km_metrics)
    needs_detail = entry.get("stage") == 3 or (
        entry.get("stage") == 2 and entry.get("scenario") == "04_selective_censorship"
    )
    detail = {"benchmark": benchmark, "safety": safety, "entry": entry} if needs_detail else {}
    return row, detail


def summarize(values: Iterable[Any]) -> dict[str, Any]:
    clean = [number for value in values if (number := finite(value)) is not None]
    n = len(clean)
    result: dict[str, Any] = {
        "n": n,
        "mean": statistics.mean(clean) if clean else None,
        "median": statistics.median(clean) if clean else None,
        "sample_sd": statistics.stdev(clean) if n >= 2 else None,
        "ci95_low": None,
        "ci95_high": None,
        "ci_status": "available" if n >= 5 else "insufficient_seed_replicates",
    }
    if n >= 5:
        critical = T95.get(n - 1, 1.96)
        half = critical * statistics.stdev(clean) / math.sqrt(n)
        result["ci95_low"] = result["mean"] - half
        result["ci95_high"] = result["mean"] + half
    return result


def aggregate_rows(per_run: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in per_run:
        if row.get("analysis_valid"):
            groups[row["condition_id"]].append(row)
    output: list[dict[str, Any]] = []
    for cid, rows in sorted(groups.items()):
        seeds = sorted({int(row["seed"]) for row in rows})
        for metric in AGGREGATE_METRICS:
            output.append(
                {
                    "condition_id": cid,
                    "stage": rows[0]["stage"],
                    "scenario": rows[0]["scenario"],
                    "metric": metric,
                    "seeds": ";".join(map(str, seeds)),
                    **summarize(row.get(metric) for row in rows),
                }
            )
    return output


def paired_rows(per_run: list[dict[str, Any]]) -> list[dict[str, Any]]:
    valid = [row for row in per_run if row.get("analysis_valid")]
    bases: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in valid:
        bases[row["condition_without_loss_id"]].append(row)
    output: list[dict[str, Any]] = []
    for base, rows in sorted(bases.items()):
        zero = {int(row["seed"]): row for row in rows if finite(row.get("loss_probability")) == 0.0}
        losses = sorted({float(row["loss_probability"]) for row in rows if finite(row.get("loss_probability")) not in (None, 0.0)})
        for loss in losses:
            attacked = {int(row["seed"]): row for row in rows if finite(row.get("loss_probability")) == loss}
            seeds = sorted(set(zero) & set(attacked))
            for metric in PAIRED_METRICS:
                deltas = []
                for seed in seeds:
                    lhs, rhs = finite(attacked[seed].get(metric)), finite(zero[seed].get(metric))
                    if lhs is not None and rhs is not None:
                        deltas.append(lhs - rhs)
                output.append(
                    {
                        "condition_without_loss_id": base,
                        "stage": rows[0]["stage"],
                        "scenario": rows[0]["scenario"],
                        "loss_probability": loss,
                        "comparison": "loss_minus_matched_zero_loss",
                        "metric": metric,
                        "paired_seeds": ";".join(map(str, seeds)),
                        **summarize(deltas),
                    }
                )
    return output


def km_condition_rows(per_run: list[dict[str, Any]]) -> list[dict[str, Any]]:
    metrics = ["km_quorum_median_s", "km_quorum_censored_fraction"] + [
        f"km_quorum_survival_{horizon}s" for horizon in KM_HORIZONS_S
    ]
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in per_run:
        if row.get("analysis_valid"):
            groups[row["condition_id"]].append(row)
    output: list[dict[str, Any]] = []
    for cid, rows in sorted(groups.items()):
        for metric in metrics:
            contributing = [row for row in rows if finite(row.get(metric)) is not None]
            output.append(
                {
                    "condition_id": cid,
                    "stage": rows[0]["stage"],
                    "scenario": rows[0]["scenario"],
                    "metric": metric,
                    "seeds": ";".join(
                        str(seed) for seed in sorted({int(row["seed"]) for row in contributing})
                    ),
                    "replicate_unit": "seed_level_km_estimate",
                    **summarize(row.get(metric) for row in contributing),
                }
            )
    return output


def double_spend_rows(details: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for detail in details:
        entry = detail["entry"]
        if entry.get("stage") != 3:
            continue
        _, _, accepted = payment_events(Path(entry["run_dir"]) / "payment.log")
        counts = defaultdict(int)
        for case in detail["safety"].get("cases", []):
            if int(case.get("conflicting_order_count", 0)) < 2:
                continue
            valid = list(case.get("valid_confirmations", []))
            if len(valid) == 0:
                outcome = "neither_confirmed"
            elif len(valid) >= 2:
                outcome = "two_valid_confirmations"
            elif valid[0] in accepted:
                outcome = "exactly_one_confirmed_and_accepted"
            else:
                outcome = "one_confirmed_not_accepted"
            counts[outcome] += 1
        output.append(
            {
                "run_id": entry["run_id"],
                "seed": entry["seed"],
                "mode": entry.get("mode"),
                "loss_probability": entry.get("loss_probability"),
                "source_safety": str(Path(entry["run_dir"]) / "byzantine_safety.json"),
                "neither_confirmed": counts["neither_confirmed"],
                "exactly_one_confirmed_and_accepted": counts["exactly_one_confirmed_and_accepted"],
                "one_confirmed_not_accepted": counts["one_confirmed_not_accepted"],
                "two_valid_confirmations": counts["two_valid_confirmations"],
                "conflict_cases": sum(counts.values()),
            }
        )
    return output


def fairness_rows(details: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for detail in details:
        entry, benchmark = detail["entry"], detail["benchmark"]
        if entry.get("stage") != 2 or entry.get("scenario") != "04_selective_censorship":
            continue
        created, confirmed, accepted = payment_events(Path(entry["run_dir"]) / "payment.log")
        during = benchmark["payment_metrics"]["phase_cohorts"]["phase_windows"]["during"]
        cohorts = {"victim_sender_sta1": [], "non_victim_senders": []}
        for order_id, event in created.items():
            timestamp = float(event["time"])
            if float(during["start"]) <= timestamp <= float(during["end"]):
                key = "victim_sender_sta1" if event.get("sender_host") == "sta1" else "non_victim_senders"
                cohorts[key].append(order_id)
        result: dict[str, Any] = {
            "run_id": entry["run_id"],
            "seed": entry["seed"],
            "control_role": entry.get("control_role"),
            "loss_probability": entry.get("loss_probability"),
            "attack_load_rate_tps": entry.get("attack_load_rate_tps"),
            "source_payment_log": str(Path(entry["run_dir"]) / "payment.log"),
        }
        for name, ids in cohorts.items():
            count = len(ids)
            result[f"{name}_created"] = count
            result[f"{name}_confirmed"] = sum(order_id in confirmed for order_id in ids)
            result[f"{name}_accepted"] = sum(order_id in accepted for order_id in ids)
            result[f"{name}_confirmation_rate_percent"] = 100.0 * result[f"{name}_confirmed"] / count if count else None
            result[f"{name}_acceptance_rate_percent"] = 100.0 * result[f"{name}_accepted"] / count if count else None
        victim_conf = finite(result.get("victim_sender_sta1_confirmation_rate_percent"))
        other_conf = finite(result.get("non_victim_senders_confirmation_rate_percent"))
        victim_acc = finite(result.get("victim_sender_sta1_acceptance_rate_percent"))
        other_acc = finite(result.get("non_victim_senders_acceptance_rate_percent"))
        result["confirmation_disparity_nonvictim_minus_victim_pp"] = other_conf - victim_conf if None not in (other_conf, victim_conf) else None
        result["acceptance_disparity_nonvictim_minus_victim_pp"] = other_acc - victim_acc if None not in (other_acc, victim_acc) else None
        output.append(result)
    return output


def fairness_paired_effect_rows(fairness: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[Any, Any], list[dict[str, Any]]] = defaultdict(list)
    for row in fairness:
        if finite(row.get("attack_load_rate_tps")) == 0.0:
            groups[(row.get("control_role"), row.get("attack_load_rate_tps"))].append(row)
    metrics = (
        "confirmation_disparity_nonvictim_minus_victim_pp",
        "acceptance_disparity_nonvictim_minus_victim_pp",
    )
    output: list[dict[str, Any]] = []
    for (control_role, attack_load), rows in sorted(groups.items(), key=lambda item: str(item[0])):
        zero = {
            int(row["seed"]): row
            for row in rows
            if finite(row.get("loss_probability")) == 0.0
        }
        losses = sorted(
            {
                float(row["loss_probability"])
                for row in rows
                if finite(row.get("loss_probability")) not in (None, 0.0)
            }
        )
        for loss in losses:
            attacked = {
                int(row["seed"]): row
                for row in rows
                if finite(row.get("loss_probability")) == loss
            }
            for metric in metrics:
                contributing = []
                deltas = []
                for seed in sorted(set(zero) & set(attacked)):
                    baseline = finite(zero[seed].get(metric))
                    impaired = finite(attacked[seed].get(metric))
                    if baseline is not None and impaired is not None:
                        contributing.append(seed)
                        deltas.append(impaired - baseline)
                output.append(
                    {
                        "control_role": control_role,
                        "attack_load_rate_tps": attack_load,
                        "loss_probability": loss,
                        "comparison": "loss_minus_matched_zero_loss_victim_disparity",
                        "metric": metric,
                        "paired_seeds": ";".join(map(str, contributing)),
                        **summarize(deltas),
                    }
                )
    return output


def efficiency_rows(per_run: list[dict[str, Any]]) -> list[dict[str, Any]]:
    stage5 = [row for row in per_run if row.get("stage") == 5 and row.get("analysis_valid")]
    controls = {(row["seed"], finite(row.get("loss_probability"))): row for row in stage5 if row.get("mode") == "control"}
    output: list[dict[str, Any]] = []
    for row in stage5:
        if row.get("mode") == "control":
            continue
        control = controls.get((row["seed"], finite(row.get("loss_probability"))))
        logical = finite(row.get("malicious_tx_plus_rx_bytes"))
        if not control or logical in (None, 0.0):
            continue
        attack_confirmed = finite(row.get("during_confirmation_rate_percent"))
        control_confirmed = finite(control.get("during_confirmation_rate_percent"))
        attack_bytes = finite(row.get("network_rx_plus_tx_bytes"))
        control_bytes = finite(control.get("network_rx_plus_tx_bytes"))
        output.append(
            {
                "run_id": row["run_id"],
                "control_run_id": control["run_id"],
                "seed": row["seed"],
                "mode": row.get("mode"),
                "loss_probability": row.get("loss_probability"),
                "malicious_logical_tx_plus_rx_bytes": logical,
                "during_confirmation_loss_pp": control_confirmed - attack_confirmed if None not in (control_confirmed, attack_confirmed) else None,
                "incremental_physical_bytes": attack_bytes - control_bytes if None not in (attack_bytes, control_bytes) else None,
                "incremental_physical_bytes_per_malicious_logical_byte": (attack_bytes - control_bytes) / logical if None not in (attack_bytes, control_bytes) else None,
                "interpretation_guard": "negative values are retained and indicate baseline variability; do not call them negative amplification",
            }
        )
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    output = args.output_dir.resolve()
    per_run: list[dict[str, Any]] = []
    details: list[dict[str, Any]] = []
    missing_manifests = []
    optional_loaded: list[Path] = []
    optional_skipped: list[Path] = []
    for path in OPTIONAL_MANIFESTS:
        if not path.exists():
            continue
        candidate = read_json(path)
        entries = candidate.get("entries", [])
        if entries and all(entry.get("status") == "complete" for entry in entries):
            optional_loaded.append(path)
        else:
            optional_skipped.append(path)
    manifests = MANIFESTS + tuple(optional_loaded)
    for manifest_path in manifests:
        if not manifest_path.exists():
            missing_manifests.append(str(manifest_path))
            continue
        manifest = read_json(manifest_path)
        for entry in manifest.get("entries", []):
            row, detail = extract_run(entry, manifest_path)
            per_run.append(row)
            if detail:
                details.append(detail)
    aggregates = aggregate_rows(per_run)
    paired = paired_rows(per_run)
    km_conditions = km_condition_rows(per_run)
    double_spend = double_spend_rows(details)
    fairness = fairness_rows(details)
    fairness_paired = fairness_paired_effect_rows(fairness)
    efficiency = efficiency_rows(per_run)
    coverage = {
        "schema_version": 1,
        "source_manifests": [str(path) for path in manifests],
        "optional_manifests_loaded": [str(path) for path in optional_loaded],
        "optional_manifests_skipped_incomplete": [str(path) for path in optional_skipped],
        "missing_manifests": missing_manifests,
        "run_count": len(per_run),
        "analysis_valid_runs": sum(bool(row.get("analysis_valid")) for row in per_run),
        "manifest_complete_runs": sum(row.get("manifest_status") == "complete" for row in per_run),
        "task05_complete_artifact_runs": sum(bool(row.get("task05_artifact_set_complete")) for row in per_run),
        "authority_reachability_runs": sum(bool(row.get("authority_reachability_available")) for row in per_run),
        "responsive_margin_runs": sum((row.get("responsive_margin_sample_count") or 0) > 0 for row in per_run),
        "safety_violations": sum(bool(row.get("safety_violation_observed")) for row in per_run),
        "stage_counts": {
            str(stage): sum(row.get("stage") == stage for row in per_run)
            for stage in sorted({int(row["stage"]) for row in per_run})
        },
        "methods": {
            "replicate_unit": "seed",
            "aggregate_estimator": "arithmetic mean with sample standard deviation; median also reported",
            "ci95": "two-sided Student t interval for n >= 5 independent seed replicates; null otherwise",
            "recovery_50_90": "first post-restoration sequence of three 10-second bins at or above 50% or 90% of pre-attack confirmed TPS",
            "backlog_clearance": "first post-restoration 10-second bin with zero outstanding payments",
            "fairness": "payments created during attack, grouped by sender_host sta1 versus all other senders",
            "fairness_paired_effect": "seed-paired loss-minus-zero-loss change in non-victim-minus-victim disparity",
            "double_spend": "conflicting safety-oracle cases cross-referenced with payment_accepted order IDs",
            "kaplan_meier": "per-run right-censored quorum survival evaluated at fixed horizons, then summarized across seed-level estimates; payments are not treated as independent replicates",
        },
        "limitations": [
            "Most Stage 2-5 conditions have two seeds; only the selected victim-withholding 0%/25%-loss cells were extended to five paired seeds.",
            "The offered 8 TPS rate is an operator override, not a completed stable-capacity calibration.",
            "Stage 1 zero-loss controls lack attack_metadata.json and during/after phase cohorts; Stage 1 phase-specific loss-minus-zero effects remain null, while whole-run paired effects are retained.",
            "authority_reachability.jsonl is absent from the current publication roots; responsive-weight margins remain null unless embedded reachable-weight samples exist.",
            "Physical amplification uses matched interface-byte differences and retains negative values as evidence of baseline variability.",
            "Repeated-duty-cycle recovery and asymmetric double-spend delivery remain unsupported exclusions.",
        ],
    }
    write_csv(output / "per_run.csv", per_run)
    write_json(output / "per_run.json", per_run)
    write_csv(output / "aggregate_metrics.csv", aggregates)
    write_json(output / "aggregate_metrics.json", aggregates)
    write_csv(output / "paired_network_effects.csv", paired)
    write_json(output / "paired_network_effects.json", paired)
    write_csv(output / "kaplan_meier_conditions.csv", km_conditions)
    write_json(output / "kaplan_meier_conditions.json", km_conditions)
    write_csv(output / "double_spend_outcomes.csv", double_spend)
    write_json(output / "double_spend_outcomes.json", double_spend)
    write_csv(output / "fairness_cohorts.csv", fairness)
    write_csv(output / "fairness_paired_effects.csv", fairness_paired)
    write_json(output / "fairness_paired_effects.json", fairness_paired)
    write_json(output / "fairness_cohorts.json", fairness)
    write_csv(output / "malicious_efficiency.csv", efficiency)
    write_json(output / "malicious_efficiency.json", efficiency)
    write_json(output / "coverage.json", coverage)
    print(f"runs={len(per_run)} valid={coverage['analysis_valid_runs']} manifest_complete={coverage['manifest_complete_runs']}")
    print(f"task05_complete_artifacts={coverage['task05_complete_artifact_runs']} responsive_margin_runs={coverage['responsive_margin_runs']}")
    print(f"aggregate_rows={len(aggregates)} paired_rows={len(paired)} km_rows={len(km_conditions)} double_spend_rows={len(double_spend)} fairness_rows={len(fairness)} fairness_paired_rows={len(fairness_paired)} efficiency_rows={len(efficiency)}")
    print(f"output={output}")
    return 0 if not missing_manifests and coverage["analysis_valid_runs"] == len(per_run) else 1


if __name__ == "__main__":
    raise SystemExit(main())
