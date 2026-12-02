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

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dtn.tracing import read_traces
from experiments.storage_manager import cleanup_completed_run, disk_state
from meshpay.benchmark.payment_config import (
    MeshPayBenchmarkConfig,
    VALID_WIFI_MODES,
    default_channel_for_wifi_mode,
)
from meshpay.benchmark.run_artifacts import (
    failure_reason,
    output_hashes,
    replay_command,
    reserve_run,
    write_new_json,
)

DEFAULT_BASELINE = ROOT / "experiments/configs/btvn_baseline"
FALLBACK_BASELINE = ROOT / "tests/fixtures/benign_preflight"
MIN_START_MEMORY_BYTES = 2 * 1024**3
MIN_RUNNING_MEMORY_BYTES = 1024 * 1024**2


@dataclass(frozen=True)
class BtvnCaseSpec:
    """Declarative specification for one real Mininet-WiFi BTVN experiment."""

    case_id: str
    campaign: str
    description: str
    clients: int = 20
    authorities: int = 8
    no_mobility: bool = False
    static_topology: str = "line"
    mobility_profile: str = "uniform"
    min_velocity: float = 3.0
    max_velocity: float = 5.0
    routing: str = "spray-and-wait"
    area_width: float = 200.0
    area_height: float = 160.0
    node_range: float = 30.0
    payment_rate: float = 0.1
    duration: float = 180.0
    warmup: float = 10.0
    settle_time: float = 120.0
    max_bundles_per_exchange: int = 64
    max_bytes_per_exchange: int = 1048576
    max_store_bundles: int = 0
    max_store_bytes: int = 0
    attack: str = "none"
    attack_tpre: float = 60.0
    attack_tatk: float = 180.0
    attack_tpost: float = 120.0
    relay_policy: str = "honest"
    relay_probability: float = 0.0
    relay_delay_s: float = 0.0
    relay_count: int = 0
    relay_selection: str = "none"
    control_case_id: str | None = None
    byzantine_authorities: int = 0
    authority_behavior: str = "honest"
    authority_delay_s: float = 0.0
    byzantine_users: int = 0
    user_behavior: str = "honest"


def _scaled_dims(clients: int, authorities: int, base_width: float = 200.0, base_height: float = 160.0) -> tuple[float, float]:
    scale = math.sqrt((clients + authorities) / 28.0)
    return round(base_width * scale, 2), round(base_height * scale, 2)


def _apply_area_override(
    spec: BtvnCaseSpec,
    *,
    area_width: float | None = None,
    area_height: float | None = None,
    constant_density: bool = False,
) -> BtvnCaseSpec:
    if area_width is None and area_height is None and not constant_density:
        return spec
    base_w = float(area_width) if area_width is not None else spec.area_width
    base_h = float(area_height) if area_height is not None else spec.area_height
    if constant_density:
        w, h = _scaled_dims(spec.clients, spec.authorities, base_width=base_w, base_height=base_h)
    else:
        w, h = round(base_w, 2), round(base_h, 2)
    return replace(spec, area_width=w, area_height=h)


