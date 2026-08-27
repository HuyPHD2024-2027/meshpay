#!/usr/bin/env python3
"""
plot_enhanced_targeted_load.py

Generates publication-quality, informative PNG visualizations and analytical tables
from MeshPay targeted load attack emulation benchmark logs.

Output Figures (PNG only):
  1. targeted_load_throughput_breakdown.png
  2. targeted_load_backlog_growth.png
  3. targeted_load_phase_comparison_metrics.png
  4. targeted_load_target_node_saturation.png
  5. targeted_load_latency_cdf_comparison.png
  6. targeted_load_publication_dashboard.png

Data Tables:
  - targeted_load_metrics_summary.csv
  - targeted_load_impact_analysis.md
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

import matplotlib.pyplot as plt
import numpy as np

# Set consistent matplotlib aesthetic style
plt.style.use("seaborn-v0_8-whitegrid" if "seaborn-v0_8-whitegrid" in plt.style.available else "default")
plt.rcParams.update({
    "font.sans-serif": ["DejaVu Sans", "Helvetica", "Arial"],
    "axes.edgecolor": "#cccccc",
    "axes.linewidth": 1.2,
    "grid.color": "#e0e0e0",
    "grid.linestyle": "--",
    "grid.alpha": 0.6,
    "figure.autolayout": False,
})

COLORS = {
    "epidemic": "#0072B2",        # Blue
    "spray-and-wait": "#D55E00",  # Orange
    "prophet": "#009E73",         # Green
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
    "spray-and-wait": "-",
    "prophet": "-",
}


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    records = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return records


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


def analyze_run(run_dir: Path, bin_seconds: int = 10) -> Dict[str, Any]:
    config = load_json(run_dir / "benchmark_config.json", {})
    events = load_jsonl(run_dir / "payment.log")
    net_events = load_jsonl(run_dir / "network_raw.jsonl")
    route = routing_name(config, run_dir)
    
    started = next((e for e in events if e.get("event") == "attack_started"), None)
    if started:
        t0 = float(started["time"]) - float(started["tpre"])
        a0 = float(started["time"])
        a1 = a0 + float(started["tatk"])
        tpre = float(started["tpre"])
        tatk = float(started["tatk"])
        tpost = float(started["tpost"])
        targets = list(started.get("targets", ["auth2", "sta1", "sta5"]))
    else:
        created_times = [float(e["time"]) for e in events if e.get("event") == "payment_created"]
        t0 = min(created_times) if created_times else 0.0
        tpre = float(config.get("attack_tpre", 240.0))
        tatk = float(config.get("attack_tatk", 120.0))
        tpost = float(config.get("attack_tpost", 240.0))
        a0 = t0 + tpre
        a1 = a0 + tatk
        targets = ["auth2", "sta1", "sta5"]

    planned_traffic_end = t0 + tpre + tatk + tpost

    created = {}
    confirmed_at = {}
    attack_keys = []
    
    for e in events:
        kind = e.get("event")
        if kind == "attack_payment_created":
            attack_keys.append((e.get("sender"), e.get("recipient"), float(e["time"])))
        oid = e.get("order_id")
        if kind == "payment_created" and oid:
            created[oid] = e
        if kind == "confirmation_created" and oid:
            confirmed_at[oid] = float(e["time"])

    # Match attack payments
    by_pair = defaultdict(list)
    for oid, event in created.items():
        by_pair[(event.get("sender"), event.get("recipient"))].append((float(event["time"]), oid))
    
    attack_ids = set()
    for sender, recipient, when in attack_keys:
        choices = [(abs(tm - when), oid) for tm, oid in by_pair[(sender, recipient)] if oid not in attack_ids and abs(tm - when) <= 0.5]
        if choices:
            attack_ids.add(min(choices)[1])
            
    normal_ids = set(created) - attack_ids

    # Phase Metrics Calculation
    phase_bounds = {"Pre": (t0, a0), "During": (a0, a1), "Post": (a1, planned_traffic_end)}
    phase_stats = {}
    phase_latencies = {}
    
    for phase, (lo, hi) in phase_bounds.items():
        bg_in_phase = {oid for oid in normal_ids if lo <= float(created[oid]["time"]) < hi}
        bg_conf_in_phase = {oid for oid in bg_in_phase if oid in confirmed_at}
        
        atk_in_phase = {oid for oid in attack_ids if lo <= float(created[oid]["time"]) < hi}
        atk_conf_in_phase = {oid for oid in atk_in_phase if oid in confirmed_at}
        
        bg_latencies = [confirmed_at[oid] - float(created[oid]["time"]) for oid in bg_conf_in_phase]
        
        phase_stats[phase] = {
            "bg_created": len(bg_in_phase),
            "bg_confirmed": len(bg_conf_in_phase),
            "bg_conf_rate": 100.0 * len(bg_conf_in_phase) / len(bg_in_phase) if bg_in_phase else 0.0,
            "atk_created": len(atk_in_phase),
            "atk_confirmed": len(atk_conf_in_phase),
            "atk_conf_rate": 100.0 * len(atk_conf_in_phase) / len(atk_in_phase) if atk_in_phase else 0.0,
            "median_lat": float(np.median(bg_latencies)) if bg_latencies else 0.0,
            "p95_lat": float(np.percentile(bg_latencies, 95)) if bg_latencies else 0.0,
            "mean_lat": float(np.mean(bg_latencies)) if bg_latencies else 0.0,
        }
        phase_latencies[phase] = bg_latencies

    # Time Series Binning
    max_sec = int(tpre + tatk + tpost)
    bins = np.arange(0, max_sec + bin_seconds, bin_seconds)
    bin_centers = (bins[:-1] + bins[1:]) / 2.0
    
    bg_created_tps = np.zeros(len(bins) - 1)
    atk_created_tps = np.zeros(len(bins) - 1)
    bg_confirmed_tps = np.zeros(len(bins) - 1)
    all_confirmed_tps = np.zeros(len(bins) - 1)

    for oid, e in created.items():
        sec = float(e["time"]) - t0
        idx = np.searchsorted(bins, sec, side="right") - 1
        if 0 <= idx < len(bg_created_tps):
            if oid in attack_ids:
                atk_created_tps[idx] += 1
            else:
                bg_created_tps[idx] += 1

    for oid, when in confirmed_at.items():
        sec = when - t0
        idx = np.searchsorted(bins, sec, side="right") - 1
        if 0 <= idx < len(all_confirmed_tps):
            all_confirmed_tps[idx] += 1
            if oid not in attack_ids:
                bg_confirmed_tps[idx] += 1

    bg_created_tps /= bin_seconds
    atk_created_tps /= bin_seconds
    bg_confirmed_tps /= bin_seconds
    all_confirmed_tps /= bin_seconds

    # Cumulative Backlog over time (1s resolution)
    timeline_sec = np.arange(0, max_sec + 1, 1)
    cum_created = np.zeros(len(timeline_sec))
    cum_confirmed = np.zeros(len(timeline_sec))
    
    for oid, e in created.items():
        sec = int(np.floor(float(e["time"]) - t0))
        if 0 <= sec < len(cum_created):
            cum_created[sec] += 1
    cum_created = np.cumsum(cum_created)
    
    for oid, when in confirmed_at.items():
        sec = int(np.floor(when - t0))
        if 0 <= sec < len(cum_confirmed):
            cum_confirmed[sec] += 1
    cum_confirmed = np.cumsum(cum_confirmed)
    
    backlog = cum_created - cum_confirmed

    # Network traffic breakdown (Target Nodes vs Non-Target Nodes)
    net_node_tx = defaultdict(lambda: np.zeros(len(bins) - 1))
    net_node_rx = defaultdict(lambda: np.zeros(len(bins) - 1))
    
    if net_events:
        for ne in net_events:
            node = ne.get("node")
            sec = float(ne.get("relative_time_s", 0.0))
            tx_b = float(ne.get("tx_bytes", 0))
            rx_b = float(ne.get("rx_bytes", 0))
            idx = np.searchsorted(bins, sec, side="right") - 1
            if 0 <= idx < len(bins) - 1:
                # Track max cumulative bytes in bin
                net_node_tx[node][idx] = max(net_node_tx[node][idx], tx_b)
                net_node_rx[node][idx] = max(net_node_rx[node][idx], rx_b)

    return {
        "route": route,
        "tpre": tpre,
        "tatk": tatk,
        "tpost": tpost,
        "targets": targets,
        "phase_stats": phase_stats,
        "phase_latencies": phase_latencies,
        "bin_centers": bin_centers,
        "bg_created_tps": bg_created_tps,
        "atk_created_tps": atk_created_tps,
        "bg_confirmed_tps": bg_confirmed_tps,
        "all_confirmed_tps": all_confirmed_tps,
        "timeline_sec": timeline_sec,
        "backlog": backlog,
        "net_node_tx": net_node_tx,
        "net_node_rx": net_node_rx,
        "total_normal_created": len(normal_ids),
        "total_normal_confirmed": len(normal_ids & set(confirmed_at)),
        "total_attack_created": len(attack_ids),
        "total_attack_confirmed": len(attack_ids & set(confirmed_at)),
    }


def draw_attack_span(ax: plt.Axes, tpre: float, tatk: float, label: str = "Targeted Load Attack (50 TPS)") -> None:
    a0 = tpre
    a1 = tpre + tatk
    ax.axvspan(a0, a1, color="#e15759", alpha=0.13, zorder=0)
    ax.axvline(a0, color="#c52f2f", linestyle="--", linewidth=1.5, zorder=2)
    ax.axvline(a1, color="#c52f2f", linestyle="--", linewidth=1.5, zorder=2)
    mid = a0 + tatk / 2.0
    ax.text(
        mid,
        ax.get_ylim()[1] * 0.92,
        label,
        ha="center",
        va="top",
        fontsize=10,
        fontweight="bold",
        color="#a61c1c",
        bbox=dict(boxstyle="round,pad=0.35", facecolor="#ffffff", edgecolor="#f3a0a0", alpha=0.92),
        zorder=5,
    )


def save_png(fig: plt.Figure, output_dir: Path, name: str) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_dir / f"{name}.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Individual Figure Plotting Functions
# ---------------------------------------------------------------------------

def plot_throughput_breakdown(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot 1: Injected TPS vs Background Confirmation Throughput over time."""
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 7), sharex=True, gridspec_kw={"height_ratios": [1, 1.2]})
    
    tpre = results[0]["tpre"]
    tatk = results[0]["tatk"]
    tmax = tpre + tatk + results[0]["tpost"]
    centers = results[0]["bin_centers"]
    
    # Subplot 1: Traffic Submission Rate (Normal 10 TPS vs Attack 50 TPS)
    bg_sub = results[0]["bg_created_tps"]
    atk_sub = results[0]["atk_created_tps"]
    ax1.plot(centers, bg_sub, color="#4e79a7", lw=2.2, label="Background Workload (10 TPS)")
    ax1.plot(centers, bg_sub + atk_sub, color="#e15759", lw=2.2, linestyle="--", label="Total Offered Load (60 TPS during attack)")
    draw_attack_span(ax1, tpre, tatk, "Targeted Load Phase\n(50 TPS attack flood)")
    ax1.set_ylabel("Offered Load (TPS)", fontsize=11, fontweight="bold")
    ax1.set_ylim(0, 75)
    ax1.legend(loc="upper right", fontsize=9.5, framealpha=0.9)
    ax1.set_title("Targeted Load Attack Impact on Payment System Throughput", fontsize=13, fontweight="bold", pad=12)

    # Subplot 2: Confirmed Background Throughput per Routing Protocol
    for res in results:
        route = res["route"]
        ax2.plot(
            centers,
            res["bg_confirmed_tps"],
            color=COLORS[route],
            linestyle=LINESTYLES[route],
            marker=MARKERS[route],
            lw=2.2,
            ms=5,
            markevery=max(1, len(centers) // 20),
            label=f"{LABELS[route]} Background Throughput",
        )
    draw_attack_span(ax2, tpre, tatk, "")
    ax2.set_xlim(0, 600)
    ax2.set_ylim(bottom=0.0)
    ax2.set_xlabel("Time since traffic start (seconds)", fontsize=11, fontweight="bold")
    ax2.set_ylabel("Throughput", fontsize=11, fontweight="bold")
    ax2.legend(loc="upper right", fontsize=9.5, framealpha=0.9)

    save_png(fig, output_dir, "targeted_load_throughput_breakdown")


def plot_load_impact_throughput_over_time(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot single-panel load impact throughput over time matching load_impact_throughput_over_time.png."""
    fig, ax = plt.subplots(figsize=(8.5, 4.2))
    tpre = results[0]["tpre"]
    tatk = results[0]["tatk"]
    centers = results[0]["bin_centers"]

    for res in results:
        route = res["route"]
        ax.plot(
            centers,
            res["bg_confirmed_tps"],
            color=COLORS[route],
            linestyle=LINESTYLES[route],
            marker=MARKERS[route],
            linewidth=2.2,
            markersize=5,
            markevery=max(1, len(centers) // 15),
            label=LABELS[route],
        )

    draw_attack_span(ax, tpre, tatk, f"Attack Active\n({tatk:.0f}s)")
    ax.set_xlim(0, 600)
    ax.set_ylim(bottom=0.0)
    ax.set_xlabel("Time (s)", fontsize=11, fontweight="bold")
    ax.set_ylabel("Throughput", fontsize=11, fontweight="bold")
    ax.set_title("MeshPay Transaction Confirmation Throughput Over Time", fontsize=12, fontweight="bold", pad=10)
    ax.legend(loc="upper right", fontsize=9.5, framealpha=0.95)

    save_png(fig, output_dir, "load_impact_throughput_over_time")


def plot_backlog_growth(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot 2: Outstanding Unconfirmed Payment Backlog Dynamics over time."""
    fig, ax = plt.subplots(figsize=(9.5, 5))
    tpre = results[0]["tpre"]
    tatk = results[0]["tatk"]
    tmax = tpre + tatk + results[0]["tpost"]

    for res in results:
        route = res["route"]
        sec = res["timeline_sec"]
        backlog = res["backlog"]
        ax.plot(
            sec,
            backlog,
            color=COLORS[route],
            linestyle=LINESTYLES[route],
            linewidth=2.5,
            label=LABELS[route],
        )

    draw_attack_span(ax, tpre, tatk, "Targeted Load Phase (50 TPS flood)")
    ax.set_xlim(0, tmax)
    ax.set_ylim(bottom=0.0)
    ax.set_xlabel("Time since traffic start (seconds)", fontsize=11, fontweight="bold")
    ax.set_ylabel("Unconfirmed Payment Backlog (Bundles)", fontsize=11, fontweight="bold")
    ax.set_title("DTN Buffer Exhaustion & Unconfirmed Backlog Inflation", fontsize=13, fontweight="bold", pad=12)
    ax.legend(loc="upper left", fontsize=10, framealpha=0.95)

    save_png(fig, output_dir, "targeted_load_backlog_growth")


def plot_phase_comparison_metrics(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot 3: Grouped Bar Chart of Background Confirmation Rate and Latency by Attack Phase."""
    phases = ["Pre", "During", "Post"]
    phase_labels = ["Pre-Attack\n(0-240s)", "During Attack\n(240-360s)", "Post-Attack\n(360-600s)"]
    n_phases = len(phases)
    n_routes = len(results)
    width = 0.24

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.8))

    x = np.arange(n_phases)

    # Left: Background Confirmation Rate (%)
    for i, res in enumerate(results):
        route = res["route"]
        vals = [res["phase_stats"][p]["bg_conf_rate"] for p in phases]
        pos = x + (i - (n_routes - 1) / 2) * width
        rects = ax1.bar(pos, vals, width, label=LABELS[route], color=COLORS[route], alpha=0.88, edgecolor="black", lw=0.8)
        for rect in rects:
            h = rect.get_height()
            ax1.annotate(f"{h:.1f}%", xy=(rect.get_x() + rect.get_width() / 2, h),
                         xytext=(0, 3), textcoords="offset points", ha="center", va="bottom", fontsize=8.5, fontweight="bold")

    ax1.set_xticks(x)
    ax1.set_xticklabels(phase_labels, fontsize=10, fontweight="bold")
    ax1.set_ylabel("Background Confirmation Rate (%)", fontsize=11, fontweight="bold")
    ax1.set_ylim(0, 115)
    ax1.set_title("(A) Background Confirmation Rate", fontsize=11.5, fontweight="bold")
    ax1.legend(loc="upper right", fontsize=9.5)

    # Right: Median & P95 Quorum Latency (s)
    for i, res in enumerate(results):
        route = res["route"]
        p50_vals = [res["phase_stats"][p]["median_lat"] for p in phases]
        p95_vals = [res["phase_stats"][p]["p95_lat"] for p in phases]
        pos = x + (i - (n_routes - 1) / 2) * width
        ax2.bar(pos, p50_vals, width, label=f"{LABELS[route]} (P50)", color=COLORS[route], alpha=0.9, edgecolor="black", lw=0.8)
        # Error bars for P95
        yerr = [p95 - p50 for p50, p95 in zip(p50_vals, p95_vals)]
        ax2.errorbar(pos, p50_vals, yerr=[[0]*len(yerr), yerr], fmt="none", ecolor="black", elinewidth=1.4, capsize=3)

    ax2.set_xticks(x)
    ax2.set_xticklabels(phase_labels, fontsize=10, fontweight="bold")
    ax2.set_ylabel("Quorum Confirmation Latency (s)", fontsize=11, fontweight="bold")
    ax2.set_ylim(0, 35)
    ax2.set_title("(B) Quorum Latency (P50 bar + P95 error bar)", fontsize=11.5, fontweight="bold")
    ax2.legend(loc="upper left", fontsize=8.5, ncol=1)

    fig.suptitle("Phase-by-Phase Performance Impact under Targeted Load", fontsize=13, fontweight="bold", y=1.02)
    save_png(fig, output_dir, "targeted_load_phase_comparison_metrics")


def plot_target_node_saturation(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot 4: Node Traffic Saturation (Target Nodes vs Non-Target Nodes)."""
    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    
    # Pick epidemic run as representative example for node saturation
    epi_res = next((r for r in results if r["route"] == "epidemic"), results[0])
    tpre = epi_res["tpre"]
    tatk = epi_res["tatk"]
    tmax = tpre + tatk + epi_res["tpost"]
    centers = epi_res["bin_centers"]
    
    target_nodes = set(epi_res["targets"])
    all_nodes = set(epi_res["net_node_tx"].keys())
    non_target_nodes = all_nodes - target_nodes
    
    # Calculate MB/s per node bin
    if epi_res["net_node_tx"]:
        target_tx = np.zeros(len(centers))
        non_target_tx = np.zeros(len(centers))
        
        for node in target_nodes:
            tx_b = epi_res["net_node_tx"][node]
            # Convert cumulative bytes to rate
            rate = np.diff(tx_b, prepend=tx_b[0]) / (centers[1] - centers[0]) / 1024.0  # KB/s
            target_tx += np.maximum(0, rate)
            
        for node in non_target_nodes:
            tx_b = epi_res["net_node_tx"][node]
            rate = np.diff(tx_b, prepend=tx_b[0]) / (centers[1] - centers[0]) / 1024.0  # KB/s
            non_target_tx += np.maximum(0, rate)

        ax.plot(centers, target_tx / len(target_nodes), color="#d62728", lw=2.5, label=f"Target Nodes Avg ({', '.join(target_nodes)})")
        ax.plot(centers, non_target_tx / max(1, len(non_target_nodes)), color="#1f77b4", lw=2.2, linestyle="--", label="Non-Target Nodes Avg")

    draw_attack_span(ax, tpre, tatk, "Targeted Load Phase (50 TPS flood)")
    ax.set_xlim(0, tmax)
    ax.set_ylim(bottom=0.0)
    ax.set_xlabel("Time since traffic start (seconds)", fontsize=11, fontweight="bold")
    ax.set_ylabel("Avg Egress Bandwidth (KB/s)", fontsize=11, fontweight="bold")
    ax.set_title("Node-Level Bandwidth Saturation on Targeted Interfaces", fontsize=13, fontweight="bold", pad=12)
    ax.legend(loc="upper right", fontsize=10, framealpha=0.95)

    save_png(fig, output_dir, "targeted_load_target_node_saturation")


def plot_latency_cdf_comparison(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot 5: Cumulative Distribution Function (CDF) of Confirmation Latency."""
    fig, ax = plt.subplots(figsize=(9, 4.8))

    for res in results:
        route = res["route"]
        pre_lats = np.sort(res["phase_latencies"]["Pre"])
        dur_lats = np.sort(res["phase_latencies"]["During"])
        
        if len(pre_lats) > 0:
            cdf_pre = np.arange(1, len(pre_lats) + 1) / len(pre_lats)
            ax.plot(pre_lats, cdf_pre, color=COLORS[route], linestyle="--", lw=1.8, label=f"{LABELS[route]} (Pre-Attack)")
        if len(dur_lats) > 0:
            cdf_dur = np.arange(1, len(dur_lats) + 1) / len(dur_lats)
            ax.plot(dur_lats, cdf_dur, color=COLORS[route], linestyle="-", lw=2.5, label=f"{LABELS[route]} (During Attack)")

    ax.set_xlim(0, 40)
    ax.set_ylim(0, 1.02)
    ax.set_xlabel("Quorum Confirmation Latency (seconds)", fontsize=11, fontweight="bold")
    ax.set_ylabel("Cumulative Probability", fontsize=11, fontweight="bold")
    ax.set_title("Quorum Latency Distribution: Pre-Attack vs During Attack", fontsize=13, fontweight="bold", pad=12)
    ax.legend(loc="lower right", fontsize=9, framealpha=0.95)

    save_png(fig, output_dir, "targeted_load_latency_cdf_comparison")


def plot_publication_dashboard(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Plot 6: Master Executive Publication Dashboard (4 panels)."""
    fig, axes = plt.subplots(2, 2, figsize=(14, 9.5), constrained_layout=True)
    ax_tp, ax_bg = axes[0, 0], axes[0, 1]
    ax_ph, ax_cd = axes[1, 0], axes[1, 1]

    tpre = results[0]["tpre"]
    tatk = results[0]["tatk"]
    tmax = tpre + tatk + results[0]["tpost"]
    centers = results[0]["bin_centers"]

    # (A) Throughput Timeline
    for res in results:
        route = res["route"]
        ax_tp.plot(centers, res["bg_confirmed_tps"], color=COLORS[route], lw=2.2, label=LABELS[route])
    draw_attack_span(ax_tp, tpre, tatk, "Attack Phase (50 TPS)")
    ax_tp.set_xlim(0, tmax)
    ax_tp.set_ylim(bottom=0.0)
    ax_tp.set_xlabel("Time (s)", fontsize=10, fontweight="bold")
    ax_tp.set_ylabel("Throughput", fontsize=10, fontweight="bold")
    ax_tp.set_title("(A) Background Confirmation Throughput", fontsize=11, fontweight="bold", loc="left")
    ax_tp.legend(loc="upper right", fontsize=8.5)

    # (B) Unconfirmed Backlog Growth
    for res in results:
        route = res["route"]
        ax_bg.plot(res["timeline_sec"], res["backlog"], color=COLORS[route], lw=2.2, label=LABELS[route])
    draw_attack_span(ax_bg, tpre, tatk, "")
    ax_bg.set_xlim(0, tmax)
    ax_bg.set_ylim(bottom=0.0)
    ax_bg.set_xlabel("Time (s)", fontsize=10, fontweight="bold")
    ax_bg.set_ylabel("Backlog (Bundles)", fontsize=10, fontweight="bold")
    ax_bg.set_title("(B) Unconfirmed Transaction Backlog Inflation", fontsize=11, fontweight="bold", loc="left")
    ax_bg.legend(loc="upper left", fontsize=8.5)

    # (C) Phase Confirmation Rate Breakdown
    phases = ["Pre", "During", "Post"]
    x = np.arange(len(phases))
    width = 0.25
    for i, res in enumerate(results):
        route = res["route"]
        vals = [res["phase_stats"][p]["bg_conf_rate"] for p in phases]
        pos = x + (i - 1) * width
        rects = ax_ph.bar(pos, vals, width, label=LABELS[route], color=COLORS[route], alpha=0.88, edgecolor="black", lw=0.6)
        for rect in rects:
            h = rect.get_height()
            ax_ph.annotate(f"{h:.1f}%", xy=(rect.get_x() + rect.get_width() / 2, h),
                           xytext=(0, 2), textcoords="offset points", ha="center", va="bottom", fontsize=7.5, fontweight="bold")
    ax_ph.set_xticks(x)
    ax_ph.set_xticklabels(["Pre-Attack", "During Attack", "Post-Attack"], fontsize=9.5, fontweight="bold")
    ax_ph.set_ylabel("Confirmation Rate (%)", fontsize=10, fontweight="bold")
    ax_ph.set_ylim(0, 115)
    ax_ph.set_title("(C) Phase-wise Background Finality", fontsize=11, fontweight="bold", loc="left")
    ax_ph.legend(loc="upper right", fontsize=8.5)

    # (D) Quorum Latency CDF
    for res in results:
        route = res["route"]
        lats = np.sort(res["phase_latencies"]["During"])
        if len(lats) > 0:
            cdf = np.arange(1, len(lats) + 1) / len(lats)
            ax_cd.plot(lats, cdf, color=COLORS[route], lw=2.2, label=f"{LABELS[route]} (Attack Phase)")
    ax_cd.set_xlim(0, 35)
    ax_cd.set_ylim(0, 1.02)
    ax_cd.set_xlabel("Quorum Latency (s)", fontsize=10, fontweight="bold")
    ax_cd.set_ylabel("Cumulative Probability", fontsize=10, fontweight="bold")
    ax_cd.set_title("(D) Quorum Latency CDF during Attack", fontsize=11, fontweight="bold", loc="left")
    ax_cd.legend(loc="lower right", fontsize=8.5)

    fig.suptitle("MeshPay Targeted Load Attack Resilience & Degradation Executive Dashboard", fontsize=14, fontweight="bold")
    save_png(fig, output_dir, "targeted_load_publication_dashboard")


# ---------------------------------------------------------------------------
# Report & Data Table Generation Functions
# ---------------------------------------------------------------------------

def generate_reports(results: List[Dict[str, Any]], output_dir: Path) -> None:
    """Generate CSV metrics and markdown analysis report."""
    csv_rows = []
    md_lines = [
        "# Targeted Load Attack Emulation Analytical Summary",
        "",
        "## Benchmark Configuration",
        "- **Attack Type**: Sustained 50 TPS Targeted Load Flood",
        "- **Duration**: 120 seconds ($t \\in [240\\text{s}, 360\\text{s}]$)",
        "- **Target Nodes**: `auth2`, `sta1`, `sta5`",
        "- **Background Workload**: 10 TPS across non-target clients",
        "",
        "## Key Findings & Performance Extraction",
        "",
    ]

    for res in results:
        route = res["route"]
        p_pre = res["phase_stats"]["Pre"]
        p_dur = res["phase_stats"]["During"]
        p_pst = res["phase_stats"]["Post"]
        
        csv_rows.append({
            "routing": route,
            "pre_bg_conf_pct": round(p_pre["bg_conf_rate"], 2),
            "pre_median_lat_s": round(p_pre["median_lat"], 2),
            "pre_p95_lat_s": round(p_pre["p95_lat"], 2),
            "dur_bg_conf_pct": round(p_dur["bg_conf_rate"], 2),
            "dur_atk_conf_pct": round(p_dur["atk_conf_rate"], 2),
            "dur_median_lat_s": round(p_dur["median_lat"], 2),
            "dur_p95_lat_s": round(p_dur["p95_lat"], 2),
            "post_bg_conf_pct": round(p_pst["bg_conf_rate"], 2),
            "post_median_lat_s": round(p_pst["median_lat"], 2),
            "post_p95_lat_s": round(p_pst["p95_lat"], 2),
            "max_backlog_bundles": int(np.max(res["backlog"])),
        })

        md_lines.extend([
            f"### Protocol: {LABELS[route]}",
            f"- **Pre-Attack Baseline ($t < 240\\text{{s}}$)**: Background confirmation rate = **{p_pre['bg_conf_rate']:.1f}%**, Median Latency = **{p_pre['median_lat']:.2f}s** (P95: {p_pre['p95_lat']:.2f}s).",
            f"- **Attack Window ($240\\text{{s}} \\le t \\le 360\\text{{s}}$)**: Background confirmation rate dropped to **{p_dur['bg_conf_rate']:.1f}%** (a **{p_pre['bg_conf_rate'] - p_dur['bg_conf_rate']:.1f}%** drop). Attack bundle confirmation rate was constrained to **{p_dur['atk_conf_rate']:.1f}%**. Median Latency increased **{p_dur['median_lat'] / max(0.1, p_pre['median_lat']):.1f}\\times** to **{p_dur['median_lat']:.2f}s**.",
            f"- **Post-Attack Recovery ($t > 360\\text{{s}}$)**: Background confirmation rate recovered to **{p_pst['bg_conf_rate']:.1f}%**, with unconfirmed backlog peaking at **{int(np.max(res['backlog']))} bundles**.",
            "",
        ])

    # Write CSV
    if csv_rows:
        headers = list(csv_rows[0].keys())
        lines = [",".join(headers)]
        for r in csv_rows:
            lines.append(",".join(str(r[h]) for h in headers))
        (output_dir / "targeted_load_metrics_summary.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Write Markdown
    (output_dir / "targeted_load_impact_analysis.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")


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
    
    order_keys = ["epidemic", "spray-and-wait", "prophet"]
    results.sort(key=lambda item: order_keys.index(item["route"]) if item["route"] in order_keys else 99)

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    print("Generating enhanced publication-ready figures (PNG only)...")
    plot_throughput_breakdown(results, output_dir)
    plot_load_impact_throughput_over_time(results, output_dir)
    plot_backlog_growth(results, output_dir)
    plot_phase_comparison_metrics(results, output_dir)
    plot_target_node_saturation(results, output_dir)
    plot_latency_cdf_comparison(results, output_dir)
    plot_publication_dashboard(results, output_dir)
    generate_reports(results, output_dir)

    print(f"Successfully generated enhanced figure suite in {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
