#!/usr/bin/env python3
"""Generate publication line figures (L1a, L1b, L2a, L2b, L3, L3b, L4, L5, L6)
from real Mininet-WiFi runs in results/btvn_suite/.

Style strictly matches IEEE/ACM journal figures:
  - 4 solid black spines, inward tick marks on all 4 borders, crisp white background, no grid
  - No top figure titles
  - Unified mobility palette: Low Speed = Navy (#1B2A4A, 'o'), Medium Speed = Blue (#0072B2, 's'),
    High Speed = Orange (#D55E00, '^'), Mixed Bimodal = Green (#009E73, 'D')
  - Crisp white boxed legends with black border
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
import random
import statistics
import sys
from typing import Any, Iterable

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dtn.tracing import read_traces

PALETTE = {
    "navy": "#1B2A4A",
    "teal": "#008080",
    "blue": "#0072B2",
    "orange": "#D55E00",
    "red": "#A51D24",
    "purple": "#6C3483",
    "green": "#009E73",
    "amber": "#E69F00",
    "slate": "#59636E",
    "light_gray": "#EAEFF4",
}


def bootstrap_interval(values: list[float], seed: int = 2026) -> tuple[float, float]:
    """Compute a 95% percentile bootstrap confidence interval for the sample mean."""
    if not values:
        return (math.nan, math.nan)
    if len(values) == 1:
        return (values[0], values[0])
    rng = random.Random(seed)
    means = sorted(statistics.mean(rng.choices(values, k=len(values))) for _ in range(2000))
    return means[49], means[1949]


def apply_pub_style(plt_mod) -> None:
    """Configure matplotlib rcParams for clean IEEE/ACM publication figures."""
    plt_mod.style.use("default")
    plt_mod.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
        "font.size": 10.5,
        "axes.labelsize": 11.5,
        "axes.labelweight": "normal",
        "axes.titlesize": 12.0,
        "axes.titleweight": "normal",
        "legend.fontsize": 9.5,
        "xtick.labelsize": 10.0,
        "ytick.labelsize": 10.0,
        "axes.spines.top": True,
        "axes.spines.right": True,
        "axes.spines.left": True,
        "axes.spines.bottom": True,
        "axes.grid": False,
        "xtick.direction": "in",
        "ytick.direction": "in",
        "xtick.top": True,
        "ytick.right": True,
        "figure.dpi": 300,
    })


def save_pub_fig(fig, out_dir: Path, stem: str) -> list[str]:
    """Save figure as both PDF and 300-DPI PNG."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = out_dir / f"{stem}.pdf"
    png_path = out_dir / f"{stem}.png"
    fig.savefig(pdf_path, bbox_inches="tight")
    fig.savefig(png_path, dpi=300, bbox_inches="tight")
    return [str(pdf_path), str(png_path)]