def build_campaign_specs() -> list[BtvnCaseSpec]:
    """Return the complete ordered experimental matrix for M, C, B, X, and S."""
    specs: list[BtvnCaseSpec] = []

    # ------------------------------------------------------------------
    # Campaign M: Mobility & Mixed-Speed Regimes (Base 20c + 8a)
    # ------------------------------------------------------------------
    specs.extend([
        BtvnCaseSpec("m_static_compact", "M", "Static compact 28-node grid (180x120 m)",
                     no_mobility=True, static_topology="compact_grid_28",
                     area_width=180.0, area_height=120.0),
        BtvnCaseSpec("m_low", "M", "Uniform low mobility (0.5-2 m/s)",
                     min_velocity=0.5, max_velocity=2.0),
        BtvnCaseSpec("m_medium", "M", "Uniform medium mobility (3-5 m/s)",
                     min_velocity=3.0, max_velocity=5.0),
        BtvnCaseSpec("m_high", "M", "Uniform high mobility (8-12 m/s)",
                     min_velocity=8.0, max_velocity=12.0),
        BtvnCaseSpec("m_mixed_bimodal", "M", "Mixed bimodal mobility: 50% slow (0.5-2) + 50% fast data-mules (8-12 m/s)",
                     mobility_profile="mixed_bimodal", min_velocity=0.5, max_velocity=12.0),
        BtvnCaseSpec("m_static_auth_mobile_client", "M", "Quasi-static authorities (0.1-0.2) + mobile clients (3-5 m/s)",
                     mobility_profile="static_auth_mobile_client", min_velocity=3.0, max_velocity=5.0),
        BtvnCaseSpec("m_fast_auth_slow_client", "M", "Fast mobile authorities (8-12) + slow clients (0.5-2 m/s)",
                     mobility_profile="fast_auth_slow_client", min_velocity=0.5, max_velocity=12.0),
        BtvnCaseSpec("m_static_sparse", "M", "Static sparse disconnected stress line (60 m spacing)",
                     no_mobility=True, static_topology="sparse",
                     area_width=1670.0, area_height=120.0),
    ])

    # ------------------------------------------------------------------
    # Campaign C: Contact Capacity & Relay Buffer Limits (Base 20c + 8a)
    # ------------------------------------------------------------------
    for profile_key, profile, vmin, vmax in (
        ("medium", "uniform", 3.0, 5.0),
        ("bimodal", "mixed_bimodal", 0.5, 12.0),
    ):
        for store_cap in (8, 16, 32, 64, 0):
            label = "unbounded" if store_cap == 0 else str(store_cap)
            specs.append(BtvnCaseSpec(
                f"c_store_{label}_{profile_key}", "C",
                f"Relay store capacity {label} bundles at 0.25 tx/s ({profile_key})",
                mobility_profile=profile, min_velocity=vmin, max_velocity=vmax,
                payment_rate=0.25, max_store_bundles=store_cap,
            ))

    for bw_cap in (1, 2, 4, 8, 32):
        specs.append(BtvnCaseSpec(
            f"c_bw_{bw_cap}_medium", "C",
            f"Contact transfer budget {bw_cap} bundles/exchange at 0.25 tx/s (medium)",
            payment_rate=0.25, max_bundles_per_exchange=bw_cap,
        ))

    for rate_label, rate in (("010", 0.1), ("025", 0.25), ("050", 0.5)):
        for speed_key, profile, vmin, vmax in (
            ("low", "uniform", 0.5, 2.0),
            ("medium", "uniform", 3.0, 5.0),
            ("high", "uniform", 8.0, 12.0),
            ("bimodal", "mixed_bimodal", 0.5, 12.0),
        ):
            specs.append(BtvnCaseSpec(
                f"c_cap_rate{rate_label}_{speed_key}", "C",
                f"Joint finite capacity (store=16, bw=4) at {rate} tx/s ({speed_key})",
                mobility_profile=profile, min_velocity=vmin, max_velocity=vmax,
                payment_rate=rate, max_store_bundles=16, max_bundles_per_exchange=4,
            ))

    # ------------------------------------------------------------------
    # Campaign B: Byzantine Relays & Byzantine Authorities (Base 20c + 8a)
    # ------------------------------------------------------------------
    specs.append(BtvnCaseSpec(
        "b_ctrl_medium", "B", "Benign 360s medium-mobility paired control (20c + 8a)",
        duration=360.0,
    ))
    for count in (2, 4, 6):
        specs.append(BtvnCaseSpec(
            f"b_relay_top_{count}", "B",
            f"{count} top-centrality Byzantine client relays (drop_all)",
            duration=360.0, attack="relay", relay_policy="drop_all",
            relay_count=count, relay_selection="top_centrality",
            control_case_id="b_ctrl_medium",
        ))
        specs.append(BtvnCaseSpec(
            f"b_relay_rand_{count}", "B",
            f"{count} randomly chosen Byzantine client relays (drop_all)",
            duration=360.0, attack="relay", relay_policy="drop_all",
            relay_count=count, relay_selection="random",
            control_case_id="b_ctrl_medium",
        ))
    specs.extend([
        BtvnCaseSpec("b_relay_top_4_drop_req", "B", "4 top-centrality relays dropping TransferOrder only",
                     duration=360.0, attack="relay", relay_policy="drop_transfer_order",
                     relay_count=4, relay_selection="top_centrality", control_case_id="b_ctrl_medium"),
        BtvnCaseSpec("b_relay_top_4_drop_app", "B", "4 top-centrality relays dropping SignedTransferOrder only",
                     duration=360.0, attack="relay", relay_policy="drop_signed_transfer_order",
                     relay_count=4, relay_selection="top_centrality", control_case_id="b_ctrl_medium"),
        BtvnCaseSpec("b_relay_top_4_delay15", "B", "4 top-centrality relays delaying transit bundles by 15s",
                     duration=360.0, attack="relay", relay_policy="delay", relay_delay_s=15.0,
                     relay_count=4, relay_selection="top_centrality", control_case_id="b_ctrl_medium"),
    ])

    for fa in (1, 2, 3):
        specs.append(BtvnCaseSpec(
            f"b_auth_silent_{fa}", "B",
            f"{fa} silent Byzantine authorities out of 8 (medium mobility)",
            byzantine_authorities=fa, authority_behavior="silent",
        ))
    specs.extend([
        BtvnCaseSpec("b_auth_invalid_2", "B", "2 Byzantine authorities returning invalid signatures",
                     byzantine_authorities=2, authority_behavior="sign_invalid"),
        BtvnCaseSpec("b_auth_delay15_2", "B", "2 Byzantine authorities delaying approval by 15s",
                     byzantine_authorities=2, authority_behavior="delay", authority_delay_s=15.0),
    ])

    for fa in (1, 2):
        for fr in (2, 4):
            specs.append(BtvnCaseSpec(
                f"b_joint_fa{fa}_fr{fr}", "B",
                f"Joint {fa} silent Byzantine authorities + {fr} top-centrality Byzantine client relays",
                duration=360.0, attack="relay", relay_policy="drop_all",
                relay_count=fr, relay_selection="top_centrality",
                control_case_id="b_ctrl_medium",
                byzantine_authorities=fa, authority_behavior="silent",
            ))

    # ------------------------------------------------------------------
    # Campaign X: Mixed 3-Condition Interactions (Mobility x Capacity x Byzantine)
    # ------------------------------------------------------------------
    specs.extend([
        BtvnCaseSpec("x_ctrl_low_tightcap", "X", "Benign low-speed tight-capacity control (store=16, bw=2, 0.25 tx/s)",
                     min_velocity=0.5, max_velocity=2.0, payment_rate=0.25, duration=360.0,
                     max_store_bundles=16, max_bundles_per_exchange=2),
        BtvnCaseSpec("x_ctrl_high_tightcap", "X", "Benign high-speed tight-capacity control (store=16, bw=2, 0.25 tx/s)",
                     min_velocity=8.0, max_velocity=12.0, payment_rate=0.25, duration=360.0,
                     max_store_bundles=16, max_bundles_per_exchange=2),
        BtvnCaseSpec("x_ctrl_bimodal_tightcap", "X", "Benign mixed-bimodal tight-capacity control (store=16, bw=2, 0.25 tx/s)",
                     mobility_profile="mixed_bimodal", min_velocity=0.5, max_velocity=12.0,
                     payment_rate=0.25, duration=360.0, max_store_bundles=16, max_bundles_per_exchange=2),
        BtvnCaseSpec("x_low_tightcap_top2", "X", "Low speed + tight capacity + 2 top-centrality relays",
                     min_velocity=0.5, max_velocity=2.0, payment_rate=0.25, duration=360.0,
                     max_store_bundles=16, max_bundles_per_exchange=2,
                     attack="relay", relay_policy="drop_all", relay_count=2,
                     relay_selection="top_centrality", control_case_id="x_ctrl_low_tightcap"),
        BtvnCaseSpec("x_high_tightcap_top2", "X", "High speed + tight capacity + 2 top-centrality relays",
                     min_velocity=8.0, max_velocity=12.0, payment_rate=0.25, duration=360.0,
                     max_store_bundles=16, max_bundles_per_exchange=2,
                     attack="relay", relay_policy="drop_all", relay_count=2,
                     relay_selection="top_centrality", control_case_id="x_ctrl_high_tightcap"),
        BtvnCaseSpec("x_bimodal_tightcap_fastmules2", "X", "Mixed bimodal + tight capacity + 2 fast data-mule relays compromised",
                     mobility_profile="mixed_bimodal", min_velocity=0.5, max_velocity=12.0,
                     payment_rate=0.25, duration=360.0, max_store_bundles=16, max_bundles_per_exchange=2,
                     attack="relay", relay_policy="drop_all", relay_count=2,
                     relay_selection="fast_mules", control_case_id="x_ctrl_bimodal_tightcap"),
        BtvnCaseSpec("x_bimodal_tightcap_slownodes2", "X", "Mixed bimodal + tight capacity + 2 slow relays compromised",
                     mobility_profile="mixed_bimodal", min_velocity=0.5, max_velocity=12.0,
                     payment_rate=0.25, duration=360.0, max_store_bundles=16, max_bundles_per_exchange=2,
                     attack="relay", relay_policy="drop_all", relay_count=2,
                     relay_selection="slow_nodes", control_case_id="x_ctrl_bimodal_tightcap"),
        BtvnCaseSpec("x_bimodal_tightcap_top4_fa1", "X", "Triple stress: mixed bimodal + tight capacity + 4 top relays + 1 silent authority",
                     mobility_profile="mixed_bimodal", min_velocity=0.5, max_velocity=12.0,
                     payment_rate=0.25, duration=360.0, max_store_bundles=16, max_bundles_per_exchange=2,
                     attack="relay", relay_policy="drop_all", relay_count=4,
                     relay_selection="top_centrality", control_case_id="x_ctrl_bimodal_tightcap",
                     byzantine_authorities=1, authority_behavior="silent"),
        BtvnCaseSpec("x_ctrl_medium_tightcap", "X", "Benign medium-speed tight-capacity control (store=16, bw=4, 0.25 tx/s)",
                     payment_rate=0.25, duration=360.0, max_store_bundles=16, max_bundles_per_exchange=4),
        BtvnCaseSpec("x_medium_tightcap_flood2", "X", "Capacity exhaustion: 2 flooding clients under tight store/bw",
                     payment_rate=0.25, duration=360.0, max_store_bundles=16, max_bundles_per_exchange=4,
                     byzantine_users=2, user_behavior="flood"),
        BtvnCaseSpec("x_medium_tightcap_flood2_top2", "X", "Capacity exhaustion: 2 flooding clients + 2 drop relays under tight store/bw",
                     payment_rate=0.25, duration=360.0, max_store_bundles=16, max_bundles_per_exchange=4,
                     attack="relay", relay_policy="drop_all", relay_count=2,
                     relay_selection="top_centrality", control_case_id="x_ctrl_medium_tightcap",
                     byzantine_users=2, user_behavior="flood"),
    ])

    # ------------------------------------------------------------------
    # Campaign S: Multi-Scale Real Mininet-WiFi Node Populations
    # ------------------------------------------------------------------
    for clients, authorities in ((10, 4), (20, 8), (30, 12), (40, 16)):
        w, h = _scaled_dims(clients, authorities)
        specs.append(BtvnCaseSpec(
            f"s_constdens_{clients}c_{authorities}a", "S",
            f"Constant-density joint scale ({clients} clients, {authorities} authorities, {w}x{h} m)",
            clients=clients, authorities=authorities, area_width=w, area_height=h,
        ))

    for clients in (10, 20, 30, 40):
        ctrl_id = f"s_density_{clients}c_8a_ctrl"
        specs.append(BtvnCaseSpec(
            ctrl_id, "S",
            f"Fixed-area (200x160 m) client density control ({clients} clients, 8 authorities)",
            clients=clients, authorities=8, duration=360.0,
        ))
        byz_cnt = max(1, round(0.20 * clients))
        specs.append(BtvnCaseSpec(
            f"s_density_{clients}c_8a_byz20", "S",
            f"Fixed-area client density under 20% ({byz_cnt}/{clients}) top-centrality Byzantine relays",
            clients=clients, authorities=8, duration=360.0,
            attack="relay", relay_policy="drop_all", relay_count=byz_cnt,
            relay_selection="top_centrality", control_case_id=ctrl_id,
        ))

    for authorities in (4, 8, 12, 16):
        specs.append(BtvnCaseSpec(
            f"s_authscale_20c_{authorities}a", "S",
            f"Authority committee scaling (20 clients, {authorities} authorities, 200x160 m)",
            clients=20, authorities=authorities,
        ))

    # ------------------------------------------------------------------
    # Campaign T: Fixed 200x160 m Node-Density Sweep x Auth Size (8/16/24) x Rate (Epidemic)
    # ------------------------------------------------------------------
    clients_by_auth = {
        8: (8, 16, 24, 32, 40, 48, 56),   # N = 16..64 (5.0..20.0 n/10^4 m^2)
        16: (8, 16, 24, 32, 40, 48),      # N = 24..64 (7.5..20.0 n/10^4 m^2)
        24: (8, 16, 24, 32, 40),          # N = 32..64 (10.0..20.0 n/10^4 m^2)
    }
    for authorities, client_counts in clients_by_auth.items():
        for clients in client_counts:
            for rate in (0.5, 1.0, 2.0, 5.0):
                rate_code = f"{int(round(rate * 10)):03d}"
                n_total = clients + authorities
                tx_60s = int(round(rate * 60.0))
                specs.append(BtvnCaseSpec(
                    f"t_dens_{clients}c_{authorities}a_r{rate_code}",
                    "T",
                    f"60s density sweep (200x160 m, {n_total} nodes = {clients}c+{authorities}a, "
                    f"{rate} tx/s = {tx_60s} tx/60s, epidemic)",
                    clients=clients,
                    authorities=authorities,
                    routing="epidemic",
                    area_width=200.0,
                    area_height=160.0,
                    payment_rate=rate,
                    duration=60.0,
                    warmup=10.0,
                    settle_time=60.0,
                    max_store_bundles=1024,
                    max_bundles_per_exchange=128,
                ))

    return specs


