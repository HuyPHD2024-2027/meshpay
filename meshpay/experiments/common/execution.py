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




def memory_available_bytes() -> int:
    return next(
        int(line.split()[1]) * 1024
        for line in Path("/proc/meminfo").read_text().splitlines()
        if line.startswith("MemAvailable:")
    )

def _terminate_process_group(child: subprocess.Popen[Any]) -> None:
    for sig, grace in ((signal.SIGINT, 30), (signal.SIGTERM, 10), (signal.SIGKILL, 5)):
        try:
            os.killpg(child.pid, sig)
        except ProcessLookupError:
            break
        try:
            child.wait(timeout=grace)
            break
        except subprocess.TimeoutExpired:
            continue

def _latest_console_milestone(console_path: Path) -> str:
    try:
        lines = [ln.strip() for ln in console_path.read_text(errors="replace").splitlines() if ln.strip().startswith("***")]
        return lines[-1].removeprefix("*** ").strip() if lines else "initializing"
    except OSError:
        return "initializing"

def _payment_progress_counts(run_dir: Path) -> tuple[int, int]:
    payments_path = run_dir / "traces/payments.jsonl"
    if not payments_path.is_file():
        return 0, 0
    created_cnt, confirmed_cnt = 0, 0
    try:
        for line in payments_path.read_text(errors="replace").splitlines():
            if '"payment_created"' in line:
                created_cnt += 1
            elif '"confirmation_created"' in line:
                confirmed_cnt += 1
    except OSError:
        pass
    return created_cnt, confirmed_cnt

def _run_child(command: list[str], run_dir: Path, timeout_s: float, label: str = "",
               extra_env: dict[str, str] | None = None) -> tuple[int | None, str | None]:
    console_path = run_dir / "console.log"
    resource_path = run_dir / "host_resources.jsonl"
    child_env = {**os.environ, "PYTHONPATH": str(ROOT), **(extra_env or {})}
    def cpu_ticks() -> tuple[int, int]:
        fields = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
        return sum(fields), fields[3] + fields[4]

    previous_cpu: tuple[int, int] | None = None
    with console_path.open("x") as output, resource_path.open("x") as resources:
        child = subprocess.Popen(
            command, cwd=ROOT, env=child_env, stdout=output, stderr=subprocess.STDOUT, start_new_session=True
        )
        start = time.monotonic()
        last_print = start
        failure = None
        try:
            while child.poll() is None:
                try:
                    load = [float(v) for v in Path("/proc/loadavg").read_text().split()[:3]]
                    mem = memory_available_bytes()
                    current_cpu = cpu_ticks()
                    total_delta = current_cpu[0] - previous_cpu[0] if previous_cpu else 0
                    idle_delta = current_cpu[1] - previous_cpu[1] if previous_cpu else 0
                    cpu_pct = 100.0 * (1.0 - idle_delta / total_delta) if total_delta > 0 else None
                    previous_cpu = current_cpu
                    resources.write(json.dumps({
                        "time": time.time(),
                        "load_average": load,
                        "memory_available_bytes": mem,
                        "host_cpu_utilization_pct": cpu_pct,
                        "disk_free_bytes": disk_state(ROOT).free_bytes,
                    }) + "\n")
                    resources.flush()
                except (OSError, ValueError, StopIteration):
                    load = [0.0, 0.0, 0.0]
                    mem = 0
                now_mono = time.monotonic()
                elapsed = now_mono - start
                if now_mono - last_print >= 15.0:
                    milestone = _latest_console_milestone(console_path)
                    p_created, p_conf = _payment_progress_counts(run_dir)
                    print(
                        f"    ... [{label}] elapsed={elapsed:5.0f}s/{timeout_s:.0f}s | "
                        f"stage='{milestone}' | payments={p_conf}/{p_created} certified | "
                        f"load={load[0]:.2f} mem_avail={mem / (1024**3):.1f}GiB",
                        flush=True,
                    )
                    last_print = now_mono
                if disk_state(ROOT).level == "CRITICAL":
                    failure = "disk reserve reached during BTVN suite run"
                elif memory_available_bytes() < MIN_RUNNING_MEMORY_BYTES:
                    failure = "memory reserve reached during BTVN suite run"
                elif elapsed > timeout_s:
                    failure = "BTVN suite run timed out"
                if failure:
                    print(f"    ! [{label}] aborting child process group: {failure}", flush=True)
                    _terminate_process_group(child)
                    break
                time.sleep(5)
        except BaseException:
            print(f"\n    ! [{label}] interrupted — cleaning up child process group (PID {child.pid})...", flush=True)
            _terminate_process_group(child)
            raise
        return child.poll(), failure
