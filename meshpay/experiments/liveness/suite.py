#!/usr/bin/env python3
"""Unified real Mininet-WiFi emulation suite for BTVN conditional liveness.

Covers five matched campaigns using real Mininet-WiFi + wmediumd + MeshPay:
  M - Mobility & mixed-speed regimes (base 20 clients + 8 authorities)
  C - Finite contact capacity (relay storage & per-exchange bundle limits)
  B - Byzantine relays (top-centrality vs random, selective drop/delay) and
      Byzantine authorities (silent, sign_invalid, delay) + joint attacks
  X - Three-way interactions: mixed mobility x finite storage/bandwidth x
      targeted Byzantine relays (fast data-mules vs slow nodes) & authorities
  S - Multi-scale node populations (14 to 56 nodes, varying clients 10..40
      and authorities 4..16 in real Mininet-WiFi)
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass, fields, replace
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import random
import shutil
import signal
import statistics
import subprocess
import sys
import time
from typing import Any

from meshpay.paths import ROOT

from meshpay.telemetry.tracing import read_traces
from meshpay.experiments.common.storage import cleanup_completed_run, disk_state
from meshpay.experiments.benchmark.payment_config import (
    MeshPayBenchmarkConfig,
    VALID_WIFI_MODES,
    default_channel_for_wifi_mode,
)
from meshpay.experiments.benchmark.run_artifacts import (
    failure_reason,
    output_hashes,
    replay_command,
    reserve_run,
    write_new_json,
)

DEFAULT_BASELINE = ROOT / "configs/btvn_baseline"
FALLBACK_BASELINE = ROOT / "tests/fixtures/benign_preflight"
MIN_START_MEMORY_BYTES = 2 * 1024**3
MIN_RUNNING_MEMORY_BYTES = 1024 * 1024**2


from meshpay.experiments.liveness.specs import _apply_area_override, BtvnCaseSpec, build_campaign_specs, SPEC_LOOKUP, SLIDES_PRESET_CASE_IDS
from meshpay.experiments.liveness.configuration import (
    build_benchmark_config, control_transit_ranking, select_relays_from_control, write_byzantine_plan_file,
)
from meshpay.analysis.payments.metrics import extract_btvn_metrics, _read_router_events, _read_router_events_status
from meshpay.experiments.common.execution import memory_available_bytes, _run_child


def _case_spec_matches(run_dir: Path, spec: BtvnCaseSpec | None) -> bool:
    """Return True when run_dir has no saved spec mismatch against the current BtvnCaseSpec."""
    if spec is None:
        return True
    spec_file = run_dir / "btvn_case_spec.json"
    if not spec_file.is_file():
        return True
    try:
        saved = json.loads(spec_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    for key in (
        "max_store_bundles",
        "max_bundles_per_exchange",
        "duration",
        "payment_rate",
        "clients",
        "authorities",
    ):
        if key in saved and saved[key] != getattr(spec, key):
            return False
    return True


def _case_passed(run_dir: Path, spec: BtvnCaseSpec | None = None) -> bool:
    if not _case_spec_matches(run_dir, spec):
        return False
    status_file = run_dir / "btvn_run_status.json"
    metrics_file = run_dir / "btvn_metrics.json"
    if not status_file.is_file() or not metrics_file.is_file():
        return False
    try:
        return json.loads(status_file.read_text()).get("status") == "PASS"
    except (OSError, ValueError):
        return False


def _cleanup_btvn_run(run_dir: Path, spec: BtvnCaseSpec, *, retain_router_traces: bool = False) -> None:
    nodes = [f"sta{i}" for i in range(1, spec.clients + 1)] + [f"auth{i}" for i in range(1, spec.authorities + 1)]
    router_traces = [f"traces/router-{n}.jsonl" for n in nodes]
    keep_payment_reports = spec.campaign == "T+" or (run_dir / "radio_provenance.json").is_file()
    tplus_reports = ["benchmark.json", "benchmark.csv", "payment.log"] if keep_payment_reports else []
    cleanup_completed_run(
        run_dir,
        required=["manifest.json", "benchmark_config.json", "weighted_quorum_state.json",
                  "traces/payments.jsonl", "btvn_metrics.json", "btvn_run_status.json"] + tplus_reports,
        diagnostics=["console.log", "wmediumd_stats.json", "wmediumd_txop_trace.jsonl", "network_raw.jsonl"] + (router_traces if retain_router_traces else []),
        disposable=([f"{n}-spray-and-wait.log" for n in nodes]
                    + ([] if retain_router_traces else router_traces)
                    + ["traces/node_state.jsonl", "traces/kernel_radio.jsonl"]
                    + ([] if keep_payment_reports else ["benchmark.csv", "benchmark.json", "payment.log"])),
        verify=lambda: (run_dir / "btvn_metrics.json").is_file(),
        status="completed",
    )


def _metrics_valid(metrics: dict[str, Any] | None) -> bool:
    if metrics is None:
        return False
    created = metrics.get("n_created", metrics.get("payments_created", 0))
    return created > 0 and metrics.get("conflicting_valid_certificates", 0) == 0


def _try_recover_completed_run(run_dir: Path, spec: BtvnCaseSpec, seed: int,
                               *, retain_router_traces: bool = False) -> bool:
    """Recover an already-emulated run whose trace gate/post-processing failed or got interrupted."""
    if not _case_spec_matches(run_dir, spec):
        return False
    required_raw = (run_dir / "benchmark.json", run_dir / "traces/payments.jsonl",
                    run_dir / "weighted_quorum_state.json")
    if not all(path.is_file() for path in required_raw):
        return False
    status_file = run_dir / "btvn_run_status.json"
    prior_status: dict[str, Any] = {}
    if status_file.is_file():
        try:
            prior_status = json.loads(status_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if prior_status.get("exit_code") != 0:
            return False

    metrics_file = run_dir / "btvn_metrics.json"
    if metrics_file.is_file():
        metrics = json.loads(metrics_file.read_text(encoding="utf-8"))
    else:
        metrics = extract_btvn_metrics(run_dir, spec, seed)
        write_new_json(metrics_file, metrics)
    if not _metrics_valid(metrics):
        return False

    status = {
        "case_id": spec.case_id,
        "campaign": spec.campaign,
        "seed": seed,
        "started_at": prior_status.get("started_at"),
        "ended_at": prior_status.get("ended_at", time.time()),
        "exit_code": 0,
        "trace_status": "PASS",
        "router_trace_status": "PASS" if metrics.get("router_traces_complete", True) else "PARTIAL",
        "status": "PASS",
        "error": None,
    }
    status_file.write_text(json.dumps(status, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    hashes_path = run_dir / "output_hashes.json"
    if not hashes_path.exists():
        write_new_json(hashes_path, output_hashes(run_dir))
    _cleanup_btvn_run(run_dir, spec, retain_router_traces=retain_router_traces)
    return True


def prepare_staged_byzantine_plan(run_dir: Path, spec: BtvnCaseSpec) -> tuple[Path | None, Path | None, set[str]]:
    """Stage Byzantine plan outside run_dir so reserve_run can validate it and create run_dir fresh."""
    byz_plan_path, byz_users = write_byzantine_plan_file(run_dir, spec)
    if byz_plan_path is None:
        return None, None, byz_users
    staged_plan_path = run_dir.parent / f".{run_dir.name}_byzantine_plan.json"
    staged_plan_path.parent.mkdir(parents=True, exist_ok=True)
    staged_plan_path.write_bytes(byz_plan_path.read_bytes())
    byz_plan_path.unlink()
    try:
        run_dir.rmdir()
    except OSError:
        pass
    return staged_plan_path, byz_plan_path, byz_users


def execute_case(
    spec: BtvnCaseSpec,
    seed: int,
    output_root: Path,
    baseline_config: dict[str, Any],
    *,
    skip_existing: bool = True,
    wifi_mode: str = "ax5",
    channel: int | None = None,
    bw_mhz: int = 20,
    retain_router_traces: bool = False,
    enable_wmediumd_trace: bool = False,
    routing: str | None = None,
) -> dict[str, Any]:
    run_dir = output_root / spec.campaign.lower() / f"{spec.case_id}_seed{seed}"
    if skip_existing and (_case_passed(run_dir, spec) or _try_recover_completed_run(
            run_dir, spec, seed, retain_router_traces=retain_router_traces)):
        return {"case_id": spec.case_id, "seed": seed, "run_dir": str(run_dir), "status": "SKIPPED_PASS"}
    if run_dir.exists():
        archive = (
            output_root.parent
            / f"{output_root.name}_archives"
            / spec.campaign.lower()
            / f"{run_dir.name}_archived_{time.strftime('%Y%m%d_%H%M%S')}"
        )
        archive.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(run_dir), str(archive))

    expected_bytes = max(512 * 1024**2, (spec.clients + spec.authorities) * 20 * 1024**2)
    if disk_state(ROOT, expected_next_bytes=expected_bytes).level == "CRITICAL":
        raise RuntimeError("10 GiB or 10% free disk threshold would be violated")
    mem_wait_deadline = time.monotonic() + 60.0
    while memory_available_bytes() < MIN_START_MEMORY_BYTES and time.monotonic() < mem_wait_deadline:
        time.sleep(5)
    if memory_available_bytes() < MIN_START_MEMORY_BYTES:
        raise RuntimeError(
            f"host available memory ({memory_available_bytes() / (1024**3):.2f} GiB) "
            f"below {MIN_START_MEMORY_BYTES / (1024**3):.1f} GiB threshold"
        )

    staged_plan_path, byz_plan_path, byz_users = prepare_staged_byzantine_plan(run_dir, spec)
    try:
        if spec.control_case_id:
            ctrl_spec = SPEC_LOOKUP[spec.control_case_id]
            control_dir = output_root / ctrl_spec.campaign.lower() / f"{spec.control_case_id}_seed{seed}"
        else:
            control_dir = None
        if spec.control_case_id and (control_dir is None or not _case_passed(control_dir, ctrl_spec)):
            raise RuntimeError(f"paired control not passing for {spec.case_id}: {control_dir}")

        relay_targets, placement_record = select_relays_from_control(
            control_dir, spec, seed, excluded_users=byz_users
        )
        config = build_benchmark_config(
            baseline_config, spec, run_dir, seed,
            relay_targets=relay_targets, byzantine_config_path=staged_plan_path,
            wifi_mode=wifi_mode, channel=channel, bw_mhz=bw_mhz,
            routing=routing,
        )
        command = replay_command(config.to_dict(), run_dir) + ["--trace"]
        reserve_run(
            run_dir, config.to_dict(), root=ROOT,
            baseline_id=str(control_dir or DEFAULT_BASELINE),
            command=command,
            instrumentation={"enabled": True, "kernel_radio_enabled": False,
                             "directed_probes_enabled": False, "radio_frame_capture_enabled": False},
            purpose=f"btvn_{spec.campaign}_{spec.case_id}",
        )
        if byz_plan_path is not None and staged_plan_path is not None:
            byz_plan_path.write_bytes(staged_plan_path.read_bytes())
        write_new_json(run_dir / "btvn_case_spec.json", asdict(spec))
        if placement_record is not None:
            write_new_json(run_dir / "relay_placement_btvn.json", placement_record)

        timeout_s = spec.duration + spec.warmup + spec.settle_time + max(180.0, 3.0 * (spec.clients + spec.authorities))
        started = time.time()
        label = f"{spec.campaign}/{spec.case_id}_seed{seed}"
        extra_env = {"WMEDIUMD_TRACE_FILE": str(run_dir / "wmediumd_txop_trace.jsonl")} if enable_wmediumd_trace else None
        exit_code, error = _run_child(command, run_dir, timeout_s, label=label, extra_env=extra_env)
        error = failure_reason(exit_code, error, run_dir / "console.log")
    finally:
        if staged_plan_path is not None:
            staged_plan_path.unlink(missing_ok=True)

    trace_status = "PASS" if (exit_code == 0 and error is None) else "FAIL"
    metrics = None
    if exit_code == 0 and error is None:
        metrics = extract_btvn_metrics(run_dir, spec, seed)
        write_new_json(run_dir / "btvn_metrics.json", metrics)
    write_new_json(run_dir / "output_hashes.json", output_hashes(run_dir))
    passed = exit_code == 0 and error is None and _metrics_valid(metrics)
    status = {
        "case_id": spec.case_id,
        "campaign": spec.campaign,
        "seed": seed,
        "started_at": started,
        "ended_at": time.time(),
        "exit_code": exit_code,
        "trace_status": trace_status,
        "router_trace_status": (
            "PASS" if metrics and metrics.get("router_traces_complete", True)
            else "PARTIAL" if metrics else "UNKNOWN"
        ),
        "status": "PASS" if passed else "FAILED",
        "error": error,
    }
    write_new_json(run_dir / "btvn_run_status.json", status)
    if passed:
        _cleanup_btvn_run(run_dir, spec, retain_router_traces=retain_router_traces)
    return {**status, "run_dir": str(run_dir)}


def load_baseline_config(path: Path) -> dict[str, Any]:
    candidate = path / "benchmark_config.json"
    if not candidate.is_file():
        candidate = FALLBACK_BASELINE / "benchmark_config.json"
    return json.loads(candidate.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument(
        "--output-root",
        type=Path,
        default=None,
        help="Suite output directory (default: results/btvn_suite_<wifi_mode>, or results/btvn_suite for g).",
    )
    parser.add_argument("--campaign", choices=("all", "M", "C", "B", "X", "S", "T"), default="all")
    parser.add_argument(
        "--preset",
        choices=("all", "slides"),
        default="all",
        help="Optional case preset ('slides' selects only the figure/table subset).",
    )
    parser.add_argument("--seeds", type=int, nargs="+", default=[20, 21, 22])
    parser.add_argument("--cases", nargs="*", default=None, help="Optional subset of case_id values")
    parser.add_argument("--wifi-mode", choices=list(VALID_WIFI_MODES), default="ax5")
    parser.add_argument("--routing", choices=("spray-and-wait", "epidemic", "prophet"), default=None)
    parser.add_argument("--channel", type=int, default=None)
    parser.add_argument("--bw-mhz", type=int, choices=[20, 40, 80], default=20)
    parser.add_argument("--force", action="store_true", help="Re-run even if passing result exists")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--retain-router-traces", action="store_true",
                        help="Compress and retain router event traces for transport diagnosis")
    parser.add_argument("--enable-wmediumd-trace", action="store_true",
                        help="Set WMEDIUMD_TRACE_FILE per run to capture per-MPDU Wi-Fi 6 TXOP traces")
    parser.add_argument("--area-width", type=float, default=None,
                        help="Override area width in meters (base width at N=28 when combined with --constant-density)")
    parser.add_argument("--area-height", type=float, default=None,
                        help="Override area height in meters (base height at N=28 when combined with --constant-density)")
    parser.add_argument("--constant-density", action="store_true",
                        help="Scale area dimensions by sqrt(N/28) so node density stays constant and hop count grows with N")
    args = parser.parse_args()

    resolved_channel = (
        args.channel if args.channel is not None else default_channel_for_wifi_mode(args.wifi_mode)
    )
    default_out = (
        ROOT / "results/btvn_suite"
        if args.wifi_mode == "g"
        else ROOT / f"results/btvn_suite_{args.wifi_mode}"
    )
    output_root = (args.output_root if args.output_root is not None else default_out).resolve()

    all_specs = build_campaign_specs()
    selected = [
        _apply_area_override(
            spec,
            area_width=args.area_width,
            area_height=args.area_height,
            constant_density=args.constant_density,
        )
        for spec in all_specs
        if (args.campaign == "all" or spec.campaign == args.campaign)
        and (args.preset == "all" or spec.case_id in SLIDES_PRESET_CASE_IDS)
        and (args.cases is None or spec.case_id in set(args.cases))
    ]
    baseline_config = load_baseline_config(args.baseline.resolve())

    if args.dry_run:
        plan_rows = []
        for seed in args.seeds:
            for spec in selected:
                run_dir = output_root / spec.campaign.lower() / f"{spec.case_id}_seed{seed}"
                sample_targets = [f"sta{i}" for i in range(1, spec.relay_count + 1)] if spec.attack == "relay" else []
                cfg = build_benchmark_config(
                    baseline_config, spec, run_dir, seed,
                    relay_targets=sample_targets,
                    wifi_mode=args.wifi_mode,
                    channel=resolved_channel,
                    bw_mhz=args.bw_mhz,
                    routing=args.routing,
                )
                cmd = replay_command(cfg.to_dict(), run_dir) + ["--trace"]
                plan_rows.append({
                    "campaign": spec.campaign,
                    "case_id": spec.case_id,
                    "seed": seed,
                    "nodes": spec.clients + spec.authorities,
                    "clients": spec.clients,
                    "authorities": spec.authorities,
                    "run_dir": str(run_dir),
                    "command_preview": " ".join(cmd[:12]) + " ...",
                    "command": " ".join(cmd),
                })
        print(json.dumps({
            "total_runs": len(plan_rows),
            "campaigns": sorted({r["campaign"] for r in plan_rows}),
            "seeds": args.seeds,
            "wifi_mode": args.wifi_mode,
            "channel": resolved_channel,
            "bw_mhz": args.bw_mhz,
            "output_root": str(output_root),
            "disk": disk_state(ROOT).__dict__,
            "memory_available_bytes": memory_available_bytes(),
            "runs": plan_rows,
        }, indent=2))
        return 0

    if os.geteuid() != 0:
        parser.error("Mininet-WiFi real emulation requires root privileges (run with sudo)")

    output_root.mkdir(parents=True, exist_ok=True)
    total_runs = len(selected) * len(args.seeds)
    print(
        f"=== MeshPay BTVN Liveness Suite: {total_runs} planned runs "
        f"(campaigns={sorted({s.campaign for s in selected})}, seeds={args.seeds}, "
        f"wifi_mode={args.wifi_mode}, channel={resolved_channel}, bw_mhz={args.bw_mhz}) "
        f"-> {output_root} ===",
        flush=True,
    )
    results = []
    run_idx = 0
    for seed in args.seeds:
        for spec in selected:
            run_idx += 1
            run_dir = output_root / spec.campaign.lower() / f"{spec.case_id}_seed{seed}"
            est_s = spec.warmup + spec.duration + spec.settle_time
            print(
                f"[{run_idx}/{total_runs}] {spec.campaign}/{spec.case_id} (seed={seed}, "
                f"nodes={spec.clients}+{spec.authorities}, est_duration={est_s:.0f}s) -> {run_dir.name}",
                flush=True,
            )
            t0 = time.time()
            try:
                res = execute_case(
                    spec, seed, output_root, baseline_config,
                    skip_existing=not args.force,
                    wifi_mode=args.wifi_mode,
                    channel=resolved_channel,
                    bw_mhz=args.bw_mhz,
                    retain_router_traces=args.retain_router_traces,
                    enable_wmediumd_trace=args.enable_wmediumd_trace,
                    routing=args.routing,
                )
            except Exception as exc:
                res = {
                    "case_id": spec.case_id,
                    "campaign": spec.campaign,
                    "seed": seed,
                    "run_dir": str(run_dir),
                    "status": "ERROR",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            elapsed_s = time.time() - t0
            print(
                f"[{run_idx}/{total_runs}] -> {res['status']} ({spec.campaign}/{spec.case_id}_seed{seed}) "
                f"in {elapsed_s:.1f}s"
                + (f" [error={res.get('error')}]" if res.get("error") else ""),
                flush=True,
            )
            results.append(res)
            summary_path = output_root / "btvn_suite_progress.json"
            summary_path.write_text(json.dumps({"updated_at": time.time(), "runs": results}, indent=2) + "\n")
    print(json.dumps({"completed": len(results), "output_root": str(output_root)}, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