SPEC_LOOKUP = {spec.case_id: spec for spec in build_campaign_specs()}

SLIDES_PRESET_CASE_IDS: frozenset[str] = frozenset({
    # M: all 8 mobility regimes (L1a, L1b, L4, L6, Drop Table)
    "m_static_compact",
    "m_low",
    "m_medium",
    "m_high",
    "m_mixed_bimodal",
    "m_static_auth_mobile_client",
    "m_fast_auth_slow_client",
    "m_static_sparse",
    # C: medium storage/bw sweeps + load x mobility grid (L2a, L2b, Drop Table)
    "c_store_8_medium",
    "c_store_16_medium",
    "c_store_32_medium",
    "c_store_64_medium",
    "c_store_unbounded_medium",
    "c_bw_1_medium",
    "c_bw_2_medium",
    "c_bw_4_medium",
    "c_bw_8_medium",
    "c_bw_32_medium",
    "c_cap_rate010_low",
    "c_cap_rate010_medium",
    "c_cap_rate010_high",
    "c_cap_rate010_bimodal",
    "c_cap_rate025_low",
    "c_cap_rate025_medium",
    "c_cap_rate025_high",
    "c_cap_rate025_bimodal",
    "c_cap_rate050_low",
    "c_cap_rate050_medium",
    "c_cap_rate050_high",
    "c_cap_rate050_bimodal",
    # B: plotted Byzantine relay + authority + joint curves (L3, L3b, L6, Drop Table)
    "b_ctrl_medium",
    "b_relay_top_2",
    "b_relay_top_4",
    "b_relay_top_6",
    "b_relay_rand_2",
    "b_relay_rand_4",
    "b_relay_rand_6",
    "b_auth_silent_1",
    "b_auth_silent_2",
    "b_auth_silent_3",
    "b_joint_fa1_fr2",
    "b_joint_fa1_fr4",
    "b_joint_fa2_fr2",
    "b_joint_fa2_fr4",
    # X: 3-condition interaction + flood stress (L4, Drop Table)
    "x_ctrl_low_tightcap",
    "x_low_tightcap_top2",
    "x_ctrl_high_tightcap",
    "x_high_tightcap_top2",
    "x_ctrl_bimodal_tightcap",
    "x_bimodal_tightcap_fastmules2",
    "x_ctrl_medium_tightcap",
    "x_medium_tightcap_flood2",
    # S: density & authority scaling (L5, L8b, Drop Table)
    "s_density_10c_8a_ctrl",
    "s_density_20c_8a_ctrl",
    "s_density_30c_8a_ctrl",
    "s_density_40c_8a_ctrl",
    "s_density_10c_8a_byz20",
    "s_density_20c_8a_byz20",
    "s_density_30c_8a_byz20",
    "s_density_40c_8a_byz20",
    "s_authscale_20c_4a",
    "s_authscale_20c_8a",
    "s_authscale_20c_12a",
    "s_authscale_20c_16a",
    # T: all 30 60s node x offered-tx scalability cases (L7, L8a, Drop Table)
    *{spec.case_id for spec in build_campaign_specs() if spec.campaign == "T"},
})


