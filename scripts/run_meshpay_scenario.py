#!/usr/bin/env python3
"""Execute a single declarative E0–E4 scenario run and record all audit artifacts."""

from __future__ import annotations

import argparse
from dataclasses import MISSING, fields
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from meshpay.benchmark.experiment_scenarios import REGISTRY
from meshpay.benchmark.log_io import read_jsonl_strict
from meshpay.benchmark.payment_config import MeshPayBenchmarkConfig
from meshpay.benchmark.preflight import review_preflight
from meshpay.benchmark.run_artifacts import output_hashes, reserve_run, write_new_json
from meshpay.benchmark.scenario_runner import (compile_scenario_config, e0_workload_override,
                                               review_e0_reference_workload, scenario_assignment)
from meshpay.benchmark.scientific_validation import review_experiment_run
from meshpay.benchmark.trace_validation import review_trace
from scripts.run_meshpay_preflight import failure_reason, replay_command, run_child


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", required=True, choices=sorted(REGISTRY.keys()),
                        help="Scenario ID registered in E0–E4")
    parser.add_argument("--profile", choices=("legacy", "scale28"), default="legacy",
                        help="Topology and committee scale; scale28 uses 20 clients and 8 authorities")
    parser.add_argument("--seed", required=True, type=int, help="Seed integer")
    parser.add_argument("--baseline", required=True, type=Path,
                        help="Benchmark configuration baseline (e.g. retained pilot)")
    parser.add_argument("--control", type=Path, default=None,
                        help="Paired benign control run directory (required for attack scenarios)")
    parser.add_argument("--run-dir", required=True, type=Path,
                        help="Output run directory (must be fresh)")
    parser.add_argument("--outcome-only", action="store_true",
                        help="Run benign outcome pilots without radio frame/probe capture; physical claims stay unsupported")
    parser.add_argument("--payment-rate", type=float, help="Override offered rate for benign E0 workload calibration")
    parser.add_argument("--duration", type=float, help="Override run duration for benign E0 workload calibration")
    args = parser.parse_args()

    spec = REGISTRY[args.scenario]
    baseline = args.baseline.resolve()
    base_config = json.loads((baseline / "benchmark_config.json").read_text())
    control = args.control.resolve() if args.control else None

    if spec.attack != "none" and control is None:
        parser.error(f"scenario {spec.scenario_id} is an attack and requires --control")
    if args.outcome_only and spec.attack != "none":
        parser.error("--outcome-only is limited to benign scenarios; attack placement needs contact probes")

    config, placement, blockers = compile_scenario_config(
        base_config, spec, args.seed, control_dir=control, profile=args.profile)
    if blockers:
        parser.error(f"scenario compilation blocked: {', '.join(blockers)}")
    try:
        config = e0_workload_override(config, spec, payment_rate=args.payment_rate, duration=args.duration)
    except ValueError as exc:
        parser.error(str(exc))

    if os.geteuid() != 0:
        parser.error("Mininet-WiFi execution requires sudo")

    for field in fields(MeshPayBenchmarkConfig):
        if field.default is not MISSING:
            config.setdefault(field.name, field.default)

    run_dir = args.run_dir.resolve()
    command = replay_command(config, run_dir) + ["--trace"]
    if not args.outcome_only:
        command.extend(("--trace-kernel-radio", "--trace-radio-frames"))
    if not args.outcome_only and config["medium"] == "adhoc":
        command.append("--trace-directed-probes")

    requested = {field.name: config[field.name] for field in fields(MeshPayBenchmarkConfig)}
    requested.update(log_dir=str(run_dir), clean=False, run_fingerprint=None)
    reserve_run(run_dir, requested, root=ROOT,
                baseline_id=str(control if control else baseline),
                command=command,
                instrumentation={"enabled": True, "kernel_radio_enabled": not args.outcome_only,
                                 "directed_probes_enabled": not args.outcome_only and config["medium"] == "adhoc",
                                 "radio_frame_capture_enabled": not args.outcome_only},
                purpose=f"scenario_{spec.scenario_id}")

    assignment = scenario_assignment(spec, args.seed, control_dir=control, profile=args.profile)
    write_new_json(run_dir / "scenario_assignment.json", assignment)
    if placement is not None:
        write_new_json(run_dir / "relay_placement.json", placement)

    started = time.time()
    timeout = config["duration"] + config["warmup"] + config["settle_time"] + 120
    exit_code, error = run_child(command, run_dir, timeout)
    error = failure_reason(exit_code, error, run_dir / "console.log")

    trace_review = review_trace(run_dir, allow_incomplete_progress=(
        spec.attack != "none" or spec.topology == "sparse"))
    write_new_json(run_dir / "trace_review.json", trace_review)
    frame_review = None
    if not args.outcome_only:
        from meshpay.benchmark.frame_capture import derive_run_frame_service_slots
        try:
            frame_review = derive_run_frame_service_slots(run_dir)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            frame_review = {"status": "INVALID", "reason": f"{type(exc).__name__}: {exc}"}
        write_new_json(run_dir / "frame_capture_review.json", frame_review)

    workload_review = None
    if spec.scenario_id == "e0_compact_static" and (run_dir / "benchmark.json").is_file():
        try:
            workload_review = review_e0_reference_workload(
                config, json.loads((run_dir / "benchmark.json").read_text()), trace_review,
                read_jsonl_strict(run_dir / "payment.log", events=True))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            workload_review = {"status": "INVALID", "reason": f"{type(exc).__name__}: {exc}"}
        write_new_json(run_dir / "e0_workload_review.json", workload_review)

    status = {
        "started_at": started,
        "ended_at": time.time(),
        "exit_code": exit_code,
        "execution_status": "success" if exit_code == 0 and not error else "failed",
        "trace_status": trace_review["trace_status"],
        "frame_capture_status": frame_review["status"] if frame_review is not None else "NOT_REQUESTED",
        "scientific_eligibility": "INVALID",
        "error": error,
        "observations": trace_review.get("observations", {}),
    }
    if workload_review is not None:
        status["e0_reference_status"] = workload_review["status"]
    write_new_json(run_dir / "run_status.json", status)
    write_new_json(run_dir / "output_hashes.json", output_hashes(run_dir))

    scientific = review_experiment_run(run_dir, spec.experiment)
    write_new_json(run_dir / "scientific_validation.json", scientific)

    print(json.dumps({
        "run_id": run_dir.name,
        "scenario": spec.scenario_id,
        "profile": args.profile,
        "seed": args.seed,
        "exit_code": exit_code,
        "trace_status": trace_review["trace_status"],
        "scientific_eligibility": scientific["scientific_eligibility"],
        "observed_outcome_eligibility": scientific["claim_eligibility"]["observed_payment_outcomes"],
        "e0_reference_status": workload_review["status"] if workload_review is not None else None,
    }, indent=2))

    return 0 if scientific["claim_eligibility"]["observed_payment_outcomes"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
