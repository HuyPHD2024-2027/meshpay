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


from meshpay.experiments.liveness.specs import BtvnCaseSpec
from meshpay.analysis.payments.metrics import _read_router_events


def control_transit_ranking(control_dir: Path, clients: int) -> list[dict[str, Any]]:
    """Rank user stations by observed benign transit forwards in a paired control run."""
    users = [f"sta{i}" for i in range(1, clients + 1)]
    rows = []
    for node in users:
        events = _read_router_events(control_dir, node)
        attempts = {
            (e.get("exchange_id"), e.get("bundle_id")): e
            for e in events
            if e.get("event") == "bundle_forward_attempted"
        }
        forwards = sum(
            1
            for e in events
            if e.get("event") == "bundle_forward_succeeded"
            and (attempt := attempts.get((e.get("exchange_id"), e.get("bundle_id")))) is not None
            and attempt.get("src") != node
            and attempt.get("dst") != node
        )
        rows.append({"node": node, "benign_transit_forwards": forwards})
    return sorted(rows, key=lambda r: (-r["benign_transit_forwards"], r["node"]))

def select_relays_from_control(
    control_dir: Path | None,
    spec: BtvnCaseSpec,
    seed: int,
    *,
    excluded_users: set[str] | None = None,
) -> tuple[list[str], dict[str, Any] | None]:
    """Deterministically select relay targets for an attack run from a paired control."""
    if spec.attack != "relay" or spec.relay_count <= 0:
        return [], None
    excluded = set(excluded_users or ())
    users = [f"sta{i}" for i in range(1, spec.clients + 1) if f"sta{i}" not in excluded]
    if len(users) < spec.relay_count:
        raise ValueError(f"{spec.case_id}: need {spec.relay_count} eligible relay users, found {len(users)}")

    if control_dir is not None and control_dir.is_dir():
        ranking = [r for r in control_transit_ranking(control_dir, spec.clients) if r["node"] not in excluded]
    else:
        ranking = [{"node": u, "benign_transit_forwards": 0} for u in users]

    if spec.relay_selection == "random":
        rng = random.Random(seed + 1337)
        selected = sorted(rng.sample(users, spec.relay_count))
    elif spec.relay_selection == "fast_mules":
        pool = [r for r in ranking if int(r["node"][3:]) % 2 == 0]
        selected = [r["node"] for r in pool[: spec.relay_count]]
    elif spec.relay_selection == "slow_nodes":
        pool = [r for r in ranking if int(r["node"][3:]) % 2 == 1]
        selected = [r["node"] for r in pool[: spec.relay_count]]
    else:
        selected = [r["node"] for r in ranking[: spec.relay_count]]

    if len(selected) != spec.relay_count:
        raise ValueError(f"{spec.case_id}: selected {len(selected)} relays, expected {spec.relay_count}")
    return selected, {
        "selection_mode": spec.relay_selection,
        "selected_targets": selected,
        "excluded_byzantine_users": sorted(excluded),
        "control_dir": str(control_dir) if control_dir else None,
        "ranking": ranking,
    }

def write_byzantine_plan_file(run_dir: Path, spec: BtvnCaseSpec) -> tuple[Path | None, set[str]]:
    """Create a deterministic byzantine_config.json when Byzantine users or authorities exist."""
    if spec.byzantine_authorities <= 0 and spec.byzantine_users <= 0:
        return None, set()

    user_profile: dict[str, Any] = {"behavior": spec.user_behavior, "activation": "always", "probability": 1.0}
    if spec.user_behavior == "flood":
        user_profile["parameters"] = {"burst_size": 8, "max_messages": 256, "max_per_trigger": 8}

    auth_profile: dict[str, Any] = {
        "behavior": spec.authority_behavior,
        "activation": "always",
        "probability": 1.0,
        "delay_seconds": spec.authority_delay_s,
    }
    plan = {
        "users": {
            "selection": {"count": spec.byzantine_users},
            "profile": user_profile,
        },
        "authorities": {
            "selection": {"count": spec.byzantine_authorities},
            "profile": auth_profile,
        },
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    plan_path = run_dir / "btvn_byzantine_plan.json"
    plan_path.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Resolve user names deterministically using the same helper so relay selection excludes them.
    from meshpay.payments.byzantine_nodes import load_byzantine_plan
    loaded = load_byzantine_plan(plan_path)
    user_names = [f"sta{i}" for i in range(1, spec.clients + 1)]
    auth_names = [f"auth{i}" for i in range(1, spec.authorities + 1)]
    resolved = loaded.resolve(user_names, auth_names, {a: 100 for a in auth_names}, 0)
    return plan_path, set(resolved["users"]["byzantine"])

def build_benchmark_config(
    baseline_config: dict[str, Any],
    spec: BtvnCaseSpec,
    run_dir: Path,
    seed: int,
    *,
    relay_targets: list[str] | None = None,
    byzantine_config_path: Path | None = None,
    wifi_mode: str = "ax5",
    channel: int | None = None,
    bw_mhz: int = 20,
    routing: str | None = None,
) -> MeshPayBenchmarkConfig:
    """Build and validate a MeshPayBenchmarkConfig for a BtvnCaseSpec."""
    resolved_channel = channel if channel is not None else default_channel_for_wifi_mode(wifi_mode)
    effective_routing = routing or spec.routing
    values = {field.name: baseline_config[field.name] for field in fields(MeshPayBenchmarkConfig)
              if field.name in baseline_config}
    target_payments = math.ceil(spec.payment_rate * spec.duration)
    accounts_per_station = max(100, math.ceil(target_payments / max(1, spec.clients)) + 10)
    values.update(
        routing=effective_routing,
        medium="adhoc",
        wifi_mode=wifi_mode,
        channel=resolved_channel,
        bw_mhz=bw_mhz,
        clients=spec.clients,
        authorities=spec.authorities,
        accounts_per_station=accounts_per_station,
        payment_rate=spec.payment_rate,
        duration=spec.duration,
        warmup=spec.warmup,
        settle_time=spec.settle_time,
        max_submit_workers=max(8, min(spec.clients, 16)),
        seed=seed,
        log_dir=run_dir,
        clean=False,
        plot=False,
        no_mobility=spec.no_mobility,
        static_topology=spec.static_topology,
        mobility_profile=spec.mobility_profile,
        min_velocity=spec.min_velocity,
        max_velocity=spec.max_velocity,
        area_width=spec.area_width,
        area_height=spec.area_height,
        node_range=spec.node_range,
        max_bundles_per_exchange=spec.max_bundles_per_exchange,
        max_bytes_per_exchange=spec.max_bytes_per_exchange,
        max_store_bundles=spec.max_store_bundles,
        max_store_bytes=spec.max_store_bytes,
        attack=spec.attack,
        attack_tpre=spec.attack_tpre,
        attack_tatk=spec.attack_tatk,
        attack_tpost=spec.attack_tpost,
        attack_target_count=str(spec.relay_count) if spec.attack == "relay" else "auto",
        target_role="user" if spec.attack == "relay" else "both",
        target_composition="honest",
        relay_policy=spec.relay_policy,
        relay_probability=spec.relay_probability,
        relay_delay_s=spec.relay_delay_s,
        relay_targets=tuple(relay_targets) if relay_targets else None,
        byzantine_config=byzantine_config_path,
        keep_debug_logs=True,
        run_fingerprint=None,
    )
    config = MeshPayBenchmarkConfig(**values)
    config.validate()
    return config
