#!/usr/bin/env python3
"""Generate publication-ready figures and companion tables for targeted load attack benchmarks.

This script parses payment.log, network_raw.jsonl, and benchmark_config.json from targeted load
benchmark output directories and generates:
1. Normal workload confirmation throughput over time (confirmation_tps_timeline)
2. Total confirmation throughput over time (total_confirmation_tps_timeline)
3. Outstanding payment backlog growth and drain dynamics (outstanding_backlog_timeline)
4. Time to quorum latency timeline and phase distributions (latency_timeline, latency_distributions)
5. Payment pipeline survival funnel for attack-window cohorts (attack_window_funnel)
6. Network traffic overhead timeline (network_timeline)
7. Per-node traffic share highlighting targeted nodes (node_traffic_share)
8. Multi-panel summary dashboard for publication (targeted_load_summary_dashboard)
9. Summary validation markdown and CSV tables (attack_validation_table, phase_funnel_table)
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple, Set

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


# ---------------------------------------------------------------------------
# Style constants & Color system
# ---------------------------------------------------------------------------
COLORS = {
    "epidemic": "#0072B2",        # Blue
    "spray-and-wait": "#D55E00",   # Vermillion / Orange
    "prophet": "#009E73",         # Bluish Green
}

LABELS = {
    "epidemic": "Epidemic",
    "spray-and-wait": "Spray-and-Wait",
    "prophet": "PRoPHET",
}

MARKERS = {
    "epidemic": "o",
    "spray-and-wait": "^",
    "prophet": "s",
}

LINESTYLES = {
    "epidemic": "-",
    "spray-and-wait": "--",
    "prophet": "-.",
}

STAGES = [
    ("created", "Created"),
    ("payment_payload_delivered", "Delivered\nto authority"),
    ("authority_signed_transfer", "Authority\nsigned"),
    ("confirmation_created", "Confirmed"),
    ("payment_accepted", "Accepted"),
]


def load_json(path: Path, default=None):
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    records = []
    if not path.exists():
        return records
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def write_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    if not rows:
        return
    fields = sorted({key for row in rows for key in row})
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_markdown(path: Path, rows: List[Dict[str, Any]]) -> None:
    if not rows:
        return
    fields = sorted({key for row in rows for key in row})
    lines = ["| " + " | ".join(fields) + " |", "| " + " | ".join("---" for _ in fields) + " |"]
    lines.extend("| " + " | ".join(str(row.get(field, "")) for field in fields) + " |" for row in rows)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _save(fig: plt.Figure, output_dir: Path, name: str) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(output_dir / f"{name}.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def _style_ax(ax: plt.Axes) -> None:
    ax.grid(True, alpha=0.22, linestyle="--")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def routing_name(config: Dict[str, Any], run_dir: Path) -> str:
    val = str(config.get("routing", config.get("param.routing", ""))).lower()
    if val in LABELS:
        return val
    name = run_dir.name.lower()
    if "prophet" in name:
        return "prophet"
    if "snw" in name or "spray" in name:
        return "spray-and-wait"
    return "epidemic"


# ---------------------------------------------------------------------------
# Data Analysis Helper
# ---------------------------------------------------------------------------
def analyze_run(run_dir: Path, bin_seconds: int = 10) -> Dict[str, Any]:
    config = load_json(run_dir / "benchmark_config.json", {})
    events = load_jsonl(run_dir / "payment.log")
    route = routing_name(config, run_dir)
    
    started = next((e for e in events if e.get("event") == "attack_started"), None)
    if started:
        t0 = float(started["time"]) - float(started["tpre"])
        a0 = float(started["time"])
        a1 = a0 + float(started["tatk"])
        tpre = float(started["tpre"])
        tatk = float(started["tatk"])
        tpost = float(started["tpost"])
        targets = set(started.get("targets", []))
    else:
        # Fallback to config
        created_times = [float(e["time"]) for e in events if e.get("event") == "payment_created"]
        t0 = min(created_times) if created_times else 0.0
        tpre = float(config.get("attack_tpre", 240.0))
        tatk = float(config.get("attack_tatk", 120.0))
        tpost = float(config.get("attack_tpost", 240.0))
        a0 = t0 + tpre
        a1 = a0 + tatk
        targets = set(config.get("attack_targets", []))

    planned_traffic_end = t0 + tpre + tatk + tpost

    created = {}
    stage_ids = defaultdict(set)
    confirmed_at = {}
    attack_keys = []
    
    for e in events:
        kind = e.get("event")
        if kind == "attack_payment_created":
            attack_keys.append((e.get("sender"), e.get("recipient"), float(e["time"])))
        oid = e.get("order_id")
        if kind == "payment_created" and oid:
            created[oid] = e
        if kind in {st for st, _ in STAGES[1:]} and oid:
            stage_ids[kind].add(oid)
            if kind == "confirmation_created":
                confirmed_at[oid] = float(e["time"])

    last_creation = max((float(event["time"]) for event in created.values()), default=planned_traffic_end)
    traffic_end = min(planned_traffic_end, last_creation)
    total_observation_end = max((float(e["time"]) for e in events if "time" in e), default=traffic_end)

    # Match attack payments from injector logs
    by_pair = defaultdict(list)
    for oid, event in created.items():
        by_pair[(event.get("sender"), event.get("recipient"))].append((float(event["time"]), oid))
    
    attack_ids = set()
    for sender, recipient, when in attack_keys:
        choices = [(abs(tm - when), oid) for tm, oid in by_pair[(sender, recipient)] if oid not in attack_ids and abs(tm - when) <= 0.5]
        if choices:
            attack_ids.add(min(choices)[1])
            
    normal_ids = set(created) - attack_ids

    # Phase cohort breakdown (Before, During, After)
    phase_bounds = {"Before": (t0, a0), "During": (a0, a1), "After": (a1, traffic_end)}
    phase_stats = {}
    phase_latencies = {}
    for phase, (lo, hi) in phase_bounds.items():
        ids = {oid for oid in normal_ids if lo <= float(created[oid]["time"]) < hi}
        confirmed = ids & stage_ids["confirmation_created"]
        latencies = [(confirmed_at[oid] - float(created[oid]["time"])) for oid in confirmed if oid in confirmed_at]
        phase_stats[phase] = {
            "n": len(ids),
            "confirmed_n": len(confirmed),
            "confirmation_pct": 100.0 * len(confirmed) / len(ids) if ids else np.nan,
            "median_latency": float(np.median(latencies)) if latencies else np.nan,
            "p95_latency": float(np.percentile(latencies, 95)) if latencies else np.nan,
        }
        phase_latencies[phase] = latencies

    # Attack window payment funnel
    attack_normal = {oid for oid in normal_ids if a0 <= float(created[oid]["time"]) < a1}
    funnel = [100.0]
    funnel_counts = [len(attack_normal)]
    for stage, _ in STAGES[1:]:
        cnt = len(attack_normal & stage_ids[stage])
        funnel_counts.append(cnt)
        funnel.append(100.0 * cnt / len(attack_normal) if attack_normal else np.nan)

    # Time series binning
    max_sec = int(np.ceil(total_observation_end - t0))
    bins = np.arange(0, max_sec + bin_seconds, bin_seconds)
    bin_centers = (bins[:-1] + bins[1:]) / 2.0
    
    normal_created_counts = np.zeros(len(bins) - 1)
    attack_created_counts = np.zeros(len(bins) - 1)
    normal_confirmed_counts = np.zeros(len(bins) - 1)
    all_confirmed_counts = np.zeros(len(bins) - 1)

    for oid, e in created.items():
        sec = float(e["time"]) - t0
        idx = np.searchsorted(bins, sec, side="right") - 1
        if 0 <= idx < len(normal_created_counts):
            if oid in attack_ids:
                attack_created_counts[idx] += 1
            else:
                normal_created_counts[idx] += 1

    for oid, when in confirmed_at.items():
        sec = when - t0
        idx = np.searchsorted(bins, sec, side="right") - 1
        if 0 <= idx < len(all_confirmed_counts):
            all_confirmed_counts[idx] += 1
            if oid in normal_ids:
                normal_confirmed_counts[idx] += 1

    normal_created_tps = normal_created_counts / bin_seconds
    attack_created_tps = attack_created_counts / bin_seconds
    normal_confirmed_tps = normal_confirmed_counts / bin_seconds
    all_confirmed_tps = all_confirmed_counts / bin_seconds

    # Outstanding Backlog Timeline
    # Cumulative Created minus Cumulative Confirmed
    created_events_sorted = sorted(((float(e["time"]) - t0, 1) for e in created.values()), key=lambda x: x[0])
    confirmed_events_sorted = sorted(((when - t0, 1) for when in confirmed_at.values()), key=lambda x: x[0])
    
    backlog_tps = np.zeros(len(bin_centers))
    for i, c_time in enumerate(bin_centers):
        tot_created = sum(1 for t, _ in created_events_sorted if t <= c_time)
        tot_confirmed = sum(1 for t, _ in confirmed_events_sorted if t <= c_time)
        backlog_tps[i] = tot_created - tot_confirmed

    # Per-node traffic byte share during attack
    network_rows = load_jsonl(run_dir / "network_raw.jsonl")
    node_samples = defaultdict(list)
    for row in network_rows:
        when = float(row.get("time", 0.0))
        if a0 <= when <= a1:
            node_samples[row.get("node", "unknown")].append(row)
            
    node_bytes = {}
    for node, r_rows in node_samples.items():
        r_rows.sort(key=lambda item: float(item["time"]))
        if len(r_rows) > 1:
            first, last = r_rows[0], r_rows[-1]
            tot = (float(last["tx_bytes"]) + float(last["rx_bytes"])) - (float(first["tx_bytes"]) + float(first["rx_bytes"]))
            node_bytes[node] = max(0.0, tot)
            
    total_bytes = sum(node_bytes.values())
    node_share = {node: 100.0 * val / total_bytes for node, val in node_bytes.items()} if total_bytes else {}

    # Aggregate network KB/s over time
    net_bins = np.arange(0, max_sec + bin_seconds, bin_seconds)
    net_tx_kbps = np.zeros(len(net_bins) - 1)
    net_rx_kbps = np.zeros(len(net_bins) - 1)
    
    node_ts = defaultdict(list)
    for row in network_rows:
        node_ts[row.get("node")].append(row)
        
    for n, r_rows in node_ts.items():
        r_rows.sort(key=lambda item: float(item["time"]))
        for r1, r2 in zip(r_rows, r_rows[1:]):
            dt = float(r2["time"]) - float(r1["time"])
            if dt > 0:
                sec = float(r2["time"]) - t0
                idx = np.searchsorted(net_bins, sec, side="right") - 1
                if 0 <= idx < len(net_tx_kbps):
                    net_tx_kbps[idx] += max(0.0, float(r2["tx_bytes"]) - float(r1["tx_bytes"])) / dt / 1024.0
                    net_rx_kbps[idx] += max(0.0, float(r2["rx_bytes"]) - float(r1["rx_bytes"])) / dt / 1024.0

    return {
        "run_dir": run_dir,
        "route": route,
        "tpre": tpre,
        "tatk": tatk,
        "tpost": tpost,
        "traffic_end": traffic_end - t0,
        "total_observation_end": total_observation_end - t0,
        "targets": targets,
        "phase": phase_stats,
        "phase_latencies": phase_latencies,
        "funnel": funnel,
        "funnel_counts": funnel_counts,
        "bins": bins,
        "bin_centers": bin_centers,
        "normal_created_tps": normal_created_tps,
        "attack_created_tps": attack_created_tps,
        "normal_confirmed_tps": normal_confirmed_tps,
        "all_confirmed_tps": all_confirmed_tps,
        "backlog_tps": backlog_tps,
        "net_tx_kbps": net_tx_kbps,
        "net_rx_kbps": net_rx_kbps,
        "node_share": node_share,
        "attack_matches": len(attack_ids),
        "attack_events": len(attack_keys),
        "total_normal_created": len(normal_ids),
        "total_attack_created": len(attack_ids),
        "total_normal_confirmed": len(normal_ids & set(confirmed_at)),
        "total_attack_confirmed": len(attack_ids & set(confirmed_at)),
    }


def draw_attack_span(ax: plt.Axes, tpre: float, tatk: float, label: str = "Targeted load attack\n(50 TPS flood)") -> None:
    ax.axvspan(tpre, tpre + tatk, color="#e15759", alpha=0.12, zorder=0)
    ax.axvline(tpre, color="#c52f2f", linestyle="--", linewidth=1.2, alpha=0.85)
    ax.axvline(tpre + tatk, color="#c52f2f", linestyle="--", linewidth=1.2, alpha=0.85)
    
    mid = tpre + tatk / 2.0
    ylim = ax.get_ylim()
    ax.annotate(
        label,
        xy=(mid, ylim[1]),
        xytext=(0, -6),
        textcoords="offset points",
        ha="center",
        va="top",
        fontsize=9.5,
        fontweight="bold",
        color="#b02222",
        bbox=dict(boxstyle="round,pad=0.3", facecolor="white", edgecolor="#f3a0a0", alpha=0.9),
    )


# ---------------------------------------------------------------------------
# Individual Plotting Functions
# ---------------------------------------------------------------------------
def plot_confirmation_tps_timeline(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot background workload confirmation TPS over time."""
    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    tpre = results[0]["tpre"]
    tatk = results[0]["tatk"]
    tmax = results[0]["traffic_end"]
    
    rows_csv = []
    for res in results:
        route = res["route"]
        centers = res["bin_centers"]
        values = res["normal_confirmed_tps"]
        
        ax.plot(
            centers,
            values,
            color=COLORS[route],
            marker=MARKERS[route],
            linestyle=LINESTYLES[route],
            linewidth=2.2,
            markersize=5.0,
            markevery=max(1, len(centers) // 25),
            label=LABELS[route],
        )
        
        for c, v in zip(centers, values):
            rows_csv.append({
                "routing": route,
                "time_s": c,
                "background_confirmed_tps": v,
            })

    draw_attack_span(ax, tpre, tatk, "Targeted load phase\n(50 TPS attack flood)")
    ax.set_xlim(0, tmax)
    ax.set_ylim(bottom=0.0)
    ax.set_xlabel("Time since traffic start (s)", fontsize=11, fontweight="bold")
    ax.set_ylabel("Throughput", fontsize=11, fontweight="bold")
    _style_ax(ax)
    ax.legend(loc="upper right", fontsize=10, framealpha=0.95)
    
    write_csv(output_dir / "confirmation_tps_timeline.csv", rows_csv)
    _save(fig, output_dir, "confirmation_tps_timeline")
    _save(fig, output_dir, "targeted_load_confirmed_tps_comparison")


def plot_total_confirmation_tps_timeline(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot total confirmed TPS (normal + attack payments) over time."""
    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    tpre = results[0]["tpre"]
    tatk = results[0]["tatk"]
    tmax = results[0]["traffic_end"]
    
    rows_csv = []
    for res in results:
        route = res["route"]
        centers = res["bin_centers"]
        values = res["all_confirmed_tps"]
        
        ax.plot(
            centers,
            values,
            color=COLORS[route],
            marker=MARKERS[route],
            linestyle=LINESTYLES[route],
            linewidth=2.2,
            markersize=5.0,
            markevery=max(1, len(centers) // 25),
            label=LABELS[route],
        )
        for c, v in zip(centers, values):
            rows_csv.append({
                "routing": route,
                "time_s": c,
                "total_confirmed_tps": v,
            })

    draw_attack_span(ax, tpre, tatk, "Targeted load phase\n(50 TPS attack flood)")
    ax.set_xlim(0, tmax)
    ax.set_ylim(bottom=0.0)
    ax.set_xlabel("Time since traffic start (s)", fontsize=11, fontweight="bold")
    ax.set_ylabel("Throughput", fontsize=11, fontweight="bold")
    _style_ax(ax)
    ax.legend(loc="upper right", fontsize=10, framealpha=0.95)
    
    write_csv(output_dir / "total_confirmation_tps_timeline.csv", rows_csv)
    _save(fig, output_dir, "total_confirmation_tps_timeline")
    _save(fig, output_dir, "targeted_load_total_confirmed_tps")


def plot_outstanding_backlog_timeline(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot outstanding unconfirmed payment backlog growth and recovery over time."""
    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    tpre = results[0]["tpre"]
    tatk = results[0]["tatk"]
    tot_obs = max(res["total_observation_end"] for res in results)
    
    rows_csv = []
    for res in results:
        route = res["route"]
        centers = res["bin_centers"]
        backlog = res["backlog_tps"]
        
        ax.plot(
            centers,
            backlog,
            color=COLORS[route],
            linewidth=2.4,
            linestyle=LINESTYLES[route],
            label=LABELS[route],
        )
        for c, b in zip(centers, backlog):
            rows_csv.append({
                "routing": route,
                "time_s": c,
                "outstanding_backlog_payments": b,
            })

    draw_attack_span(ax, tpre, tatk, "Targeted load phase\n(50 TPS attack flood)")
    ax.set_xlim(0, tot_obs)
    ax.set_ylim(bottom=0.0)
    ax.set_xlabel("Time since traffic start (s)", fontsize=11, fontweight="bold")
    ax.set_ylabel("Outstanding backlog (created - confirmed)", fontsize=11, fontweight="bold")
    _style_ax(ax)
    ax.legend(loc="upper left", fontsize=10, framealpha=0.95)
    
    write_csv(output_dir / "outstanding_backlog_timeline.csv", rows_csv)
    _save(fig, output_dir, "outstanding_backlog_timeline")


def plot_latency_timeline_and_distributions(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot latency distribution violin plot across Before, During, and After attack phases."""
    phases = ["Before", "During", "After"]
    fig, axes = plt.subplots(1, 3, figsize=(11.0, 4.0), sharey=True)
    
    rows_csv = []
    for ax, res in zip(axes, results):
        route = res["route"]
        vals = [res["phase_latencies"][p] for p in phases]
        
        violin = ax.violinplot(vals, positions=np.arange(3), showmedians=True, showextrema=False, widths=0.75)
        for body in violin["bodies"]:
            body.set_facecolor(COLORS[route])
            body.set_edgecolor("none")
            body.set_alpha(0.42)
        violin["cmedians"].set_color(COLORS[route])
        violin["cmedians"].set_linewidth(2.6)
        
        for i, (p, series) in enumerate(zip(phases, vals)):
            if series:
                p10, p90 = np.percentile(series, [10, 90])
                med = float(np.median(series))
                ax.vlines(i, p10, p90, color=COLORS[route], linewidth=1.5)
                ax.hlines([p10, p90], i - 0.10, i + 0.10, color=COLORS[route], linewidth=1.5)
                rows_csv.append({
                    "routing": route,
                    "phase": p,
                    "count": len(series),
                    "median_latency_s": med,
                    "p10_latency_s": p10,
                    "p90_latency_s": p90,
                })

        ax.set_xticks(np.arange(3))
        ax.set_xticklabels(phases, fontsize=10, fontweight="bold")
        ax.set_title(LABELS[route], fontsize=11, fontweight="bold")
        _style_ax(ax)
        
    axes[0].set_ylabel("Time to quorum for confirmed payments (s)", fontsize=11, fontweight="bold")
    
    write_csv(output_dir / "latency_distributions.csv", rows_csv)
    _save(fig, output_dir, "latency_distributions")
    _save(fig, output_dir, "targeted_load_latency_distributions")


def plot_attack_window_funnel(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot payment pipeline survival funnel for normal payments created during the attack window."""
    x = np.arange(len(STAGES))
    fig, ax = plt.subplots(figsize=(8.0, 4.4))
    
    rows_csv = []
    for res in results:
        route = res["route"]
        funnel = res["funnel"]
        counts = res["funnel_counts"]
        
        ax.plot(
            x,
            funnel,
            marker=MARKERS[route],
            color=COLORS[route],
            linewidth=2.4,
            markersize=7.0,
            label=LABELS[route],
        )
        
        for (st_key, st_name), pct, cnt in zip(STAGES, funnel, counts):
            rows_csv.append({
                "routing": route,
                "stage": st_key,
                "stage_label": st_name.replace("\n", " "),
                "survival_pct": pct,
                "payment_count": cnt,
            })

    ax.set_xticks(x)
    ax.set_xticklabels([label for _, label in STAGES], fontsize=9.5)
    ax.set_ylim(0, 105)
    ax.set_ylabel("Attack-window payments surviving (%)", fontsize=11, fontweight="bold")
    _style_ax(ax)
    ax.legend(loc="upper right", fontsize=10, framealpha=0.95)
    
    write_csv(output_dir / "phase_funnel_table.csv", rows_csv)
    write_markdown(output_dir / "phase_funnel_table.md", rows_csv)
    _save(fig, output_dir, "attack_window_funnel")
    _save(fig, output_dir, "targeted_load_attack_window_funnel")


def plot_network_timeline(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot total network aggregate KB/s (TX + RX) over time."""
    fig, ax = plt.subplots(figsize=(9.5, 4.5))
    tpre = results[0]["tpre"]
    tatk = results[0]["tatk"]
    tmax = results[0]["traffic_end"]
    
    rows_csv = []
    for res in results:
        route = res["route"]
        centers = res["bin_centers"]
        tx = res["net_tx_kbps"]
        rx = res["net_rx_kbps"]
        tot = tx + rx
        
        ax.plot(
            centers,
            tot,
            color=COLORS[route],
            linewidth=2.2,
            linestyle=LINESTYLES[route],
            label=LABELS[route],
        )
        for c, tx_v, rx_v, tot_v in zip(centers, tx, rx, tot):
            rows_csv.append({
                "routing": route,
                "time_s": c,
                "tx_kbps": tx_v,
                "rx_kbps": rx_v,
                "total_network_kbps": tot_v,
            })

    draw_attack_span(ax, tpre, tatk, "Targeted load phase\n(50 TPS flood)")
    ax.set_xlim(0, tmax)
    ax.set_ylim(bottom=0.0)
    ax.set_xlabel("Time since traffic start (s)", fontsize=11, fontweight="bold")
    ax.set_ylabel("Network throughput (TX + RX KB/s)", fontsize=11, fontweight="bold")
    _style_ax(ax)
    ax.legend(loc="upper right", fontsize=10, framealpha=0.95)
    
    write_csv(output_dir / "network_timeline.csv", rows_csv)
    _save(fig, output_dir, "network_timeline")


def plot_node_traffic_share(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot horizontal bar chart of per-node traffic share during the attack window."""
    nodes = sorted(set().union(*(set(res["node_share"]) for res in results)))
    if not nodes:
        return
        
    fig, ax = plt.subplots(figsize=(8.5, 4.2))
    left = np.zeros(len(results))
    cmap = plt.get_cmap("tab20")
    
    rows_csv = []
    for i, node in enumerate(nodes):
        values = np.array([res["node_share"].get(node, 0.0) for res in results])
        targets = [node in res["targets"] for res in results]
        
        bars = ax.barh(
            np.arange(len(results)),
            values,
            left=left,
            color=cmap(i % 20),
            edgecolor="white",
            linewidth=0.5,
            label=node,
        )
        
        for bar, targeted in zip(bars, targets):
            if targeted:
                bar.set_hatch("///")
                bar.set_edgecolor("black")
                bar.set_linewidth(0.8)
                
        left += values
        
        for res, val in zip(results, values):
            rows_csv.append({
                "routing": res["route"],
                "node": node,
                "is_targeted": node in res["targets"],
                "traffic_share_pct": val,
            })

    ax.set_yticks(np.arange(len(results)))
    ax.set_yticklabels([LABELS[res["route"]] for res in results], fontsize=10, fontweight="bold")
    ax.invert_yaxis()
    ax.set_xlim(0, 100)
    ax.set_xlabel("Share of attack-window aggregate TX + RX bytes (%)", fontsize=11, fontweight="bold")
    _style_ax(ax)
    ax.legend(
        title="Node (hatched /// = targeted)",
        ncol=min(6, len(nodes)),
        loc="upper center",
        bbox_to_anchor=(0.5, -0.22),
        fontsize=8.5,
        title_fontsize=9,
    )
    
    write_csv(output_dir / "node_traffic_share.csv", rows_csv)
    _save(fig, output_dir, "node_traffic_share")
    _save(fig, output_dir, "targeted_load_node_traffic_share")


def plot_targeted_load_summary_dashboard(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Generate a 4-panel publication-quality summary dashboard."""
    fig, axes = plt.subplots(2, 2, figsize=(12.0, 9.0))
    tpre = results[0]["tpre"]
    tatk = results[0]["tatk"]
    tmax = results[0]["traffic_end"]
    
    # Panel A: Background Confirmed Throughput
    ax_a = axes[0, 0]
    for res in results:
        route = res["route"]
        ax_a.plot(
            res["bin_centers"],
            res["normal_confirmed_tps"],
            color=COLORS[route],
            marker=MARKERS[route],
            linewidth=2.0,
            markersize=4.5,
            markevery=max(1, len(res["bin_centers"]) // 20),
            label=LABELS[route],
        )
    draw_attack_span(ax_a, tpre, tatk, "Targeted load (50 TPS)")
    ax_a.set_xlim(0, tmax)
    ax_a.set_ylim(bottom=0.0)
    ax_a.set_xlabel("Time since traffic start (s)", fontsize=10, fontweight="bold")
    ax_a.set_ylabel("Background confirmed TPS", fontsize=10, fontweight="bold")
    ax_a.set_title("(A) Background Confirmation Throughput", loc="left", fontsize=11, fontweight="bold")
    _style_ax(ax_a)
    ax_a.legend(loc="upper right", fontsize=8.5)

    # Panel B: Outstanding Backlog
    ax_b = axes[0, 1]
    tot_obs = max(res["total_observation_end"] for res in results)
    for res in results:
        route = res["route"]
        ax_b.plot(
            res["bin_centers"],
            res["backlog_tps"],
            color=COLORS[route],
            linewidth=2.2,
            linestyle=LINESTYLES[route],
            label=LABELS[route],
        )
    draw_attack_span(ax_b, tpre, tatk, "Targeted load (50 TPS)")
    ax_b.set_xlim(0, tot_obs)
    ax_b.set_ylim(bottom=0.0)
    ax_b.set_xlabel("Time since traffic start (s)", fontsize=10, fontweight="bold")
    ax_b.set_ylabel("Outstanding payments (created - confirmed)", fontsize=10, fontweight="bold")
    ax_b.set_title("(B) Outstanding Payment Backlog Dynamics", loc="left", fontsize=11, fontweight="bold")
    _style_ax(ax_b)
    ax_b.legend(loc="upper left", fontsize=8.5)

    # Panel C: Latency Distributions by Phase
    ax_c = axes[1, 0]
    phases = ["Before", "During", "After"]
    positions = np.arange(len(phases))
    width = 0.25
    for i, res in enumerate(results):
        route = res["route"]
        medians = [res["phase"][p]["median_latency"] for p in phases]
        pos = positions + (i - 1) * width
        ax_c.bar(pos, medians, width=width, color=COLORS[route], label=LABELS[route], alpha=0.85, edgecolor="black", linewidth=0.5)
    ax_c.set_xticks(positions)
    ax_c.set_xticklabels(phases, fontsize=10, fontweight="bold")
    ax_c.set_ylabel("Median time to quorum (s)", fontsize=10, fontweight="bold")
    ax_c.set_title("(C) Time to Quorum by Phase", loc="left", fontsize=11, fontweight="bold")
    _style_ax(ax_c)
    ax_c.legend(loc="upper left", fontsize=8.5)

    # Panel D: Attack-Window Payment Funnel
    ax_d = axes[1, 1]
    x_funnel = np.arange(len(STAGES))
    for res in results:
        route = res["route"]
        ax_d.plot(
            x_funnel,
            res["funnel"],
            marker=MARKERS[route],
            color=COLORS[route],
            linewidth=2.2,
            markersize=6.0,
            label=LABELS[route],
        )
    ax_d.set_xticks(x_funnel)
    ax_d.set_xticklabels([l for _, l in STAGES], fontsize=8.5)
    ax_d.set_ylim(0, 105)
    ax_d.set_ylabel("Attack-window payments surviving (%)", fontsize=10, fontweight="bold")
    ax_d.set_title("(D) Attack-Window Payment Pipeline Funnel", loc="left", fontsize=11, fontweight="bold")
    _style_ax(ax_d)
    ax_d.legend(loc="upper right", fontsize=8.5)

    _save(fig, output_dir, "targeted_load_summary_dashboard")


def generate_attack_validation_table(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Generate Markdown and CSV summary validation table."""
    val_rows = []
    for res in results:
        val_rows.append({
            "routing": res["route"],
            "target_nodes": ",".join(sorted(res["targets"])),
            "total_normal_created": res["total_normal_created"],
            "total_attack_created": res["total_attack_created"],
            "normal_confirmed_n": res["total_normal_confirmed"],
            "attack_confirmed_n": res["total_attack_confirmed"],
            "normal_confirmed_pct": round(100.0 * res["total_normal_confirmed"] / res["total_normal_created"], 2),
            "attack_confirmed_pct": round(100.0 * res["total_attack_confirmed"] / res["total_attack_created"], 2) if res["total_attack_created"] else 0.0,
            "before_attack_confirmed_pct": round(res["phase"]["Before"]["confirmation_pct"], 2),
            "during_attack_confirmed_pct": round(res["phase"]["During"]["confirmation_pct"], 2),
            "after_attack_confirmed_pct": round(res["phase"]["After"]["confirmation_pct"], 2),
            "before_median_latency_s": round(res["phase"]["Before"]["median_latency"], 2),
            "during_median_latency_s": round(res["phase"]["During"]["median_latency"], 2),
            "after_median_latency_s": round(res["phase"]["After"]["median_latency"], 2),
        })
    write_csv(output_dir / "attack_validation_table.csv", val_rows)
    write_markdown(output_dir / "attack_validation_table.md", val_rows)


# ---------------------------------------------------------------------------
# Main CLI Execution
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_root", type=Path, help="Input directory containing run subdirectories with payment.log")
    parser.add_argument("-o", "--output-dir", type=Path, required=True, help="Output directory for generated figures and tables")
    parser.add_argument("--bin-seconds", type=int, default=10, help="Time series binning window in seconds (default: 10)")
    args = parser.parse_args()

    runs = sorted(p.parent for p in args.input_root.rglob("payment.log"))
    if not runs:
        print(f"Error: No payment.log files found in {args.input_root}")
        return 1

    print(f"Processing {len(runs)} benchmark run(s) from {args.input_root}...")
    results = [analyze_run(run, args.bin_seconds) for run in runs]
    
    # Order by routing: Epidemic -> Spray-and-Wait -> PRoPHET
    order_keys = ["epidemic", "spray-and-wait", "prophet"]
    results.sort(key=lambda item: order_keys.index(item["route"]) if item["route"] in order_keys else 99)

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    print("Generating timeline & comparison figures...")
    plot_confirmation_tps_timeline(results, output_dir)
    plot_total_confirmation_tps_timeline(results, output_dir)
    plot_outstanding_backlog_timeline(results, output_dir)
    plot_latency_timeline_and_distributions(results, output_dir)
    plot_attack_window_funnel(results, output_dir)
    plot_network_timeline(results, output_dir)
    plot_node_traffic_share(results, output_dir)
    plot_targeted_load_summary_dashboard(results, output_dir)
    generate_attack_validation_table(results, output_dir)

    # Also sync into an 'insights' subfolder for backward compatibility
    insights_dir = output_dir / "insights"
    insights_dir.mkdir(parents=True, exist_ok=True)
    plot_confirmation_tps_timeline(results, insights_dir)
    plot_total_confirmation_tps_timeline(results, insights_dir)
    plot_outstanding_backlog_timeline(results, insights_dir)
    plot_latency_timeline_and_distributions(results, insights_dir)
    plot_attack_window_funnel(results, insights_dir)
    plot_network_timeline(results, insights_dir)
    plot_node_traffic_share(results, insights_dir)
    plot_targeted_load_summary_dashboard(results, insights_dir)
    generate_attack_validation_table(results, insights_dir)

    print(f"Successfully generated figure suite in {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