def memory_available_bytes() -> int:
    return next(
        int(line.split()[1]) * 1024
        for line in Path("/proc/meminfo").read_text().splitlines()
        if line.startswith("MemAvailable:")
    )


def _read_router_events(run_dir: Path, node: str) -> list[dict]:
    plain = run_dir / f"traces/router-{node}.jsonl"
    if plain.is_file():
        return read_traces([plain])
    gz = plain.with_suffix(plain.suffix + ".gz")
    if gz.is_file():
        with gzip.open(gz, "rt", encoding="utf-8") as stream:
            return [json.loads(line) for line in stream if line.strip()]
    return []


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
    from meshpay.offline.byzantine_nodes import load_byzantine_plan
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


def extract_btvn_metrics(run_dir: Path, spec: BtvnCaseSpec, seed: int) -> dict[str, Any]:
    """Compute observed quorum, TTQ, capacity-drop, relay, and safety metrics from traces."""
    config = json.loads((run_dir / "benchmark_config.json").read_text())
    report = json.loads((run_dir / "benchmark.json").read_text())
    state = json.loads((run_dir / "weighted_quorum_state.json").read_text())
    safety = json.loads((run_dir / "byzantine_safety.json").read_text()) if (run_dir / "byzantine_safety.json").is_file() else {}
    host_cpu_samples: list[float] = []
    host_load1_samples: list[float] = []
    resource_path = run_dir / "host_resources.jsonl"
    if resource_path.is_file():
        for line in resource_path.read_text(encoding="utf-8").splitlines():
            try:
                sample = json.loads(line)
                cpu = sample.get("host_cpu_utilization_pct")
                if cpu is not None:
                    host_cpu_samples.append(float(cpu))
                loads = sample.get("load_average")
                if loads:
                    host_load1_samples.append(float(loads[0]))
            except (ValueError, TypeError):
                continue
    events = read_traces([run_dir / "traces/payments.jsonl"])
    snap = state["snapshots"][str(state["current_epoch"])]
    total_w = snap["total_weight_units"]
    thresh_w = 2 * total_w // 3 + 1

    created: dict[str, float] = {}
    confirmed: dict[str, float] = {}
    accepted: dict[str, float] = {}
    returned_weight: dict[str, dict[str, tuple[float, int]]] = {}
    hops_to_auth: list[int] = []
    hops_back: list[int] = []

    for ev in events:
        kind = ev.get("event")
        oid = str(ev.get("order_id", ""))
        t = float(ev.get("time", 0.0))
        if kind == "payment_created" and oid:
            created[oid] = t
            returned_weight.setdefault(oid, {})
        elif kind == "transfer_order_delivered_to_authority":
            hops = ev.get("hops")
            if isinstance(hops, list) and len(hops) >= 1:
                hops_to_auth.append(max(0, len(hops) - 1))
        elif kind == "signed_transfer_order_delivered_to_collector" and oid and ev.get("accepted_by_collector") is True:
            auth = str(ev.get("authority"))
            w = int(ev.get("authority_weight_units", 0))
            if auth not in returned_weight.get(oid, {}) or t < returned_weight[oid][auth][0]:
                returned_weight.setdefault(oid, {})[auth] = (t, w)
            hops = ev.get("hops")
            if isinstance(hops, list) and len(hops) >= 1:
                hops_back.append(max(0, len(hops) - 1))
        elif kind == "confirmation_created" and oid:
            if oid not in confirmed or t < confirmed[oid]:
                confirmed[oid] = t
        elif kind == "payment_accepted" and oid:
            if oid not in accepted or t < accepted[oid]:
                accepted[oid] = t

    n_total = len(created)
    n_cert_60 = sum(1 for oid, t0 in created.items() if confirmed.get(oid, math.inf) <= t0 + 60.0)
    n_cert_120 = sum(1 for oid, t0 in created.items() if confirmed.get(oid, math.inf) <= t0 + 120.0)
    p60 = n_cert_60 / n_total if n_total else 0.0
    p120 = n_cert_120 / n_total if n_total else 0.0
    p_end = len(confirmed) / n_total if n_total else 0.0
    ttqs = sorted(confirmed[oid] - t0 for oid, t0 in created.items() if oid in confirmed)
    mean_ret_w = (
        statistics.mean(
            sum(w for t_arr, w in returned_weight[oid].values() if t_arr - created[oid] <= 120.0) / total_w
            for oid in created
        )
        if n_total and total_w
        else 0.0
    )
    avg_hops_to = statistics.mean(hops_to_auth) if hops_to_auth else None
    avg_hops_ret = statistics.mean(hops_back) if hops_back else None
    avg_roundtrip_hops = (
        (avg_hops_to + avg_hops_ret)
        if (avg_hops_to is not None and avg_hops_ret is not None)
        else None
    )

    started_at = float(report["timing"]["started_at"])
    ended_at = float(report["timing"]["ended_at"])
    traffic_dur_s = float(report["timing"].get("traffic_duration_s", spec.duration)) or spec.duration
    scale_60 = 60.0 / traffic_dur_s
    atk_start = started_at + spec.attack_tpre
    atk_end = atk_start + spec.attack_tatk
    pre = [oid for oid, t0 in created.items() if t0 < atk_start]
    during = [oid for oid, t0 in created.items() if atk_start <= t0 < atk_end]
    post = [oid for oid, t0 in created.items() if t0 >= atk_end]

    def cohort_rate(subset: list[str]) -> float | None:
        if not subset:
            return None
        return sum(1 for oid in subset if confirmed.get(oid, math.inf) <= created[oid] + 120.0) / len(subset)

    nodes = [f"sta{i}" for i in range(1, spec.clients + 1)] + [f"auth{i}" for i in range(1, spec.authorities + 1)]
    capacity_drops_total = 0
    max_store_any = 0
    suppressed = 0
    delayed = 0
    dtn_exchanges_ok = 0
    dtn_exchanges_failed = 0
    dtn_bundle_ttl_or_dup_drops = 0
    transport_events: Counter[str] = Counter()
    transport_errors: Counter[str] = Counter()
    transport_phases: Counter[str] = Counter()
    exchange_deferred_reasons: Counter[str] = Counter()
    bundle_drop_reasons: Counter[str] = Counter()
    exchange_durations_ms: list[float] = []
    connect_durations_ms: list[float] = []
    for node in nodes:
        r_events = _read_router_events(run_dir, node)
        node_drops = 0
        for re in r_events:
            ev_name = re.get("event")
            if ev_name in {"exchange", "exchange_failed", "contact_missed",
                           "incoming_contact_missed", "exchange_deferred",
                           "incoming_exchange_deferred", "peer_session_closed",
                           "adhoc_peer_expired"}:
                transport_events[ev_name] += 1
            if ev_name in {"exchange_failed", "contact_missed", "incoming_contact_missed"}:
                error = str(re.get("error", "unknown"))
                if "invalid exchange acknowledgement: {}" in error:
                    kind = "closed_before_ack"
                elif error.startswith("OSError(113"):
                    kind = "no_route"
                else:
                    kind = error.split("(", 1)[0] or "unknown"
                transport_errors[f"{ev_name}:{kind}"] += 1
                transport_phases[f"{ev_name}:{re.get('phase', 'unknown')}"] += 1
            if ev_name in {"exchange_deferred", "incoming_exchange_deferred"}:
                exchange_deferred_reasons[str(re.get("reason", "unknown"))] += 1
            if ev_name == "buffer_sample":
                max_store_any = max(max_store_any, int(re.get("stored_bundles", 0)))
                node_drops = max(node_drops, int(re.get("capacity_drops", 0)))
            elif ev_name == "buffer_capacity_drop":
                node_drops += 1
            elif ev_name == "relay_bundle_suppressed":
                suppressed += 1
            elif ev_name == "relay_bundle_delayed":
                delayed += 1
            elif ev_name == "exchange":
                dtn_exchanges_ok += 1
                exchange_durations_ms.append(float(re.get("exchange_duration_ms", 0.0)))
                connect_durations_ms.append(float(re.get("phase_timings_ms", {}).get("connect_ms", 0.0)))
            elif ev_name == "exchange_failed":
                dtn_exchanges_failed += 1
            elif ev_name == "bundle_dropped":
                dtn_bundle_ttl_or_dup_drops += 1
                bundle_drop_reasons[str(re.get("reason", "unknown"))] += 1
        capacity_drops_total += node_drops

    wmd_stats: dict[str, Any] = {}
    wmd_stats_path = run_dir / "wmediumd_stats.json"
    wmd_stats_gz = run_dir / "wmediumd_stats.json.gz"
    if wmd_stats_path.is_file():
        try:
            wmd_stats = json.loads(wmd_stats_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            wmd_stats = {}
    elif wmd_stats_gz.is_file():
        try:
            with gzip.open(wmd_stats_gz, "rt", encoding="utf-8") as gz_f:
                wmd_stats = json.loads(gz_f.read())
        except (OSError, ValueError):
            wmd_stats = {}

    mac_unicast_tx_frames = int(wmd_stats.get("unicast_data_queued", 0))
    mac_unicast_tx_retries = int(wmd_stats.get("unicast_tx_retries_extra", 0))
    mac_unicast_tx_failed = int(wmd_stats.get("unicast_data_dropped_noack", 0))
    mac_rx_interference_drops = int(wmd_stats.get("rx_dropped_interference", 0))
    mac_rx_per_drops = int(wmd_stats.get("rx_dropped_per", 0))
    mac_out_of_range_cca = int(wmd_stats.get("rx_dropped_cca", 0))
    mac_hidden_terminal_overlaps = int(wmd_stats.get("hidden_terminal_overlaps", 0))
    mac_spatial_reuse_skips = int(wmd_stats.get("spatial_reuse_deferred_skip", 0))
    mac_retry_ratio = round(mac_unicast_tx_retries / mac_unicast_tx_frames, 3) if mac_unicast_tx_frames > 0 else 0.0
    mac_total_drops = mac_unicast_tx_failed + mac_rx_interference_drops + mac_rx_per_drops

    net_summary = report.get("network_metrics", {}).get("summary", {})
    net_packets_total = int(net_summary.get("network_rx_plus_tx_packets_total", 0))
    net_bytes_total = int(net_summary.get("network_rx_plus_tx_bytes_total", 0))
    net_rx_dropped = int(net_summary.get("network_rx_dropped_total", 0))
    net_tx_dropped = int(net_summary.get("network_tx_dropped_total", 0))
    net_rx_errors = int(net_summary.get("network_rx_errors_total", 0))
    net_tx_errors = int(net_summary.get("network_tx_errors_total", 0))
    net_total_drops = net_rx_dropped + net_tx_dropped + net_rx_errors + net_tx_errors

    byz = config.get("byzantine", {})
    return {
        "case_id": spec.case_id,
        "campaign": spec.campaign,
        "seed": seed,
        "router_code_sha256": hashlib.sha256((ROOT / "dtn/router.py").read_bytes()).hexdigest(),
        "clients": spec.clients,
        "authorities": spec.authorities,
        "network_nodes": spec.clients + spec.authorities,
        "area_m": [spec.area_width, spec.area_height],
        "mobility_profile": spec.mobility_profile,
        "velocity_range": [spec.min_velocity, spec.max_velocity],
        "no_mobility": spec.no_mobility,
        "payment_rate": spec.payment_rate,
        "traffic_duration_s": traffic_dur_s,
        "max_store_bundles": spec.max_store_bundles,
        "max_bundles_per_exchange": spec.max_bundles_per_exchange,
        "attack": spec.attack,
        "relay_policy": spec.relay_policy,
        "relay_count": spec.relay_count,
        "relay_selection": spec.relay_selection,
        "byzantine_authorities": spec.byzantine_authorities,
        "authority_behavior": spec.authority_behavior,
        "byzantine_authority_weight_fraction": byz.get("authorities", {}).get("byzantine_weight_fraction", 0.0),
        "byzantine_users": spec.byzantine_users,
        "user_behavior": spec.user_behavior,
        "n_created": n_total,
        "n_confirmed": len(confirmed),
        "n_certified_60s": n_cert_60,
        "n_certified_120s": n_cert_120,
        "n_accepted": len(accepted),
        "offered_per_60s": n_total * scale_60,
        "certified_per_60s": len(confirmed) * scale_60,
        "certified_within_60s_per_60s": n_cert_60 * scale_60,
        "avg_hops_to_auth": avg_hops_to,
        "avg_hops_back": avg_hops_ret,
        "avg_roundtrip_hops": avg_roundtrip_hops,
        "n_to_deliveries": len(hops_to_auth),
        "n_sto_deliveries": len(hops_back),
        "p_q_60s": p60,
        "p_q_120s": p120,
        "p_q_run_end": p_end,
        "p_q_before_120s": cohort_rate(pre),
        "p_q_during_120s": cohort_rate(during),
        "p_q_after_120s": cohort_rate(post),
        "ttq_median_s": statistics.median(ttqs) if ttqs else None,
        "ttq_p95_s": ttqs[min(len(ttqs) - 1, int(0.95 * (len(ttqs) - 1)))] if ttqs else None,
        "ttq_samples_s": ttqs,
        "duration_deltas": [(min(confirmed.get(oid, ended_at) - t0, 120.0), confirmed.get(oid, math.inf) <= t0 + 120.0)
                            for oid, t0 in created.items()],
        "mean_returned_weight_fraction_120s": mean_ret_w,
        "quorum_threshold_units": thresh_w,
        "total_weight_units": total_w,
        "capacity_drops_total": capacity_drops_total,
        "max_stored_bundles_any_node": max_store_any,
        "suppressed_bundles": suppressed,
        "delayed_bundles": delayed,
        "dtn_exchanges_ok": dtn_exchanges_ok,
        "dtn_exchanges_failed": dtn_exchanges_failed,
        "transport_events": dict(transport_events),
        "transport_errors": dict(transport_errors),
        "transport_failure_phases": dict(transport_phases),
        "exchange_deferred_reasons": dict(exchange_deferred_reasons),
        "bundle_drop_reasons": dict(bundle_drop_reasons),
        "exchange_duration_ms_median": statistics.median(exchange_durations_ms) if exchange_durations_ms else None,
        "exchange_duration_ms_p95": sorted(exchange_durations_ms)[int(0.95 * (len(exchange_durations_ms) - 1))] if exchange_durations_ms else None,
        "connect_duration_ms_p95": sorted(connect_durations_ms)[int(0.95 * (len(connect_durations_ms) - 1))] if connect_durations_ms else None,
        "host_cpu_utilization_mean_pct": statistics.mean(host_cpu_samples) if host_cpu_samples else None,
        "host_cpu_utilization_p95_pct": sorted(host_cpu_samples)[int(0.95 * (len(host_cpu_samples) - 1))] if host_cpu_samples else None,
        "host_load1_mean": statistics.mean(host_load1_samples) if host_load1_samples else None,
        "dtn_bundle_ttl_or_dup_drops": dtn_bundle_ttl_or_dup_drops,
        "mac_stats_available": bool(wmd_stats),
        "mac_unicast_tx_frames": mac_unicast_tx_frames,
        "mac_unicast_tx_retries": mac_unicast_tx_retries,
        "mac_unicast_tx_failed": mac_unicast_tx_failed,
        "mac_rx_interference_drops": mac_rx_interference_drops,
        "mac_rx_per_drops": mac_rx_per_drops,
        "mac_out_of_range_cca": mac_out_of_range_cca,
        "mac_hidden_terminal_overlaps": mac_hidden_terminal_overlaps,
        "mac_spatial_reuse_skips": mac_spatial_reuse_skips,
        "mac_retry_ratio": mac_retry_ratio,
        "mac_rx_per_cca_drops": mac_rx_per_drops,
        "mac_total_drops": mac_total_drops,
        "net_packets_total": net_packets_total,
        "net_bytes_total": net_bytes_total,
        "net_rx_dropped": net_rx_dropped,
        "net_tx_dropped": net_tx_dropped,
        "net_rx_errors": net_rx_errors,
        "net_tx_errors": net_tx_errors,
        "net_total_drops": net_total_drops,
        "conflicting_valid_certificates": len(safety.get("conflicting_valid_confirmations", [])),
    }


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


def _run_child(command: list[str], run_dir: Path, timeout_s: float, label: str = "") -> tuple[int | None, str | None]:
    console_path = run_dir / "console.log"
    resource_path = run_dir / "host_resources.jsonl"
    child_env = {**os.environ, "PYTHONPATH": str(ROOT)}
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
    cleanup_completed_run(
        run_dir,
        required=["manifest.json", "benchmark_config.json", "weighted_quorum_state.json",
                  "traces/payments.jsonl", "btvn_metrics.json", "btvn_run_status.json"],
        diagnostics=["console.log", "wmediumd_stats.json", "network_raw.jsonl"] + (router_traces if retain_router_traces else []),
        disposable=([f"{n}-spray-and-wait.log" for n in nodes]
                    + ([] if retain_router_traces else router_traces)
                    + ["traces/node_state.jsonl", "traces/kernel_radio.jsonl",
                       "benchmark.csv", "benchmark.json", "payment.log"]),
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
        "status": "PASS",
        "error": None,
    }
    status_file.write_text(json.dumps(status, indent=2, sort_keys=True) + "\n", encoding="utf-8")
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
        exit_code, error = _run_child(command, run_dir, timeout_s, label=label)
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
