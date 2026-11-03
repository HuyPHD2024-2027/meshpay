#!/usr/bin/env python3
"""Run an honest baseline replay or a fresh benign pilot; review immediately.

This runner cannot run research attacks or declare scientific validity.
"""

from __future__ import annotations

import argparse
from dataclasses import MISSING, fields
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PILOT_REFERENCE = ROOT / "tests/fixtures/benign_preflight/benchmark_config.json"

from meshpay.benchmark.payment_config import MeshPayBenchmarkConfig
from meshpay.benchmark.preflight import compare_preflights, review_preflight
from meshpay.benchmark.run_artifacts import output_hashes, reserve_run, write_new_json


def replay_command(baseline_config: dict, run_dir: Path) -> list[str]:
    """Replay resolved legacy fields, with cleanup disabled in the reserved run."""
    command = [sys.executable, str(ROOT / "examples/meshpay_benchmark.py")]
    bool_flags = {"no_mobility": "--no-mobility", "plot": "--plot", "keep_debug_logs": "--keep-debug-logs"}
    for field in fields(MeshPayBenchmarkConfig):
        name = field.name
        if name in {"log_dir", "clean", "run_fingerprint"}:
            continue
        value = baseline_config.get(name, field.default if field.default is not MISSING else None)
        if name in bool_flags:
            if value:
                command.append(bool_flags[name])
        elif value is not None:
            command.extend(["--" + name.replace("_", "-"),
                            ",".join(map(str, value)) if isinstance(value, (tuple, list)) else str(value)])
    command.extend(["--no-clean", "--log-dir", str(run_dir)])
    return command


def run_child(command: list[str], run_dir: Path, timeout: float) -> tuple[int | None, str | None]:
    """Bound execution and signal only the process group created for this run."""
    child = None
    try:
        with (run_dir / "console.log").open("x") as console:
            child = subprocess.Popen(command, cwd=ROOT, stdout=console, stderr=subprocess.STDOUT,
                                     start_new_session=True)
            try:
                return child.wait(timeout=timeout), None
            except (KeyboardInterrupt, subprocess.TimeoutExpired) as exc:
                failure = f"{type(exc).__name__}: {exc}"
                # SIGINT lets the benchmark execute its existing finally/cleanup.
                for sig, grace in ((signal.SIGINT, 30), (signal.SIGTERM, 10), (signal.SIGKILL, 5)):
                    try:
                        os.killpg(child.pid, sig)
                    except ProcessLookupError:
                        break
                    try:
                        return child.wait(timeout=grace), failure
                    except subprocess.TimeoutExpired:
                        continue
                return child.poll(), failure + "; scoped termination exhausted; cleanup needs inspection"
    except OSError as exc:
        return None if child is None else child.poll(), f"{type(exc).__name__}: {exc}"


