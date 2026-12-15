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


