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


def _read_router_events_status(run_dir: Path, node: str) -> tuple[list[dict], bool]:
    plain = run_dir / f"traces/router-{node}.jsonl"
    if plain.is_file():
        return read_traces([plain]), True
    gz = plain.with_suffix(plain.suffix + ".gz")
    if gz.is_file():
        events: list[dict] = []
        complete = True
        with gzip.open(gz, "rt", encoding="utf-8") as stream:
            try:
                for line in stream:
                    if not line.endswith("\n"):
                        complete = False
                        break
                    if line.strip():
                        events.append(json.loads(line))
            except EOFError:
                # SIGTERM can leave a gzip stream without its final marker.
                # Preserve complete JSON records, but flag derived counts as partial.
                complete = False
        return events, complete
    return [], False

def _read_router_events(run_dir: Path, node: str) -> list[dict]:
    return _read_router_events_status(run_dir, node)[0]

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
    incomplete_router_nodes: list[str] = []
    for node in nodes:
        r_events, router_complete = _read_router_events_status(run_dir, node)
        if not router_complete:
            incomplete_router_nodes.append(node)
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
    mac_unicast_frames_retried = (int(wmd_stats["unicast_frames_retried"])
                                  if "unicast_frames_retried" in wmd_stats else None)
    mac_hidden_collision_retries = (int(wmd_stats["hidden_collision_retry_attempts"])
                                    if "hidden_collision_retry_attempts" in wmd_stats else None)
    mac_hidden_collision_drops = (int(wmd_stats["hidden_collision_frame_drops"])
                                  if "hidden_collision_frame_drops" in wmd_stats else None)
    mac_same_range_slot_collision_model = wmd_stats.get("same_range_slot_collision_model")
    mac_unicast_tx_failed = int(wmd_stats.get("unicast_data_dropped_noack", 0))
    mac_rx_interference_drops = int(wmd_stats.get("rx_dropped_interference", 0))
    mac_rx_per_drops = int(wmd_stats.get("rx_dropped_per", 0))
    mac_out_of_range_cca = int(wmd_stats.get("rx_dropped_cca", 0))
    mac_hidden_terminal_overlaps = int(wmd_stats.get("hidden_terminal_overlaps", 0))
    mac_spatial_reuse_skips = int(wmd_stats.get("spatial_reuse_deferred_skip", 0))
    mac_retry_ratio = round(mac_unicast_tx_retries / mac_unicast_tx_frames, 3) if mac_unicast_tx_frames > 0 else 0.0
    mac_retried_frame_fraction = (
        round(mac_unicast_frames_retried / mac_unicast_tx_frames, 4)
        if mac_unicast_frames_retried is not None and mac_unicast_tx_frames > 0 else None
    )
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
        "router_code_sha256": hashlib.sha256((ROOT / "meshpay/dtn/router.py").read_bytes()).hexdigest(),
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
        "router_traces_complete": not incomplete_router_nodes,
        "incomplete_router_nodes": incomplete_router_nodes,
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
        "mac_unicast_frames_retried": mac_unicast_frames_retried,
        "mac_hidden_collision_retries": mac_hidden_collision_retries,
        "mac_hidden_collision_drops": mac_hidden_collision_drops,
        "mac_same_range_slot_collision_model": mac_same_range_slot_collision_model,
        "mac_unicast_tx_failed": mac_unicast_tx_failed,
        "mac_rx_interference_drops": mac_rx_interference_drops,
        "mac_rx_per_drops": mac_rx_per_drops,
        "mac_out_of_range_cca": mac_out_of_range_cca,
        "mac_hidden_terminal_overlaps": mac_hidden_terminal_overlaps,
        "mac_spatial_reuse_skips": mac_spatial_reuse_skips,
        "mac_retry_ratio": mac_retry_ratio,
        "mac_extra_retries_per_queued_frame": (
            mac_unicast_tx_retries / mac_unicast_tx_frames if mac_unicast_tx_frames else 0.0
        ),
        "mac_retried_frame_fraction": mac_retried_frame_fraction,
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