def write_csv(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    """Write summary plotting rows to CSV."""
    rows = list(rows)
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(dict.fromkeys(k for r in rows for k in r.keys()))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _style_ax(ax) -> None:
    ax.set_facecolor("white")
    ax.grid(False)
    for spine in ax.spines.values():
        spine.set_visible(True)
        spine.set_color("black")
        spine.set_linewidth(1.0)
    ax.tick_params(which="both", direction="in", top=True, right=True)


def _mean_ci(values: list[float], seed: int = 2026) -> tuple[float, float, float]:
    if not values:
        return math.nan, 0.0, 0.0
    m = statistics.mean(values)
    lo, hi = bootstrap_interval(values, seed=seed)
    return m, max(0.0, m - lo), max(0.0, hi - m)


def load_btvn_suite_runs(suite_root: Path) -> dict[str, list[dict[str, Any]]]:
    """Load passing btvn_metrics.json records grouped by case_id (filtering truncated runs)."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if not suite_root.is_dir():
        return grouped
    for status_path in sorted(suite_root.rglob("btvn_run_status.json")):
        run_dir = status_path.parent
        metrics_path = run_dir / "btvn_metrics.json"
        if not metrics_path.is_file():
            continue
        try:
            status = json.loads(status_path.read_text())
            if status.get("status") != "PASS":
                continue
            row = json.loads(metrics_path.read_text())
            # Exclude truncated runs (e.g. an aborted 5-payment b_relay_top_6 run)
            if row.get("n_created", 0) < 10:
                continue
            row["run_dir"] = str(run_dir)
            grouped[row["case_id"]].append(row)
        except (OSError, ValueError, KeyError):
            continue
    return grouped


def _plot_survival_curves(
    ax, series: list[tuple[str, str, str, float, list[list[tuple[float, bool]]]]],
    legend_loc: str = "center right",
) -> list[dict[str, Any]]:
    grid = np.linspace(0, 120, 121)
    csv_rows: list[dict[str, Any]] = []
    for label, color, ls, lw, runs_deltas in series:
        curves = []
        for deltas in runs_deltas:
            if not deltas:
                continue
            curves.append([
                100.0 * sum(1 for dt, ok in deltas if not (ok and dt <= t)) / len(deltas)
                for t in grid
            ])
        if not curves:
            continue
        mean_c = np.mean(curves, axis=0)
        ax.step(grid, mean_c, where="post", color=color, ls=ls, lw=lw, label=label)
        if len(curves) >= 2:
            sd_c = np.std(curves, axis=0)
            ax.fill_between(grid, np.clip(mean_c - sd_c, 0, 100),
                            np.clip(mean_c + sd_c, 0, 100), color=color, alpha=0.11, step="post")
        for t_idx in (0, 10, 20, 40, 60, 90, 120):
            csv_rows.append({"regime": label, "time_s": int(grid[t_idx]),
                             "uncertified_pct": round(float(mean_c[t_idx]), 2), "n_seeds": len(curves)})
    ax.axvline(60.0, color=PALETTE["slate"], ls="--", lw=1.2, label="Stressed Deadline ($T = 60$ s)")
    ax.set_xlabel("Time since payment creation $t$ [s]")
    ax.set_ylabel("Uncertified Payments [%]")
    ax.set_xlim(0, 120)
    ax.set_ylim(-3, 106)
    _style_ax(ax)
    ax.legend(loc=legend_loc, frameon=True, edgecolor="black", facecolor="white", framealpha=0.95, fontsize=8.8)
    return csv_rows


def generate_l1a_uniform_mobility(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L1a: Uncertified orders vs. time for uniform mobility speeds (Static, Low, Medium, High, Sparse)."""
    specs = [
        ("Static Compact (Connected)", "m_static_compact", PALETTE["slate"], ":", 2.0),
        ("Low Speed (0.5–2 m/s)", "m_low", "#1B2A4A", "-", 2.1),
        ("Medium Speed (3–5 m/s)", "m_medium", "#0072B2", "--", 2.1),
        ("High Speed (8–12 m/s)", "m_high", "#D55E00", "-.", 2.1),
        ("Sparse Disconnected (60 m)", "m_static_sparse", PALETTE["red"], ":", 2.0),
    ]
    series = []
    for lbl, sid, col, ls, lw in specs:
        rows = list(suite.get(sid, []))
        if rows:
            series.append((lbl, col, ls, lw, [r["duration_deltas"] for r in rows]))

    fig, ax = plt.subplots(figsize=(7.6, 4.4))
    csv_rows = _plot_survival_curves(ax, series, legend_loc="center right")
    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L1a_mobility_uniform_survival")
    plt.close(fig)
    write_csv(out_dir / "L1a_mobility_uniform_survival.csv", csv_rows)
    return {"files": paths, "regimes": len(series)}


def generate_l1b_mixed_mobility(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L1b: Uncertified orders vs. time for heterogeneous/mixed mobility vs. uniform references."""
    specs = [
        ("Mixed Bimodal (50% Slow + 50% Fast)", "m_mixed_bimodal", PALETTE["green"], "-", 2.3),
        ("Static Authorities + Mobile Clients", "m_static_auth_mobile_client", "#0072B2", "-", 2.1),
        ("Fast Authorities + Slow Clients", "m_fast_auth_slow_client", PALETTE["purple"], "--", 2.1),
        ("Low Speed Ref. (0.5–2 m/s)", "m_low", "#1B2A4A", ":", 1.6),
        ("High Speed Ref. (8–12 m/s)", "m_high", "#D55E00", "-.", 1.6),
    ]
    series = []
    for lbl, sid, col, ls, lw in specs:
        rows = list(suite.get(sid, []))
        if rows:
            series.append((lbl, col, ls, lw, [r["duration_deltas"] for r in rows]))

    fig, ax = plt.subplots(figsize=(7.6, 4.4))
    csv_rows = _plot_survival_curves(ax, series, legend_loc="upper right")
    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L1b_mobility_mixed_survival")
    plt.close(fig)
    write_csv(out_dir / "L1b_mobility_mixed_survival.csv", csv_rows)
    return {"files": paths, "regimes": len(series)}


def generate_l2a_storage_and_bandwidth(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L2a: Storage Eviction (Permanent Loss) vs. Contact Bandwidth (Queueing Delay)."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.6, 4.4), sharey=True)
    csv_rows: list[dict[str, Any]] = []

    deadline_specs = [
        ("p_q_run_end", "Eventual (Run End)", "#1B2A4A", "o", "--"),
        ("p_q_120s", "Standard Deadline (T = 120 s)", "#0072B2", "s", "-"),
        ("p_q_60s", "Stressed Deadline (T = 60 s)", "#D55E00", "^", "-."),
    ]

    def _plot_deadline_panel(ax, panel_name: str, levels: list[tuple[str, str]], prefix: str, seed_base: int) -> None:
        series_vals: dict[str, tuple[list[int], list[float]]] = {}
        for s_idx, (metric_key, lbl, col, mk, ls) in enumerate(deadline_specs):
            xs, ys, ylo, yhi = [], [], [], []
            for idx, (key, disp) in enumerate(levels):
                rows = suite.get(f"{prefix}{key}_medium", [])
                if not rows:
                    continue
                vals = [100.0 * r.get(metric_key, 0.0) for r in rows]
                m, lo, hi = _mean_ci(vals, seed=seed_base + s_idx * 20 + idx)
                xs.append(idx); ys.append(m); ylo.append(lo); yhi.append(hi)
                csv_rows.append({
                    "panel": panel_name,
                    "metric": lbl,
                    "x": disp,
                    "n_seeds": len(rows),
                    "cert_rate_pct": round(m, 2),
                })
            if xs:
                series_vals[metric_key] = (xs, ys)
                ax.errorbar(xs, ys, yerr=[ylo, yhi], color=col, marker=mk, ls=ls,
                            lw=1.9, ms=6.5, capsize=3.5, capthick=1.2, elinewidth=1.2, label=lbl)

        if "p_q_120s" in series_vals and "p_q_run_end" in series_vals:
            xs_b, y_120 = series_vals["p_q_120s"]
            _, y_end = series_vals["p_q_run_end"]
            ax.fill_between(xs_b, y_120, y_end, color="#0072B2", alpha=0.14,
                            label="Recoverable After 120 s")

        ax.set_xticks(range(len(levels)), [d for _, d in levels])
        ax.set_ylim(0, 105)
        _style_ax(ax)

    # Left: Relay buffer storage capacity sweep (eviction -> permanent loss)
    store_levels = [("8", "8"), ("16", "16"), ("32", "32"), ("64", "64"), ("unbounded", "Unb.")]
    _plot_deadline_panel(ax1, "storage", store_levels, "c_store_", seed_base=400)
    ax1.set_xlabel("Relay Buffer Capacity [bundles]")
    ax1.set_ylabel("Certification Rate [%]")
    ax1.legend(loc="lower right", frameon=True, edgecolor="black", facecolor="white",
               framealpha=0.95, fontsize=8.5)

    # Right: Per-contact bandwidth sweep (queueing -> recoverable delay)
    bw_levels = [("1", "1"), ("2", "2"), ("4", "4"), ("8", "8"), ("32", "32")]
    _plot_deadline_panel(ax2, "bandwidth", bw_levels, "c_bw_", seed_base=460)
    ax2.set_xlabel("Per-Contact Transfer Budget [bundles / contact]")
    ax2.legend(loc="lower right", frameon=True, edgecolor="black", facecolor="white",
               framealpha=0.95, fontsize=8.5)

    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L2a_capacity_storage_and_bandwidth")
    plt.close(fig)
    write_csv(out_dir / "L2a_capacity_storage_and_bandwidth.csv", csv_rows)
    return {"files": paths, "points": len(csv_rows)}


def generate_l2b_load_mobility_ceiling(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L2b: Offered Load vs. Mobility Capacity Ceiling under finite contact capacity."""
    rates = [("010", 3), ("025", 5), ("050", 8)]
    mob_series = [
        ("bimodal", "Mixed Bimodal (50% Slow + 50% Fast)", PALETTE["green"], "D", "-"),
        ("medium", "Medium Speed (3–5 m/s)", "#0072B2", "s", "-"),
        ("low", "Low Speed (0.5–2 m/s)", "#1B2A4A", "o", "-"),
        ("high", "High Speed (8–12 m/s)", "#D55E00", "^", "-"),
    ]
    fig, ax = plt.subplots(figsize=(7.6, 4.4))
    csv_rows: list[dict[str, Any]] = []
    for prof, lbl, col, mk, ls in mob_series:
        xs, ys, ylo, yhi = [], [], [], []
        for idx, (rkey, rval) in enumerate(rates):
            rows = suite.get(f"c_cap_rate{rkey}_{prof}", [])
            if not rows:
                continue
            m, lo, hi = _mean_ci([100.0 * r["p_q_120s"] for r in rows], seed=500 + idx)
            xs.append(rval); ys.append(m); ylo.append(lo); yhi.append(hi)
            csv_rows.append({"mobility": lbl, "rate_tx_s": rval, "n_seeds": len(rows),
                             "p_q_120s_pct": round(m, 2)})
        if xs:
            ax.errorbar(xs, ys, yerr=[ylo, yhi], color=col, marker=mk, ls=ls,
                        lw=1.9, ms=6.8, capsize=3.5, capthick=1.2, elinewidth=1.2, label=lbl)

    ax.set_xticks([3, 5, 8], ["3", "5", "8"])
    ax.set_xlim(2.5, 8.5)
    ax.set_ylim(0, 100)
    ax.set_xlabel("Offered Payment Rate [tx/s]")
    ax.set_ylabel("Certification Rate [%]")
    _style_ax(ax)
    ax.legend(loc="upper right", frameon=True, edgecolor="black", facecolor="white", framealpha=0.95)
    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L2b_load_mobility_ceiling")
    plt.close(fig)
    write_csv(out_dir / "L2b_load_mobility_ceiling.csv", csv_rows)
    return {"files": paths, "points": len(csv_rows)}


def generate_l3_byzantine_placement(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L3: Strategic Top-Centrality vs. Random Byzantine Relay Placement across 0-2-4-6 relays."""
    fig, ax = plt.subplots(figsize=(7.6, 4.5))
    csv_rows: list[dict[str, Any]] = []
    counts = [0, 2, 4, 6]

    series_defs = [
        ("Medium Speed (Random Relays)", PALETTE["slate"], "D", "--",
         {0: "b_ctrl_medium", 2: "b_relay_rand_2", 4: "b_relay_rand_4", 6: "b_relay_rand_6"}, 600),
        ("Medium Speed (3–5 m/s, Top-Centrality)", "#0072B2", "s", "-",
         {0: "b_ctrl_medium", 2: "b_relay_top_2", 4: "b_relay_top_4", 6: "b_relay_top_6"}, 640),
        ("Low Speed (0.5–2 m/s, Top-Centrality)", "#1B2A4A", "o", "-",
         {0: "b_ctrl_low", 2: "b_relay_top_low_2", 4: "b_relay_top_low_4", 6: "b_relay_top_low_6"}, 660),
        ("High Speed (8–12 m/s, Top-Centrality)", "#D55E00", "^", "-",
         {0: "b_ctrl_high", 2: "b_relay_top_high_2", 4: "b_relay_top_high_4", 6: "b_relay_top_high_6"}, 680),
    ]
    for lbl, col, mk, ls, mapping, seed_base in series_defs:
        xs, ys, ylo, yhi = [], [], [], []
        for k in counts:
            rows = suite.get(mapping[k], [])
            if not rows:
                continue
            m, lo, hi = _mean_ci([100.0 * r["p_q_120s"] for r in rows], seed=seed_base + k)
            xs.append(k); ys.append(m); ylo.append(lo); yhi.append(hi)
            csv_rows.append({"series": lbl, "relays": k, "n_seeds": len(rows),
                             "p_q_120s_pct": round(m, 2)})
        if xs:
            ax.errorbar(xs, ys, yerr=[ylo, yhi], color=col, marker=mk, ls=ls,
                        lw=1.9, ms=6.4, capsize=3.5, capthick=1.2, elinewidth=1.2, label=lbl)

    ax.set_xticks(counts, ["0 Relays\n(0%)", "2 Relays\n(10%)", "4 Relays\n(20%)", "6 Relays\n(30%)"])
    ax.set_xlabel("Byzantine Client Relays")
    ax.set_ylabel("Certification Rate [%]")
    ax.set_xlim(-0.4, 6.4)
    ax.set_ylim(25, 105)
    _style_ax(ax)
    ax.legend(loc="lower left", frameon=True, edgecolor="black", facecolor="white", framealpha=0.95, fontsize=8.6)
    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L3_byzantine_relays_and_authorities")
    plt.close(fig)
    write_csv(out_dir / "L3_byzantine_relays_and_authorities.csv", csv_rows)
    return {"files": paths, "points": len(csv_rows)}


def generate_l3b_byzantine_authorities_and_joint(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L3b: Silent Byzantine Authorities (f_a = 0..3 of 8) x Top-Centrality Relays (f_r = 0, 2, 4)."""
    fig, ax = plt.subplots(figsize=(7.6, 4.5))
    csv_rows: list[dict[str, Any]] = []
    series_defs = [
        ("f_r = 0 (Honest Relays)", "#1B2A4A", "o", "-", {
            0: "b_ctrl_medium",
            1: "b_auth_silent_1",
            2: "b_auth_silent_2",
            3: "b_auth_silent_3",
        }),
        ("f_r = 2 Top-Centrality Relays (10%)", "#0072B2", "s", "--", {
            0: "b_relay_top_2",
            1: "b_joint_fa1_fr2",
            2: "b_joint_fa2_fr2",
        }),
        ("f_r = 4 Top-Centrality Relays (20%)", "#D55E00", "^", "-.", {
            0: "b_relay_top_4",
            1: "b_joint_fa1_fr4",
            2: "b_joint_fa2_fr4",
        }),
    ]
    for lbl, col, mk, ls, mapping in series_defs:
        xs, ys, ylo, yhi = [], [], [], []
        for fa in sorted(mapping):
            cid = mapping[fa]
            rows = suite.get(cid, [])
            if not rows:
                continue
            m, lo, hi = _mean_ci([100.0 * r["p_q_120s"] for r in rows], seed=680 + fa)
            xs.append(fa); ys.append(m); ylo.append(lo); yhi.append(hi)
            csv_rows.append({"series": lbl, "fa": fa, "case_id": cid, "n_seeds": len(rows),
                             "p_q_120s_pct": round(m, 2)})
        if xs:
            ax.errorbar(xs, ys, yerr=[ylo, yhi], color=col, marker=mk, ls=ls,
                        lw=1.9, ms=6.5, capsize=3.5, capthick=1.2, elinewidth=1.2, label=lbl)

    ax.axvline(8.0 / 3.0, color=PALETTE["red"], ls=":", lw=1.5,
               label=r"Authority Fault Bound $W_e/3$ ($2.67/8$)")
    ax.set_xticks([0, 1, 2, 3], ["0 (0%)", "1 (12.5%)", "2 (25.0%)", "3 (37.5%)"])
    ax.set_xlim(-0.25, 3.25)
    ax.set_ylim(-4, 107)
    ax.set_xlabel("Silent Byzantine Authorities $f_a$ (of 8)")
    ax.set_ylabel("Certification Rate [%]")
    _style_ax(ax)
    ax.legend(loc="lower left", frameon=True, edgecolor="black", facecolor="white", framealpha=0.95, fontsize=8.4)
    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L3b_byzantine_authorities_and_joint")
    plt.close(fig)
    write_csv(out_dir / "L3b_byzantine_authorities_and_joint.csv", csv_rows)
    return {"files": paths, "points": len(csv_rows)}


def generate_l4_compounding_conditions(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L4: Progressive Compounding of the 3 Conditional Liveness Conditions across Mobility Regimes."""
    regimes = [
        ("Low Speed\n(0.5–2 m/s)", "m_low", "x_ctrl_low_tightcap", "x_low_tightcap_top2"),
        ("Medium Speed\n(3–5 m/s)", "m_medium", "x_ctrl_medium_tightcap", None),
        ("High Speed\n(8–12 m/s)", "m_high", "x_ctrl_high_tightcap", "x_high_tightcap_top2"),
        ("Mixed Bimodal\n(Slow + Fast)", "m_mixed_bimodal", "x_ctrl_bimodal_tightcap", "x_bimodal_tightcap_fastmules2"),
    ]
    fig, ax = plt.subplots(figsize=(7.8, 4.5))
    csv_rows: list[dict[str, Any]] = []

    layer_specs = [
        (1, "Cond. 1 Only: Mobility (Benign, Unbounded)", "#1B2A4A", "o", "-"),
        (2, "Cond. 1 + 2: + Finite Capacity & Load (8 tx/s)", "#0072B2", "s", "--"),
        (3, "Cond. 1 + 2 + 3: + Targeted Byzantine Relays", "#D55E00", "^", "-."),
    ]
    for tuple_idx, lbl, col, mk, ls in layer_specs:
        xs, ys, ylo, yhi = [], [], [], []
        for x_i, r_tuple in enumerate(regimes):
            cid = r_tuple[tuple_idx]
            if not cid or not suite.get(cid):
                continue
            rows = suite[cid]
            m, lo, hi = _mean_ci([100.0 * r["p_q_120s"] for r in rows], seed=700 + tuple_idx * 10 + x_i)
            xs.append(x_i); ys.append(m); ylo.append(lo); yhi.append(hi)
            csv_rows.append({"layer": lbl, "regime": r_tuple[0].replace("\n", " "),
                             "case_id": cid, "n_seeds": len(rows), "p_q_120s_pct": round(m, 2)})
        if xs:
            ax.errorbar(xs, ys, yerr=[ylo, yhi], color=col, marker=mk, ls=ls,
                        lw=1.9, ms=6.8, capsize=3.5, capthick=1.2, elinewidth=1.2, label=lbl)

    ax.set_xticks(range(len(regimes)), [r[0] for r in regimes])
    ax.set_xlim(-0.35, len(regimes) - 0.65)
    ax.set_ylim(0, 112)
    ax.set_ylabel("Certification Rate [%]")
    _style_ax(ax)
    ax.legend(loc="center right", frameon=True, edgecolor="black", facecolor="white", framealpha=0.95, fontsize=8.5)
    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L4_three_condition_interaction")
    plt.close(fig)
    write_csv(out_dir / "L4_three_condition_interaction.csv", csv_rows)
    return {"files": paths, "points": len(csv_rows)}


def generate_l5_scalability(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L5: Real Mininet-WiFi Scalability — (a) Spatial Node Density, (b) Authority Committee Size."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.6, 4.4))
    csv_rows: list[dict[str, Any]] = []
    area_m2 = 200.0 * 160.0  # 32,000 m^2

    # Panel (a): Spatial Node Density (clients per 1,000 m^2) at N_a = 8
    client_counts = [10, 20, 30, 40]
    densities = [n / area_m2 * 1e3 for n in client_counts]
    for suffix, lbl, col, mk, ls in (
        ("ctrl", "0% Byzantine Relays", "#1B2A4A", "o", "-"),
        ("byz20", "20% Top-Centrality Relays", "#D55E00", "^", "--"),
    ):
        xs, ys, ylo, yhi = [], [], [], []
        for idx, (nc, rho) in enumerate(zip(client_counts, densities)):
            rows = suite.get(f"s_density_{nc}c_8a_{suffix}", [])
            if not rows:
                continue
            m, lo, hi = _mean_ci([100.0 * r["p_q_120s"] for r in rows], seed=800 + idx)
            xs.append(rho); ys.append(m); ylo.append(lo); yhi.append(hi)
            csv_rows.append({"panel": "density", "series": lbl, "clients": nc,
                             "density_1e3_per_m2": round(rho, 3), "n_seeds": len(rows),
                             "p_q_120s_pct": round(m, 2)})
        if xs:
            ax1.errorbar(xs, ys, yerr=[ylo, yhi], color=col, marker=mk, ls=ls,
                         lw=1.9, ms=6.5, capsize=3.5, capthick=1.2, elinewidth=1.2, label=lbl)

    ax1.set_xticks(densities, [f"{d:.2f}" for d in densities])
    ax1.set_xlim(0.22, 1.34)
    ax1.set_ylim(0, 107)
    ax1.set_xlabel(r"Client Node Density [$\times 10^{-3}$ nodes/m$^2$]")
    ax1.set_ylabel("Certification Rate [%]")
    _style_ax(ax1)
    ax1.legend(loc="lower left", frameon=True, edgecolor="black", facecolor="white", framealpha=0.95)

    # Panel (b): Authority Committee Size (N_a = 4, 8, 12, 16 at N_c = 20) — Cert Rate + Median TTQ
    auth_counts = [4, 8, 12, 16]
    xs, pq_m, pq_lo, pq_hi, ttq_m = [], [], [], [], []
    for idx, na in enumerate(auth_counts):
        rows = suite.get(f"s_authscale_20c_{na}a", [])
        if not rows:
            continue
        m, lo, hi = _mean_ci([100.0 * r["p_q_120s"] for r in rows], seed=850 + idx)
        ttqs = [r["ttq_median_s"] for r in rows if r.get("ttq_median_s") is not None]
        tm = statistics.mean(ttqs) if ttqs else math.nan
        xs.append(na); pq_m.append(m); pq_lo.append(lo); pq_hi.append(hi); ttq_m.append(tm)
        csv_rows.append({"panel": "auth_committee", "authorities": na, "n_seeds": len(rows),
                         "p_q_120s_pct": round(m, 2),
                         "median_ttq_s": round(tm, 2) if not math.isnan(tm) else None})

    l1 = ax2.errorbar(xs, pq_m, yerr=[pq_lo, pq_hi], color="#0072B2", marker="s", ls="-",
                      lw=1.9, ms=6.5, capsize=3.5, capthick=1.2, elinewidth=1.2,
                      label="Certification Rate [%]")
    ax2.set_xticks(auth_counts, [str(a) for a in auth_counts])
    ax2.set_xlim(2.8, 17.2)
    ax2.set_ylim(0, 107)
    ax2.set_xlabel("Authority Committee Size $N_a$ ($N_c = 20$)")
    ax2.set_ylabel("Certification Rate [%]")
    _style_ax(ax2)

    ax2_r = ax2.twinx()
    l2 = ax2_r.plot(xs, ttq_m, color="#D55E00", marker="^", ls="--", lw=1.9, ms=6.5,
                    label="Median Time-to-Quorum [s]")
    ax2_r.set_ylabel("Median Time-to-Quorum [s]", color="#D55E00")
    ax2_r.tick_params(axis="y", direction="in", colors="#D55E00")
    ax2_r.set_ylim(0, 95)
    for spine in ax2_r.spines.values():
        spine.set_visible(True)
        spine.set_color("black")
        spine.set_linewidth(1.0)

    handles = [l1, l2[0]]
    ax2.legend(handles, [h.get_label() for h in handles], loc="lower left", frameon=True,
               edgecolor="black", facecolor="white", framealpha=0.95, fontsize=8.8)

    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L5_node_scalability")
    plt.close(fig)
    write_csv(out_dir / "L5_node_scalability.csv", csv_rows)
    return {"files": paths, "points": len(csv_rows)}


def extract_weight_curve(run_dir: Path) -> tuple[list[float], list[float]]:
    """Compute mean collected authority weight fraction over t in [0..120s] from traces."""
    events = read_traces([run_dir / "traces/payments.jsonl"])
    state = json.loads((run_dir / "weighted_quorum_state.json").read_text(encoding="utf-8"))
    snap = state["snapshots"][str(state["current_epoch"])]
    total_w = float(snap["total_weight_units"])

    created: dict[str, float] = {}
    returned: dict[str, dict[str, tuple[float, int]]] = defaultdict(dict)
    for ev in events:
        kind = ev.get("event")
        oid = str(ev.get("order_id", ""))
        t = float(ev.get("time", 0.0))
        if kind == "payment_created" and oid:
            created[oid] = t
        elif (
            kind == "signed_transfer_order_delivered_to_collector"
            and oid
            and ev.get("accepted_by_collector") is True
        ):
            auth = str(ev.get("authority"))
            w = int(ev.get("authority_weight_units", 0))
            if auth not in returned[oid] or t < returned[oid][auth][0]:
                returned[oid][auth] = (t, w)

    grid_t = [float(x) for x in range(0, 121, 2)]
    curve: list[float] = []
    for dt in grid_t:
        if not created or total_w <= 0:
            curve.append(0.0)
            continue
        vals = [
            sum(w for t_arr, w in returned[oid].values() if t_arr - t0 <= dt) / total_w
            for oid, t0 in created.items()
        ]
        curve.append(statistics.mean(vals))
    return grid_t, curve


def generate_l6_quorum_weight_accumulation(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L6: Mean Collected Authority Weight vs. Time Against the 75% (6-of-8) Quorum Threshold."""
    series_defs = [
        ("m_static_compact", "Static Baseline (0 Relays)", PALETTE["slate"], ":"),
        ("b_ctrl_medium", "Medium Speed (0 Relays)", PALETTE["green"], "-"),
        ("b_relay_top_2", "Medium Speed + 2 Top Relays (10%)", "#1B2A4A", "-"),
        ("b_relay_top_4", "Medium Speed + 4 Top Relays (20%)", "#0072B2", "--"),
        ("b_relay_top_6", "Medium Speed + 6 Top Relays (30%)", "#D55E00", "-."),
        ("m_static_sparse", "Sparse Disconnected (60 m)", PALETTE["red"], ":"),
    ]
    fig, ax = plt.subplots(figsize=(7.6, 4.4))
    csv_rows: list[dict[str, Any]] = []
    for sc, lbl, col, ls in series_defs:
        rows = suite.get(sc, [])
        if not rows:
            continue
        curves: list[list[float]] = []
        grid_t: list[float] | None = None
        for r in rows:
            rdir = Path(r["run_dir"])
            if not (rdir / "traces/payments.jsonl").is_file() or not (rdir / "weighted_quorum_state.json").is_file():
                continue
            gt, curve = extract_weight_curve(rdir)
            grid_t = gt
            curves.append(curve)
        if not curves or grid_t is None:
            continue
        mean_c = np.mean(curves, axis=0) * 100.0
        ax.plot(grid_t, mean_c, color=col, ls=ls, lw=2.1, label=lbl)
        if len(curves) >= 2:
            sd_c = np.std(curves, axis=0) * 100.0
            ax.fill_between(grid_t, np.clip(mean_c - sd_c, 0, 100),
                            np.clip(mean_c + sd_c, 0, 100), color=col, alpha=0.11)
        for idx in (0, 5, 15, 30, 60):
            if idx < len(grid_t):
                csv_rows.append({"scenario": lbl, "time_s": grid_t[idx],
                                 "mean_weight_pct": round(float(mean_c[idx]), 2), "n_seeds": len(curves)})

    ax.axhline(75.0, color="black", ls="--", lw=1.4, label="Quorum Threshold (6 of 8 = 75%)")
    ax.set_xlabel("Time since payment creation $t$ [s]")
    ax.set_ylabel("Mean Collected Authority Weight [%]")
    ax.set_xlim(0, 120)
    ax.set_ylim(-2, 102)
    _style_ax(ax)
    ax.legend(loc="lower right", frameon=True, edgecolor="black", facecolor="white", framealpha=0.95, fontsize=8.4)
    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L6_quorum_weight_accumulation")
    plt.close(fig)
    write_csv(out_dir / "L6_quorum_weight_accumulation.csv", csv_rows)
    return {"files": paths, "points": len(csv_rows)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite-root", type=Path, default=ROOT / "results/btvn_suite")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "figures/btvn_liveness")
    args = parser.parse_args()

    apply_pub_style(plt)
    suite = load_btvn_suite_runs(args.suite_root)
    out_dir = args.output_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = {
        "L1a": generate_l1a_uniform_mobility(suite, out_dir),
        "L1b": generate_l1b_mixed_mobility(suite, out_dir),
        "L2a": generate_l2a_storage_and_bandwidth(suite, out_dir),
        "L2b": generate_l2b_load_mobility_ceiling(suite, out_dir),
        "L3": generate_l3_byzantine_placement(suite, out_dir),
        "L3b": generate_l3b_byzantine_authorities_and_joint(suite, out_dir),
        "L4": generate_l4_compounding_conditions(suite, out_dir),
        "L5": generate_l5_scalability(suite, out_dir),
        "L6": generate_l6_quorum_weight_accumulation(suite, out_dir),
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