def failure_reason(exit_code: int | None, launcher_error: str | None, console_log: Path) -> str | None:
    """Surface worker failures as well as launch/timeout errors in run_status."""
    if launcher_error:
        return launcher_error
    if exit_code == 0:
        return None
    try:
        lines = console_log.read_text(encoding="utf-8", errors="replace").splitlines()
        detail = next((line.strip() for line in reversed(lines) if line.strip()), "no console output")
    except OSError:
        detail = "console output unavailable"
    return f"benchmark exited with code {exit_code}: {detail[:1000]}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--baseline", type=Path, help="Replay a retained, reviewed benign run.")
    source.add_argument("--pilot", action="store_true", help="Use the pinned benign fixture configuration; no paired-baseline claim.")
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--pilot-medium", choices=("adhoc", "mesh"),
                        help="Override the benign pilot's wireless medium; requires --pilot.")
    parser.add_argument("--pilot-node-range", type=float,
                        help="Override the benign pilot's requested station range in metres; requires --pilot.")
    parser.add_argument("--pilot-duration", type=float,
                        help="Override the benign pilot's payment schedule duration in seconds; requires --pilot.")
    parser.add_argument("--pilot-payment-rate", type=float,
                        help="Override the benign pilot's offered payments per second; requires --pilot.")
    parser.add_argument("--pilot-clients", type=int,
                        help="Override the benign pilot's user-station count; requires --pilot.")
    parser.add_argument("--pilot-authorities", type=int,
                        help="Override the benign pilot's authority-station count; requires --pilot.")
    parser.add_argument("--pilot-seed", type=int,
                        help="Override the benign pilot's random seed; requires --pilot.")
    parser.add_argument("--pilot-area-width", type=float,
                        help="Override pilot area width in metres; requires --pilot.")
    parser.add_argument("--pilot-area-height", type=float,
                        help="Override pilot area height in metres; requires --pilot.")
    parser.add_argument("--pilot-propagation-exp", type=float,
                        help="Override pilot path-loss exponent; requires --pilot.")
    from meshpay.benchmark.scenarios import STATIC_TOPOLOGIES
    parser.add_argument("--pilot-static-topology", choices=STATIC_TOPOLOGIES,
                        help="Override the static topology; requires --pilot.")
    parser.add_argument("--trace", action="store_true", help="Collect Gate 2 observational traces in addition to legacy metrics.")
    parser.add_argument("--trace-kernel-radio", action="store_true", help="Collect kernel radio state in addition to --trace.")
    parser.add_argument("--trace-directed-probes", action="store_true", help="Collect active direct-link transfer probes; requires --trace and ad-hoc mode.")
    parser.add_argument("--trace-radio-frames", action="store_true", help="Capture raw inbound wireless frames; requires --trace.")
    args = parser.parse_args()
    if args.trace_kernel_radio and not args.trace:
        parser.error("--trace-kernel-radio requires --trace")
    if args.trace_directed_probes and not args.trace:
        parser.error("--trace-directed-probes requires --trace")
    if args.trace_radio_frames and not args.trace:
        parser.error("--trace-radio-frames requires --trace")
    if not args.pilot and any(value is not None for value in (
            args.pilot_medium, args.pilot_node_range, args.pilot_duration, args.pilot_payment_rate,
            args.pilot_clients, args.pilot_authorities, args.pilot_seed,
            args.pilot_static_topology, args.pilot_area_width,
            args.pilot_area_height, args.pilot_propagation_exp)):
        parser.error("pilot topology overrides require --pilot")
    if args.pilot_clients is not None and args.pilot_clients < 2:
        parser.error("--pilot-clients must be at least 2")
    if args.pilot_authorities is not None and args.pilot_authorities < 1:
        parser.error("--pilot-authorities must be at least 1")
    if args.pilot_node_range is not None and (not math.isfinite(args.pilot_node_range) or args.pilot_node_range <= 0):
        parser.error("--pilot-node-range must be positive and finite")
    for name, value in (("--pilot-duration", args.pilot_duration),
                        ("--pilot-payment-rate", args.pilot_payment_rate),
                        ("--pilot-area-width", args.pilot_area_width),
                        ("--pilot-area-height", args.pilot_area_height),
                        ("--pilot-propagation-exp", args.pilot_propagation_exp)):
        if value is not None and (not math.isfinite(value) or value <= 0):
            parser.error(f"{name} must be positive and finite")
    baseline = args.baseline.resolve() if args.baseline else None
    baseline_review = review_preflight(baseline) if baseline else None
    if baseline_review is not None and baseline_review["preflight_status"] != "PASS":
        parser.error("matched baseline did not pass the legacy preflight review")
    config = json.loads(((baseline / "benchmark_config.json") if baseline else PILOT_REFERENCE).read_text())
    for field in fields(MeshPayBenchmarkConfig):
        if field.default is not MISSING:
            config.setdefault(field.name, field.default)
    if args.pilot_medium is not None:
        config["medium"] = args.pilot_medium
    if args.pilot_node_range is not None:
        config["node_range"] = args.pilot_node_range
    if args.pilot_duration is not None:
        config["duration"] = args.pilot_duration
    if args.pilot_payment_rate is not None:
        config["payment_rate"] = args.pilot_payment_rate
    if args.pilot_clients is not None:
        config["clients"] = args.pilot_clients
    if args.pilot_authorities is not None:
        config["authorities"] = args.pilot_authorities
    if args.pilot_seed is not None:
        config["seed"] = args.pilot_seed
    if args.pilot_area_width is not None:
        config["area_width"] = args.pilot_area_width
    if args.pilot_area_height is not None:
        config["area_height"] = args.pilot_area_height
    if args.pilot_propagation_exp is not None:
        config["propagation_exp"] = args.pilot_propagation_exp
    if args.pilot_static_topology is not None:
        config["static_topology"] = args.pilot_static_topology
    if args.trace_directed_probes and config["medium"] != "adhoc":
        parser.error("--trace-directed-probes requires ad-hoc medium")
    if config["attack"] != "none" or config["byzantine_config"] is not None:
        parser.error("this runner supports only honest no-attack equivalence preflights")
    if os.geteuid() != 0:
        parser.error("Mininet preflight execution requires root; run this command using sudo")
    run_dir = args.run_dir.resolve()
    command = replay_command(config, run_dir)
    if args.trace:
        command.append("--trace")
    if args.trace_kernel_radio:
        command.append("--trace-kernel-radio")
    if args.trace_directed_probes:
        command.append("--trace-directed-probes")
    if args.trace_radio_frames:
        command.append("--trace-radio-frames")
    requested = {f.name: config[f.name] for f in fields(MeshPayBenchmarkConfig)}
    requested.update(log_dir=str(run_dir), clean=False, run_fingerprint=None)
    reserve_run(run_dir, requested, root=ROOT,
                baseline_id=str(baseline) if baseline else "UNMATCHED_BENIGN_PILOT", command=command,
                instrumentation={"enabled": args.trace, "schema_version": 1,
                                 "kernel_radio_enabled": args.trace_kernel_radio,
                                 "directed_probes_enabled": args.trace_directed_probes,
                                 "radio_frame_capture_enabled": args.trace_radio_frames},
                purpose="benign_pilot" if args.pilot else "refactor_equivalence_preflight")
    if baseline_review is not None:
        write_new_json(run_dir / "baseline_review.json", baseline_review)
    started_at = time.time()
    timeout = config["duration"] + config["warmup"] + config["settle_time"] + 90
    exit_code, failure = run_child(command, run_dir, timeout)
    failure = failure_reason(exit_code, failure, run_dir / "console.log")
    review = review_preflight(run_dir)
    if exit_code != 0 or failure:
        review["preflight_status"] = "INVALID"
        review["findings"].append(f"process exit={exit_code}; error={failure}")
    # Actual resolved values must equal the immutable request; compare legacy
    # keys only, leaving additive actor/target metadata intact.
    if (run_dir / "benchmark_config.json").exists():
        try:
            actual = json.loads((run_dir / "benchmark_config.json").read_text())
            matching = all(actual.get(k) == v for k, v in requested.items())
        except (OSError, ValueError, AttributeError):
            matching = False
        review["checks"]["requested_config_matches_actual"] = matching
        if not matching:
            review["preflight_status"] = "FAIL"
            review["findings"].append("resolved config differs from immutable request")
    if review["preflight_status"] == "PASS" and baseline is not None:
        try:
            comparison = compare_preflights(baseline, run_dir)
            review["equivalence_checks"] = comparison
            if not all(comparison.values()):
                review["preflight_status"] = "FAIL"
                review["findings"].append("matched baseline equivalence check failed")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            review["preflight_status"] = "INVALID"
            review["findings"].append(f"equivalence evidence missing: {exc}")
    trace_review = None
    if args.trace:
        from meshpay.benchmark.trace_validation import review_trace
        trace_review = review_trace(run_dir)
        write_new_json(run_dir / "trace_review.json", trace_review)
        review["trace_status"] = trace_review["trace_status"]
        if trace_review["trace_status"] != "PASS":
            review["preflight_status"] = "INVALID"
            review["findings"].extend(trace_review["findings"])
    frame_review = None
    if args.trace_radio_frames and (run_dir / "benchmark.json").is_file():
        from meshpay.benchmark.frame_capture import derive_run_frame_service_slots
        try:
            frame_review = derive_run_frame_service_slots(run_dir)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            frame_review = {"status": "INVALID", "reason": f"{type(exc).__name__}: {exc}"}
        write_new_json(run_dir / "frame_capture_review.json", frame_review)
        if frame_review["status"] != "PASS":
            review["preflight_status"] = "INVALID"
            review["findings"].append("receiver frame capture failed validation")
    write_new_json(run_dir / "preflight_review.json", review)
    status = {
        "started_at": started_at, "ended_at": time.time(), "exit_code": exit_code,
        "execution_status": "success" if exit_code == 0 and not failure else "failed",
        "preflight_status": review["preflight_status"], "scientific_eligibility": "INVALID",
        "error": failure,
    }
    if trace_review is not None:
        status["trace_status"] = trace_review["trace_status"]
        status["physical_feasibility_status"] = trace_review["physical_feasibility_status"]
    if frame_review is not None:
        status["frame_capture_status"] = frame_review["status"]
    if args.pilot:
        status["pilot_status"] = "PASS" if review["preflight_status"] == "PASS" else "INVALID"
    write_new_json(run_dir / "run_status.json", status)
    if review["preflight_status"] != "PASS":
        (run_dir / "failure_diagnosis.md").write_text(
            "# Preflight failure\n\n" + "\n".join(review["findings"]) + "\nSee console.log and preflight_review.json.\n")
    write_new_json(run_dir / "output_hashes.json", output_hashes(run_dir))
    from meshpay.benchmark.scientific_validation import review_experiment_run
    scientific = review_experiment_run(run_dir, "E0")
    write_new_json(run_dir / "scientific_validation.json", scientific)
    print(json.dumps(status, indent=2))
    return 0 if review["preflight_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
