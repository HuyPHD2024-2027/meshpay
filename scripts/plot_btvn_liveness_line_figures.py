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
import gzip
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
    """Save figure as 300-DPI PNG."""
    out_dir.mkdir(parents=True, exist_ok=True)
    png_path = out_dir / f"{stem}.png"
    fig.savefig(png_path, dpi=300, bbox_inches="tight")
    return [str(png_path)]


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
        rel_parts = status_path.relative_to(suite_root).parts
        if any(p.startswith("_") or "_incomplete_" in p or "_archive" in p for p in rel_parts):
            continue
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
            if row.get("host_load1_mean") is None:
                resource_path = run_dir / "host_resources.jsonl"
                if resource_path.is_file():
                    loads = []
                    for line in resource_path.read_text(encoding="utf-8").splitlines():
                        try:
                            loads.append(float(json.loads(line)["load_average"][0]))
                        except (ValueError, KeyError, IndexError, TypeError):
                            continue
                    if loads:
                        row["host_load1_mean"] = statistics.mean(loads)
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
                100.0 * sum(1 for dt, ok in deltas if (ok and dt <= t)) / len(deltas)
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
                             "certified_pct": round(float(mean_c[t_idx]), 2), "n_seeds": len(curves)})
    ax.axvline(60.0, color=PALETTE["slate"], ls="--", lw=1.2, label="Stressed Deadline ($T = 60$ s)")
    ax.set_xlabel("Time since payment creation $t$ [s]")
    ax.set_ylabel("Certified Payment Rate [%]")
    ax.set_xlim(0, 120)
    ax.set_ylim(-3, 106)
    _style_ax(ax)
    ax.legend(loc=legend_loc, frameon=True, edgecolor="black", facecolor="white", framealpha=0.95, fontsize=8.8)
    return csv_rows


def generate_l1a_uniform_mobility(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L1a: Certified payment rate vs. time for uniform mobility speeds (Static, Low, Medium, High, Sparse)."""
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
    csv_rows = _plot_survival_curves(ax, series, legend_loc="lower right")
    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L1a_mobility_uniform_survival")
    plt.close(fig)
    write_csv(out_dir / "L1a_mobility_uniform_survival.csv", csv_rows)
    return {"files": paths, "regimes": len(series)}


def generate_l1b_mixed_mobility(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L1b: Certified payment rate vs. time for heterogeneous/mixed mobility vs. uniform references."""
    specs = [
        ("Mixed Bimodal (50% Slow + 50% Fast)", "m_mixed_bimodal", PALETTE["green"], "-", 2.3),
        ("Static Authorities + Medium Speed Clients", "m_static_auth_mobile_client", "#0072B2", "-", 2.1),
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
    csv_rows = _plot_survival_curves(ax, series, legend_loc="lower right")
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

    def _plot_deadline_panel(
        ax,
        panel_name: str,
        levels: list[tuple[str, str]],
        prefix: str,
        seed_base: int,
        *,
        record_csv: bool = True,
    ) -> None:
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
                if record_csv:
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
    paths = list(save_pub_fig(fig, out_dir, "L2a_capacity_storage_and_bandwidth"))
    plt.close(fig)

    # Standalone single-panel exports
    for fname, panel_name, levels, prefix, seed_base, xlabel in (
        ("L2a_storage_capacity", "storage", store_levels, "c_store_", 400, "Relay Buffer Capacity [bundles]"),
        ("L2a_contact_budget", "bandwidth", bw_levels, "c_bw_", 460, "Per-Contact Transfer Budget [bundles / contact]"),
    ):
        sfig, sax = plt.subplots(figsize=(7.2, 4.4))
        _plot_deadline_panel(sax, panel_name, levels, prefix, seed_base=seed_base, record_csv=False)
        sax.set_xlabel(xlabel)
        sax.set_ylabel("Certification Rate [%]")
        sax.legend(loc="lower right", frameon=True, edgecolor="black", facecolor="white",
                   framealpha=0.95, fontsize=8.5)
        sfig.tight_layout()
        paths.extend(save_pub_fig(sfig, out_dir, fname))
        plt.close(sfig)

    write_csv(out_dir / "L2a_capacity_storage_and_bandwidth.csv", csv_rows)
    return {"files": paths, "points": len(csv_rows)}


def generate_l2b_load_mobility_ceiling(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L2b: Offered Load vs. Mobility Capacity Ceiling under finite contact capacity."""
    rates = [("010", 0.10), ("025", 0.25), ("050", 0.50)]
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

    ax.set_xticks([0.10, 0.25, 0.50], ["0.10", "0.25", "0.50"])
    ax.set_xlim(0.05, 0.55)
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


def generate_l3c_byzantine_cliff_and_latency(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L3c: 2-panel Byzantine impact — 60s certification cliff & median latency penalty."""
    series_specs = [
        (
            "Honest Relays ($f_r = 0$)",
            0,
            "#1B2A4A",
            "o",
            "-",
            [(0, "b_ctrl_medium"), (1, "b_auth_silent_1"), (2, "b_auth_silent_2"), (3, "b_auth_silent_3")],
        ),
        (
            "4 Targeted Bad Relays (20%)",
            4,
            "#D55E00",
            "^",
            "-.",
            [(0, "b_relay_top_4"), (1, "b_joint_fa1_fr4"), (2, "b_joint_fa2_fr4")],
        ),
    ]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.2))
    csv_rows: list[dict[str, Any]] = []

    for lbl, fr, col, mk, ls, cases in series_specs:
        xs_c, ys_c, ylo_c, yhi_c = [], [], [], []
        xs_l, ys_l = [], []
        for idx, (fa, cid) in enumerate(cases):
            rows = suite.get(cid, [])
            if not rows:
                continue
            m_c, lo_c, hi_c = _mean_ci([100.0 * r["p_q_60s"] for r in rows], seed=700 + fr * 10 + idx)
            xs_c.append(fa); ys_c.append(m_c); ylo_c.append(lo_c); yhi_c.append(hi_c)

            med_vals = [float(r["ttq_median_s"]) for r in rows if r.get("ttq_median_s") is not None and r.get("p_q_120s", 0) > 0]
            med_s = float(sum(med_vals) / len(med_vals)) if med_vals else None
            if med_s is not None:
                xs_l.append(fa); ys_l.append(med_s)

            csv_rows.append({
                "series": lbl,
                "fa": fa,
                "fr": fr,
                "case_id": cid,
                "n_seeds": len(rows),
                "p_q_60s_pct": round(m_c, 2),
                "ttq_median_s": round(med_s, 2) if med_s is not None else "",
            })

        if xs_c:
            ax1.errorbar(xs_c, ys_c, yerr=[ylo_c, yhi_c], color=col, marker=mk, ls=ls,
                         lw=2.0, ms=6.8, capsize=3.5, capthick=1.2, elinewidth=1.2, label=lbl)
            for x_v, y_v in zip(xs_c, ys_c):
                dy = 3.2 if (fr == 0 or x_v == 2) else -6.2
                ax1.annotate(f"{y_v:.1f}%", (x_v, y_v), textcoords="offset points",
                             xytext=(0, 6 if dy > 0 else -12), ha="center",
                             fontsize=8.2, fontweight="bold", color=col)
            if fr == 4 and len(xs_c) == 3:
                ax1.plot([2, 3], [ys_c[-1], 0.0], color=col, ls=":", lw=1.4, alpha=0.8)
                ax1.scatter([3], [0.0], color=col, marker=mk, s=42, zorder=4)

        if xs_l:
            ax2.plot(xs_l, ys_l, color=col, marker=mk, ls=ls, lw=2.0, ms=6.8, label=lbl)
            for x_v, y_v in zip(xs_l, ys_l):
                offset_y = -13 if fr == 0 else 7
                ax2.annotate(f"{y_v:.1f}s", (x_v, y_v), textcoords="offset points",
                             xytext=(0, offset_y), ha="center",
                             fontsize=8.2, fontweight="bold", color=col)

    # Left panel formatting: 60s deadline certification cliff
    ax1.axvline(8.0 / 3.0, color=PALETTE["red"], ls=":", lw=1.6,
                label=r"Fault Bound $W_e/3$ ($2.67/8$)")
    ax1.set_xticks([0, 1, 2, 3], ["0 (0%)", "1 (12.5%)", "2 (25.0%)", "3 (37.5%)"])
    ax1.set_xlim(-0.3, 3.3)
    ax1.set_ylim(-5, 82)
    ax1.set_xlabel("Silent Byzantine Authorities $f_a$ (of 8)")
    ax1.set_ylabel("Certified within 60 s [%]")
    ax1.set_title("(a) Tight-Deadline Certification Cliff", fontsize=10.5, fontweight="bold")
    _style_ax(ax1)
    ax1.legend(loc="lower left", frameon=True, edgecolor="black", facecolor="white", framealpha=0.95, fontsize=8.0)

    # Right panel formatting: Median Time-to-Quorum
    ax2.axhline(60.0, color="#666666", ls="--", lw=1.2, label="Tight Deadline (60 s)")
    ax2.axhline(120.0, color=PALETTE["red"], ls=":", lw=1.4, label="Standard Deadline (120 s)")
    ax2.axvspan(2.67, 3.3, color=PALETTE["red"], alpha=0.08)
    ax2.text(2.98, 68, "No Quorum\n(< 6/8 honest)", ha="center", va="center",
             fontsize=8.0, color=PALETTE["red"], fontweight="bold")
    ax2.set_xticks([0, 1, 2, 3], ["0 (0%)", "1 (12.5%)", "2 (25.0%)", "3 (37.5%)"])
    ax2.set_xlim(-0.3, 3.3)
    ax2.set_ylim(0, 138)
    ax2.set_xlabel("Silent Byzantine Authorities $f_a$ (of 8)")
    ax2.set_ylabel("Median Time-to-Quorum [s]")
    ax2.set_title("(b) Latency Penalty of Bad Relays", fontsize=10.5, fontweight="bold")
    _style_ax(ax2)
    ax2.legend(loc="upper left", frameon=True, edgecolor="black", facecolor="white", framealpha=0.95, fontsize=8.0)

    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L3c_byzantine_cliff_and_latency")
    plt.close(fig)
    write_csv(out_dir / "L3c_byzantine_cliff_and_latency.csv", csv_rows)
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
        (2, "Cond. 1 + 2: + Finite Capacity & Load (0.25 payments/s)", "#0072B2", "s", "--"),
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


def _certified_per_60s(row: dict[str, Any], *, deadline: bool = False) -> float:
    key = "certified_within_60s_per_60s" if deadline else "certified_per_60s"
    if row.get(key) is not None:
        return float(row[key])
    dur = float(row.get("traffic_duration_s") or 60.0)
    count_key = "n_certified_60s" if deadline else "n_confirmed"
    return float(row.get(count_key, 0)) * (60.0 / max(1.0, dur))


def _certified_pct(row: dict[str, Any], *, deadline: bool = False, fallback_offered: float = 60.0) -> float:
    count_key = "n_certified_60s" if deadline else "n_confirmed"
    created = float(row.get("n_created") or 0.0)
    if created > 0.0 and row.get(count_key) is not None:
        return 100.0 * float(row[count_key]) / created
    return 100.0 * _certified_per_60s(row, deadline=deadline) / max(1.0, fallback_offered)


def generate_l7_throughput_vs_nodes_and_tx(
    suite: dict[str, list[dict]], out_dir: Path, *, vs_nodes_only: bool = False
) -> dict[str, Any]:
    """L7: Deadline and run-end certification rate (%), each versus nodes and offered load."""
    fig, axes = plt.subplots(2, 2, figsize=(12.6, 8.0))
    csv_rows: list[dict[str, Any]] = []

    node_configs = [(4, 2), (10, 4), (20, 8), (30, 12), (40, 16)]
    node_totals = [c + a for c, a in node_configs]
    node_labels = [f"{c + a}\n({c}c+{a}a)" for c, a in node_configs]
    rate_defs = [
        (0.5, 30, "0.5/s", PALETTE["slate"], "v", ":"),
        (1.0, 60, "1/s", "#1B2A4A", "o", "-"),
        (2.0, 120, "2/s", "#0072B2", "s", "-"),
        (3.0, 180, "3/s", PALETTE["green"], "D", "--"),
        (5.0, 300, "5/s", "#D55E00", "^", "-."),
        (10.0, 600, "10/s", PALETTE["red"], "P", "-"),
    ]

    node_series = [
        ((4, 2), "6 nodes (4c+2a)", PALETTE["slate"], "v", ":"),
        ((10, 4), "14 nodes (10c+4a)", "#1B2A4A", "o", "--"),
        ((20, 8), "28 nodes (20c+8a)", "#0072B2", "s", "-"),
        ((30, 12), "42 nodes (30c+12a)", PALETTE["green"], "D", "-."),
        ((40, 16), "56 nodes (40c+16a)", "#D55E00", "^", "-"),
    ]
    tx_ticks = [tx60 for _, tx60, _, _, _, _ in rate_defs]

    def _plot_vs_nodes(ax, *, deadline: bool, metric_label: str, seed_offset: int, record_csv: bool) -> None:
        max_y = 0.0
        for r_idx, (rate, tx60, lbl, col, mk, ls) in enumerate(rate_defs):
            xs, ys, ylo, yhi = [], [], [], []
            for n_i, (nc, na) in enumerate(node_configs):
                rows = suite.get(f"t_scale_{nc}c_{na}a_r{int(round(rate * 10)):03d}", [])
                if not rows:
                    continue
                pct_vals = [_certified_pct(r, deadline=deadline, fallback_offered=tx60) for r in rows]
                m, lo, hi = _mean_ci(pct_vals, seed=seed_offset + r_idx * 10 + n_i)
                xs.append(n_i); ys.append(m); ylo.append(lo); yhi.append(hi)
                max_y = max(max_y, m + hi)
                if record_csv:
                    cnt_m, _, _ = _mean_ci(
                        [_certified_per_60s(r, deadline=deadline) for r in rows],
                        seed=seed_offset + r_idx * 10 + n_i,
                    )
                    csv_rows.append({
                        "panel": "vs_nodes", "outcome": "deadline_60s" if deadline else "run_end",
                        "series": lbl, "nodes": nc + na, "clients": nc, "authorities": na,
                        "offered_tx_60s": tx60, "n_seeds": len(rows),
                        "confirmed_per_60s": round(cnt_m, 2),
                        "certified_per_60s": round(cnt_m, 2),
                        "certified_pct": round(m, 2),
                    })
            if xs:
                ax.errorbar(xs, ys, yerr=[ylo, yhi], color=col, marker=mk, ls=ls,
                            lw=1.8, ms=6, capsize=3, label=lbl)
        ax.set_xticks(range(len(node_configs)), node_labels)
        ax.set_xlim(-0.3, len(node_configs) - 0.7)
        ax.set_ylim(-2, 103)
        ax.set_yticks([0, 20, 40, 60, 80, 100])
        ax.set_xlabel("Network Size $N$ (Clients + Authorities)")
        ax.set_ylabel(f"{metric_label} (%)")
        _style_ax(ax)
        ax.legend(loc="upper right", frameon=True, edgecolor="black", facecolor="white",
                  framealpha=0.95, fontsize=7.8, ncol=2)

    def _plot_vs_offered(ax, *, deadline: bool, metric_label: str, seed_offset: int, record_csv: bool) -> None:
        max_y = 0.0
        for n_i, ((nc, na), lbl, col, mk, ls) in enumerate(node_series):
            xs, ys, ylo, yhi = [], [], [], []
            for r_i, (rate, tx60, _, _, _, _) in enumerate(rate_defs):
                rows = suite.get(f"t_scale_{nc}c_{na}a_r{int(round(rate * 10)):03d}", [])
                if not rows:
                    continue
                pct_vals = [_certified_pct(r, deadline=deadline, fallback_offered=tx60) for r in rows]
                m, lo, hi = _mean_ci(pct_vals, seed=seed_offset + n_i * 10 + r_i)
                xs.append(r_i); ys.append(m); ylo.append(lo); yhi.append(hi)
                max_y = max(max_y, m + hi)
                if record_csv:
                    cnt_m, _, _ = _mean_ci(
                        [_certified_per_60s(r, deadline=deadline) for r in rows],
                        seed=seed_offset + n_i * 10 + r_i,
                    )
                    csv_rows.append({
                        "panel": "vs_offered_tx", "outcome": "deadline_60s" if deadline else "run_end",
                        "series": lbl, "nodes": nc + na, "clients": nc, "authorities": na,
                        "offered_tx_60s": tx60, "n_seeds": len(rows),
                        "confirmed_per_60s": round(cnt_m, 2),
                        "certified_per_60s": round(cnt_m, 2),
                        "certified_pct": round(m, 2),
                    })
            if xs:
                ax.errorbar(xs, ys, yerr=[ylo, yhi], color=col, marker=mk, ls=ls,
                            lw=1.8, ms=6, capsize=3, label=lbl)
        ax.set_xticks(range(len(tx_ticks)), [str(t) for t in tx_ticks])
        ax.set_xlim(-0.3, len(tx_ticks) - 0.7)
        ax.set_ylim(-2, 103)
        ax.set_yticks([0, 20, 40, 60, 80, 100])
        ax.set_xlabel("Offered Transactions per 60 s Window")
        ax.set_ylabel(f"{metric_label} (%)")
        _style_ax(ax)
        ax.legend(loc="upper right", frameon=True, edgecolor="black", facecolor="white",
                  framealpha=0.95, fontsize=8.0)

    for metric_idx, (deadline, metric_label) in enumerate(
        ((True, "Confirmed within 60 s of creation"), (False, "Confirmed by run end"))
    ):
        ax1, ax2 = axes[metric_idx]
        _plot_vs_nodes(ax1, deadline=deadline, metric_label=metric_label,
                       seed_offset=900 + metric_idx * 100, record_csv=True)
        _plot_vs_offered(ax2, deadline=deadline, metric_label=metric_label,
                         seed_offset=960 + metric_idx * 100, record_csv=True)

    fig.tight_layout()
    paths: list[str] = []
    if not vs_nodes_only:
        paths.extend(save_pub_fig(fig, out_dir, "L7_throughput_vs_nodes_and_tx"))
    plt.close(fig)

    standalone_specs = (
        ("L7a_deadline60s_vs_nodes", _plot_vs_nodes, True, "Certified payment", 900),
    ) if vs_nodes_only else (
        ("L7a_deadline60s_vs_nodes", _plot_vs_nodes, True, "Certified payment", 900),
        ("L7b_deadline60s_vs_offered_tx", _plot_vs_offered, True, "Certified payment", 960),
        ("L7c_run_end_vs_nodes", _plot_vs_nodes, False, "Confirmed by run end", 1000),
        ("L7d_run_end_vs_offered_tx", _plot_vs_offered, False, "Confirmed by run end", 1060),
    )
    for stem, plot_fn, deadline, metric_label, seed_off in standalone_specs:
        sfig, sax = plt.subplots(1, 1, figsize=(6.8, 4.4))
        plot_fn(sax, deadline=deadline, metric_label=metric_label,
                seed_offset=seed_off, record_csv=False)
        sfig.tight_layout()
        paths.extend(save_pub_fig(sfig, out_dir, stem))
        plt.close(sfig)
    write_csv(out_dir / "L7_throughput_vs_nodes_and_tx.csv", csv_rows)
    diagnostic_rows: list[dict[str, Any]] = []
    for nc, na in node_configs:
        for rate, tx60, *_ in rate_defs:
            runs = suite.get(f"t_scale_{nc}c_{na}a_r{int(round(rate * 10)):03d}", [])
            if not runs:
                continue
            def available_mean(key: str) -> float | None:
                values = [float(r[key]) for r in runs if r.get(key) is not None]
                return round(statistics.mean(values), 2) if values else None

            cert_60s = available_mean("n_certified_60s")
            cert_end = available_mean("n_confirmed")
            buf_drops = available_mean("capacity_drops_total")
            ttl_drops = available_mean("dtn_bundle_ttl_or_dup_drops")
            payload_drops = (
                round((buf_drops or 0.0) + (ttl_drops or 0.0), 2)
                if (buf_drops is not None or ttl_drops is not None)
                else None
            )

            diagnostic_rows.append({
                "nodes": nc + na, "clients": nc, "authorities": na,
                "offered_tx_60s": tx60, "n_seeds": len(runs),
                "confirmed_deadline_60s": cert_60s,
                "confirmed_deadline_60s_pct": round(100.0 * cert_60s / tx60, 1) if cert_60s is not None else None,
                "confirmed_run_end": cert_end,
                "confirmed_run_end_pct": round(100.0 * cert_end / tx60, 1) if cert_end is not None else None,
                "avg_roundtrip_hops": available_mean("avg_roundtrip_hops"),
                "to_deliveries": available_mean("n_to_deliveries"),
                "sto_deliveries": available_mean("n_sto_deliveries"),
                "mac_unicast_tx_frames": available_mean("mac_unicast_tx_frames"),
                "mac_retries": available_mean("mac_unicast_tx_retries"),
                "mac_drops": available_mean("mac_total_drops"),
                "payload_drops": payload_drops,
                "buffer_drops": buf_drops,
                "ttl_dup_drops": ttl_drops,
                "dtn_exchanges_ok": available_mean("dtn_exchanges_ok"),
                "dtn_exchanges_failed": available_mean("dtn_exchanges_failed"),
                "connect_p95_ms": available_mean("connect_duration_ms_p95"),
                "exchange_p95_ms": available_mean("exchange_duration_ms_p95"),
                "host_load1_mean": available_mean("host_load1_mean"),
                "host_cpu_utilization_mean_pct": available_mean("host_cpu_utilization_mean_pct"),
            })
    write_csv(out_dir / "Campaign_T_deadline_run_end_diagnostics.csv", diagnostic_rows)
    def cell(value: float | int | None) -> str:
        return "—" if value is None else f"{value:g}"

    table = [
        "# Campaign T: Certified Payments, Hops, MAC & Payload Drops Summary",
        "",
        "Values are means across available seeds. Certified ≤60 s is relative to each payment's creation. "
        "MAC payloads = `mac_unicast_tx_frames`; Payload drops = `capacity_drops_total + dtn_bundle_ttl_or_dup_drops`. "
        "TO/STO are delivery event counts and may include repeats. Missing observations are shown as —.",
        "",
        "| Nodes (c+a) | Tx | Cert ≤60 s (%) | Run end (%) | Avg Hops | MAC Payloads | MAC Retries | MAC Drops | Payload Drops | Exch OK / Fail | TO / STO | Connect p95 ms | Exchange p95 ms | Host CPU % |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in diagnostic_rows:
        c60 = f"{cell(row['confirmed_deadline_60s'])} ({cell(row['confirmed_deadline_60s_pct'])}%)" if row["confirmed_deadline_60s"] is not None else "—"
        cend = f"{cell(row['confirmed_run_end'])} ({cell(row['confirmed_run_end_pct'])}%)" if row["confirmed_run_end"] is not None else "—"
        exch_pair = f"{cell(row['dtn_exchanges_ok'])} / {cell(row['dtn_exchanges_failed'])}"
        tosto_pair = f"{cell(row['to_deliveries'])} / {cell(row['sto_deliveries'])}"
        fields = [
            f"{row['nodes']} ({row['clients']}c+{row['authorities']}a)",
            str(row["offered_tx_60s"]),
            c60,
            cend,
            cell(row["avg_roundtrip_hops"]),
            cell(row["mac_unicast_tx_frames"]),
            cell(row["mac_retries"]),
            cell(row["mac_drops"]),
            cell(row["payload_drops"]),
            exch_pair,
            tosto_pair,
            cell(row["connect_p95_ms"]),
            cell(row["exchange_p95_ms"]),
            cell(row["host_cpu_utilization_mean_pct"]),
        ]
        table.append("| " + " | ".join(fields) + " |")
    (out_dir / "Campaign_T_deadline_run_end_diagnostics.md").write_text("\n".join(table) + "\n", encoding="utf-8")
    return {"files": paths, "points": len(csv_rows)}


def _extract_case_hops(rows: list[dict[str, Any]]) -> tuple[float | None, float | None, float | None]:
    to_vals = [float(r["avg_hops_to_auth"]) for r in rows if r.get("avg_hops_to_auth") is not None]
    back_vals = [float(r["avg_hops_back"]) for r in rows if r.get("avg_hops_back") is not None]
    rt_vals = [float(r["avg_roundtrip_hops"]) for r in rows if r.get("avg_roundtrip_hops") is not None]
    if not to_vals and not back_vals:
        for r in rows:
            rdir = Path(r.get("run_dir", ""))
            pfile = rdir / "traces/payments.jsonl"
            if not pfile.is_file():
                continue
            h_to, h_back = [], []
            for line in pfile.read_text(errors="replace").splitlines():
                if "hops" not in line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                hops = ev.get("hops")
                if not isinstance(hops, list) or not hops:
                    continue
                links = max(0, len(hops) - 1)
                if ev.get("event") == "transfer_order_delivered_to_authority":
                    h_to.append(links)
                elif ev.get("event") == "signed_transfer_order_delivered_to_collector" and ev.get("accepted_by_collector") is True:
                    h_back.append(links)
            if h_to:
                to_vals.append(statistics.mean(h_to))
            if h_back:
                back_vals.append(statistics.mean(h_back))
            if h_to and h_back:
                rt_vals.append(statistics.mean(h_to) + statistics.mean(h_back))
    m_to = statistics.mean(to_vals) if to_vals else None
    m_back = statistics.mean(back_vals) if back_vals else None
    m_rt = statistics.mean(rt_vals) if rt_vals else ((m_to + m_back) if (m_to is not None and m_back is not None) else None)
    return m_to, m_back, m_rt


def generate_l8_roundtrip_hops(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """L8: Average Round-Trip Hops (Hops to Authority + Hops Back) across Network Scale."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.6, 4.4))
    csv_rows: list[dict[str, Any]] = []

    node_configs = [(4, 2), (10, 4), (20, 8), (30, 12), (40, 16)]
    node_labels = [f"{c + a}\n({c}c+{a}a)" for c, a in node_configs]

    # Panel (a): Hops vs. Total Nodes at 1 tx/s (r010) + total round-trip at 3 tx/s (r030)
    max_y1 = 0.0
    for rcode, rlbl, draw_parts in (
        ("010", "1 tx/s (60 tx/60s)", True),
        ("030", "3 tx/s (180 tx/60s)", False),
    ):
        xs, y_to, y_back, y_rt = [], [], [], []
        for idx, (nc, na) in enumerate(node_configs):
            rows = suite.get(f"t_scale_{nc}c_{na}a_r{rcode}", [])
            if not rows:
                continue
            m_to, m_back, m_rt = _extract_case_hops(rows)
            if m_rt is None or m_to is None or m_back is None:
                continue
            xs.append(idx)
            y_to.append(m_to)
            y_back.append(m_back)
            y_rt.append(m_rt)
            max_y1 = max(max_y1, m_rt)
            csv_rows.append({
                "panel": "vs_nodes",
                "rate_label": rlbl,
                "nodes": nc + na,
                "hops_to_auth": round(m_to, 3),
                "hops_back": round(m_back, 3),
                "roundtrip_hops": round(m_rt, 3),
                "n_seeds": len(rows),
            })
        if xs:
            if draw_parts:
                ax1.plot(xs, y_rt, color="#1B2A4A", marker="o", ls="-", lw=2.1, ms=6.5,
                         label=f"Round-Trip Hops ({rlbl})")
                ax1.plot(xs, y_to, color="#0072B2", marker="s", ls="--", lw=1.8, ms=5.8,
                         label=r"Forward Hops $\to$ Auth (1 tx/s)")
                ax1.plot(xs, y_back, color=PALETTE["green"], marker="D", ls="-.", lw=1.8, ms=5.8,
                         label="Return Hops Back (1 tx/s)")
            else:
                ax1.plot(xs, y_rt, color="#D55E00", marker="^", ls=":", lw=1.9, ms=6.2,
                         label=f"Round-Trip Hops ({rlbl})")

    ax1.set_xticks(range(len(node_configs)), node_labels)
    ax1.set_xlim(-0.3, len(node_configs) - 0.7)
    ax1.set_ylim(0, max_y1 * 1.32 if max_y1 > 0 else None)
    ax1.set_xlabel("Network Size $N$ (Clients + Authorities)")
    ax1.set_ylabel("Average Hop Count [hops]")
    _style_ax(ax1)
    ax1.legend(loc="upper left", frameon=True, edgecolor="black", facecolor="white",
               framealpha=0.95, fontsize=8.3)

    # Panel (b): Round-trip hops across Authority Committee Size N_a (s_authscale_20c_*a),
    # or fallback to Round-Trip Hops vs. Offered Load from Campaign T when Campaign S isn't run yet.
    auth_counts = [4, 8, 12, 16]
    xs, y_to, y_back, y_rt = [], [], [], []
    max_y2 = 0.0
    for idx, na in enumerate(auth_counts):
        rows = suite.get(f"s_authscale_20c_{na}a", [])
        if not rows:
            continue
        m_to, m_back, m_rt = _extract_case_hops(rows)
        if m_rt is None or m_to is None or m_back is None:
            continue
        xs.append(idx)
        y_to.append(m_to)
        y_back.append(m_back)
        y_rt.append(m_rt)
        max_y2 = max(max_y2, m_rt)
        csv_rows.append({
            "panel": "vs_authorities",
            "authorities": na,
            "nodes": 20 + na,
            "hops_to_auth": round(m_to, 3),
            "hops_back": round(m_back, 3),
            "roundtrip_hops": round(m_rt, 3),
            "n_seeds": len(rows),
        })
    if xs:
        ax2.plot(xs, y_rt, color="#1B2A4A", marker="o", ls="-", lw=2.1, ms=6.5,
                 label="Total Round-Trip Hops")
        ax2.plot(xs, y_to, color="#0072B2", marker="s", ls="--", lw=1.8, ms=5.8,
                 label=r"Forward Hops $\to$ Auth")
        ax2.plot(xs, y_back, color=PALETTE["green"], marker="D", ls="-.", lw=1.8, ms=5.8,
                 label="Return Hops Back")
        ax2.set_xticks(range(len(auth_counts)), [str(a) for a in auth_counts])
        ax2.set_xlim(-0.3, len(auth_counts) - 0.7)
        ax2.set_xlabel("Authority Committee Size $N_a$ ($N_c = 20$)")
    else:
        load_defs = [("005", 30), ("010", 60), ("020", 120), ("030", 180), ("050", 300), ("100", 600)]
        for (nc, na, lbl, col, mk, ls) in (
            (10, 4, "14 nodes (10c+4a)", "#1B2A4A", "o", "--"),
            (20, 8, "28 nodes (20c+8a)", "#0072B2", "s", "-"),
            (30, 12, "42 nodes (30c+12a)", PALETTE["green"], "D", "-."),
        ):
            l_xs, l_rt = [], []
            for r_i, (rcode, tx60) in enumerate(load_defs):
                rows = suite.get(f"t_scale_{nc}c_{na}a_r{rcode}", [])
                if not rows:
                    continue
                _, _, m_rt = _extract_case_hops(rows)
                if m_rt is None:
                    continue
                l_xs.append(r_i)
                l_rt.append(m_rt)
                max_y2 = max(max_y2, m_rt)
                csv_rows.append({
                    "panel": "vs_offered_load",
                    "nodes": nc + na,
                    "offered_tx_60s": tx60,
                    "roundtrip_hops": round(m_rt, 3),
                    "n_seeds": len(rows),
                })
            if l_xs:
                ax2.plot(l_xs, l_rt, color=col, marker=mk, ls=ls, lw=1.9, ms=6.0,
                         label=f"Round-Trip Hops: {lbl}")
        ax2.set_xticks(range(len(load_defs)), [str(tx60) for _, tx60 in load_defs])
        ax2.set_xlim(-0.3, len(load_defs) - 0.7)
        ax2.set_xlabel("Offered Transactions per 60 s Window")

    ax2.set_ylim(0, max_y2 * 1.32 if max_y2 > 0 else None)
    ax2.set_ylabel("Average Hop Count [hops]")
    _style_ax(ax2)
    ax2.legend(loc="upper left", frameon=True, edgecolor="black", facecolor="white",
               framealpha=0.95, fontsize=8.4)

    fig.tight_layout()
    paths = save_pub_fig(fig, out_dir, "L8_roundtrip_hops_scaling")
    plt.close(fig)
    write_csv(out_dir / "L8_roundtrip_hops_scaling.csv", csv_rows)
    return {"files": paths, "points": len(csv_rows)}


DROP_TABLE_SCENARIOS: list[tuple[str, str]] = [
    ("m_static_compact", r"Static Grid ($28$\,n)"),
    ("m_medium", r"Medium Mob.\ ($3\text{--}5$\,m/s)"),
    ("m_high", r"High Mob.\ ($8\text{--}12$\,m/s)"),
    ("c_store_8_medium", r"Small Buffer ($8$ bdl.)"),
    ("c_bw_1_medium", r"Tight Contact ($1$ bdl.)"),
    ("t_dens_24c_8a_r050", r"High Load ($300$\,tx/60s)"),
    ("t_dens_40c_16a_r020", r"Dense Scale ($56$\,n, $120$\,tx)"),
    ("b_relay_top_6", r"Byz.\ Relays ($6$ top)"),
    ("x_medium_tightcap_flood2", r"Flood + Tight Cap."),
]


def _mean_field(rows: list[dict[str, Any]], key: str) -> float:
    vals = [float(r.get(key, 0.0) or 0.0) for r in rows]
    return statistics.mean(vals) if vals else 0.0


def _campaign_t_extract_hops(row: dict[str, Any]) -> float | None:
    if row.get("avg_roundtrip_hops") is not None:
        return float(row["avg_roundtrip_hops"])
    _, _, m_rt = _extract_case_hops([row])
    return m_rt


def _campaign_t_payload_drops(row: dict[str, Any]) -> float | None:
    buf = row.get("capacity_drops_total")
    ttl = row.get("dtn_bundle_ttl_or_dup_drops")
    if buf is None and ttl is None:
        return None
    return float(buf or 0) + float(ttl or 0)


def _campaign_t_mac_drops(row: dict[str, Any]) -> float | None:
    if row.get("mac_total_drops") is None:
        return None
    return float(row["mac_total_drops"])


def _wmd_stat_from_row(row: dict[str, Any], row_key: str, wmd_key: str) -> float | None:
    if row.get(row_key) is not None:
        return float(row[row_key])
    rdir = row.get("run_dir")
    if not rdir:
        return None
    gz_path = Path(str(rdir)) / "wmediumd_stats.json.gz"
    if not gz_path.is_file():
        return None
    try:
        with gzip.open(gz_path, "rt", encoding="utf-8") as stream:
            data = json.load(stream)
        if wmd_key in data:
            return float(data[wmd_key])
    except (OSError, ValueError):
        return None
    return None


def generate_campaign_t_density_figures(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """Generate Campaign T node-density PNGs (for A=8, 16, 24) and full diagnostics table."""
    auth_sizes = (8, 16, 24)
    base_client_counts = (8, 16, 24, 32, 40)
    extended_clients_by_auth = {
        8: (8, 16, 24, 32, 40, 48, 56),
        16: (8, 16, 24, 32, 40, 48),
        24: (8, 16, 24, 32, 40),
    }

    def _clients_for_auth(na_val: int) -> tuple[int, ...]:
        extra = [
            nc for nc in extended_clients_by_auth.get(na_val, base_client_counts)
            if nc not in base_client_counts and any(
                suite.get(f"t_dens_{nc}c_{na_val}a_r{int(round(r * 10)):03d}")
                for r, _, _, _, _, _ in rate_defs
            )
        ]
        return base_client_counts + tuple(extra)
    area_10k_m2 = (200.0 * 160.0) / 10000.0  # 3.2 (10^4 m^2)
    rate_defs = [
        (0.5, 30, "0.5/s", PALETTE["slate"], "v", ":"),
        (1.0, 60, "1/s", "#1B2A4A", "o", "-"),
        (2.0, 120, "2/s", "#0072B2", "s", "-"),
        (5.0, 300, "5/s", "#D55E00", "^", "-."),
    ]

    def _cert_pct(row: dict[str, Any]) -> float | None:
        nc = row.get("n_created")
        c60 = row.get("n_certified_60s")
        if nc and c60 is not None:
            return 100.0 * float(c60) / float(nc)
        return None

    metric_specs = [
        ("certified_vs_density", "Certified payment (%)", _cert_pct, "upper right", True, 2100),
        ("avg_hops_vs_density", "Average Round-Trip Hops [hops]", _campaign_t_extract_hops, "upper right", False, 2200),
        ("mac_drops_vs_density", "MAC Packet Drops", _campaign_t_mac_drops, "upper left", False, 2300),
        ("payload_drops_vs_density", "Payload drops", _campaign_t_payload_drops, "upper left", False, 2400),
    ]

    files: list[str] = []
    plot_rows: list[dict[str, Any]] = []

    for na in auth_sizes:
        client_counts = _clients_for_auth(na)
        has_auth = any(
            suite.get(f"t_dens_{nc}c_{na}a_r{int(round(rate * 10)):03d}")
            for nc in client_counts
            for rate, _, _, _, _, _ in rate_defs
        )
        if not has_auth:
            continue
        x_labels = [f"{(nc + na) / area_10k_m2:.1f}\n({nc}c+{na}a)" for nc in client_counts]
        for stem_suffix, ylabel, val_fn, legend_loc, is_pct, seed_base in metric_specs:
            stem = f"T_A{na}_{stem_suffix}"
            fig, ax = plt.subplots(1, 1, figsize=(6.8, 4.4))
            max_y = 0.0
            for r_idx, (rate, tx60, lbl, col, mk, ls) in enumerate(rate_defs):
                xs, ys, ylo, yhi = [], [], [], []
                for c_idx, nc in enumerate(client_counts):
                    rows = suite.get(f"t_dens_{nc}c_{na}a_r{int(round(rate * 10)):03d}", [])
                    vals = [v for r in rows if (v := val_fn(r)) is not None]
                    if not vals:
                        continue
                    m, lo, hi = _mean_ci(vals, seed=seed_base + na * 100 + r_idx * 10 + c_idx)
                    if is_pct:
                        lo = min(lo, m)
                        hi = min(hi, max(0.0, 100.0 - m))
                    xs.append(c_idx); ys.append(m); ylo.append(lo); yhi.append(hi)
                    max_y = max(max_y, m + hi)
                    plot_rows.append({
                        "figure": stem,
                        "authorities": na,
                        "clients": nc,
                        "nodes": nc + na,
                        "density_per_10k_m2": round((nc + na) / area_10k_m2, 2),
                        "series": lbl,
                        "offered_tx_60s": tx60,
                        "mean": round(m, 3),
                        "n_seeds": len(vals),
                    })
                if xs:
                    ax.errorbar(xs, ys, yerr=[ylo, yhi], color=col, marker=mk, ls=ls,
                                lw=1.8, ms=6, capsize=3, label=lbl)
            ax.set_xticks(range(len(client_counts)), x_labels)
            ax.set_xlim(-0.3, len(client_counts) - 0.7)
            ax.set_ylim(0, 105 if is_pct else (max_y * 1.28 if max_y > 0 else 1.0))
            ax.set_xlabel(r"Node Density [nodes / $10^4\ \mathrm{m}^2$] ($A=" + f"{na}" + r"$, $200\times 160\ \mathrm{m}$)")
            ax.set_ylabel(ylabel)
            _style_ax(ax)
            ax.legend(loc=legend_loc, frameon=True, edgecolor="black", facecolor="white",
                      framealpha=0.95, fontsize=8.5, ncol=2)
            fig.tight_layout()
            files.extend(save_pub_fig(fig, out_dir, stem))
            plt.close(fig)

    write_csv(out_dir / "Campaign_T_density_plots.csv", plot_rows)

    diag_rows: list[dict[str, Any]] = []
    for na in auth_sizes:
        for nc in _clients_for_auth(na):
            for rate, tx60, lbl, _, _, _ in rate_defs:
                runs = suite.get(f"t_dens_{nc}c_{na}a_r{int(round(rate * 10)):03d}", [])
                if not runs:
                    continue

                def mean_opt(vals: list[float], ndigits: int = 2) -> float | None:
                    return round(statistics.mean(vals), ndigits) if vals else None

                def key_mean(k: str, ndigits: int = 1) -> float | None:
                    return mean_opt([float(r[k]) for r in runs if r.get(k) is not None], ndigits)

                c60 = key_mean("n_certified_60s", 1)
                cend = key_mean("n_confirmed", 1)
                c60_pct = mean_opt([100.0 * float(r["n_certified_60s"]) / float(r["n_created"])
                                    for r in runs if r.get("n_created") and r.get("n_certified_60s") is not None], 1)
                cend_pct = mean_opt([100.0 * float(r["n_confirmed"]) / float(r["n_created"])
                                     for r in runs if r.get("n_created") and r.get("n_confirmed") is not None], 1)
                to_del = key_mean("n_to_deliveries", 1)
                sto_del = key_mean("n_sto_deliveries", 1)
                to_pct = mean_opt([100.0 * float(r["n_to_deliveries"]) / (float(r["n_created"]) * na)
                                   for r in runs if r.get("n_created") and r.get("n_to_deliveries") is not None], 1)
                sto_pct = mean_opt([100.0 * float(r["n_sto_deliveries"]) / (float(r["n_created"]) * na)
                                    for r in runs if r.get("n_created") and r.get("n_sto_deliveries") is not None], 1)
                rt_hops = mean_opt([h for r in runs if (h := _campaign_t_extract_hops(r)) is not None], 2)
                ex_ok = key_mean("dtn_exchanges_ok", 1)
                ex_fail = key_mean("dtn_exchanges_failed", 1)
                mac_tx = key_mean("mac_unicast_tx_frames", 1)
                mac_noack = key_mean("mac_unicast_tx_failed", 1)
                mac_noack_pct = mean_opt([
                    100.0 * float(r["mac_unicast_tx_failed"]) / float(r["mac_unicast_tx_frames"])
                    for r in runs if r.get("mac_unicast_tx_frames") and r.get("mac_unicast_tx_failed") is not None
                ], 1)
                mac_ret = key_mean("mac_unicast_tx_retries", 1)
                mac_ret_ratio = mean_opt([
                    float(r["mac_unicast_tx_retries"]) / float(r["mac_unicast_tx_frames"])
                    for r in runs if r.get("mac_unicast_tx_frames") and r.get("mac_unicast_tx_retries") is not None
                ], 2)
                interf_drops = key_mean("mac_rx_interference_drops", 1)
                ht_overlaps = mean_opt([
                    v for r in runs
                    if (v := _wmd_stat_from_row(r, "mac_hidden_terminal_overlaps", "hidden_terminal_overlaps")) is not None
                ], 1)
                mac_drops = key_mean("mac_total_drops", 1)
                payload_drops = mean_opt([v for r in runs if (v := _campaign_t_payload_drops(r)) is not None], 1)

                diag_rows.append({
                    "authorities": na,
                    "clients": nc,
                    "nodes": nc + na,
                    "density_per_10k_m2": round((nc + na) / area_10k_m2, 2),
                    "rate_label": lbl,
                    "offered_tx_60s": tx60,
                    "n_seeds": len(runs),
                    "certified_60s": c60,
                    "certified_60s_pct": c60_pct,
                    "certified_run_end": cend,
                    "certified_run_end_pct": cend_pct,
                    "to_deliveries": to_del,
                    "to_delivery_pct": to_pct,
                    "sto_deliveries": sto_del,
                    "sto_delivery_pct": sto_pct,
                    "avg_roundtrip_hops": rt_hops,
                    "dtn_exchanges_ok": ex_ok,
                    "dtn_exchanges_failed": ex_fail,
                    "mac_unicast_tx_frames": mac_tx,
                    "mac_unicast_tx_failed": mac_noack,
                    "mac_noack_pct": mac_noack_pct,
                    "mac_retries": mac_ret,
                    "mac_retry_ratio": mac_ret_ratio,
                    "mac_rx_interference_drops": interf_drops,
                    "mac_hidden_terminal_overlaps": ht_overlaps,
                    "mac_total_drops": mac_drops,
                    "payload_drops": payload_drops,
                })

    write_csv(out_dir / "Campaign_T_density_diagnostics.csv", diag_rows)

    def cell(v: float | int | None) -> str:
        return "—" if v is None else f"{v:g}"

    md = [
        "# Campaign T: Fixed-Area (200x160 m) Node-Density & Collision Diagnostics (Epidemic)",
        "",
        "Values are means across available seeds. Collision metrics from `wmediumd`: "
        "`MAC Retries (Ret/TX)` = extra unicast retries (and retries per unicast TX); "
        "`Interf. Drops` = `rx_dropped_interference`; `HT Overlaps` = `hidden_terminal_overlaps`.",
        "",
        "| Auth (A) | Nodes (c+a) | Density (n/10⁴m²) | Tx (60s) | Cert ≤60s (%) | Run-End (%) | TO Deliv. (%) | STO Deliv. (%) | Avg RT Hops | Exch OK / Fail | MAC Unicast TX | MAC No-ACK (%) | MAC Retries (Ret/TX) | Interf. Drops | HT Overlaps | MAC Total Drops | Payload Drops |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in diag_rows:
        c60_s = f"{cell(row['certified_60s'])} ({cell(row['certified_60s_pct'])}%)" if row["certified_60s"] is not None else "—"
        cend_s = f"{cell(row['certified_run_end'])} ({cell(row['certified_run_end_pct'])}%)" if row["certified_run_end"] is not None else "—"
        to_s = f"{cell(row['to_deliveries'])} ({cell(row['to_delivery_pct'])}%)" if row["to_deliveries"] is not None else "—"
        sto_s = f"{cell(row['sto_deliveries'])} ({cell(row['sto_delivery_pct'])}%)" if row["sto_deliveries"] is not None else "—"
        exch_s = f"{cell(row['dtn_exchanges_ok'])} / {cell(row['dtn_exchanges_failed'])}"
        noack_s = f"{cell(row['mac_unicast_tx_failed'])} ({cell(row['mac_noack_pct'])}%)" if row["mac_unicast_tx_failed"] is not None else "—"
        ret_s = f"{cell(row['mac_retries'])} ({cell(row['mac_retry_ratio'])})" if row["mac_retries"] is not None else "—"
        md.append(
            "| "
            + " | ".join([
                str(row["authorities"]),
                f"{row['nodes']} ({row['clients']}c+{row['authorities']}a)",
                cell(row["density_per_10k_m2"]),
                str(row["offered_tx_60s"]),
                c60_s,
                cend_s,
                to_s,
                sto_s,
                cell(row["avg_roundtrip_hops"]),
                exch_s,
                cell(row["mac_unicast_tx_frames"]),
                noack_s,
                ret_s,
                cell(row["mac_rx_interference_drops"]),
                cell(row["mac_hidden_terminal_overlaps"]),
                cell(row["mac_total_drops"]),
                cell(row["payload_drops"]),
            ])
            + " |"
        )
    (out_dir / "Campaign_T_density_diagnostics.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return {"files": files, "points": len(plot_rows), "table_rows": len(diag_rows)}


def generate_campaign_t_hops_and_drops(
    suite: dict[str, list[dict]], out_dir: Path, *, vs_nodes_only: bool = False
) -> dict[str, Any]:
    """Standalone Campaign T figures for avg hop count, MAC drops, and DTN payload drops."""
    node_configs = [(4, 2), (10, 4), (20, 8), (30, 12), (40, 16)]
    node_labels = [f"{c + a}\n({c}c+{a}a)" for c, a in node_configs]
    rate_defs = [
        (0.5, 30, "0.5/s", PALETTE["slate"], "v", ":"),
        (1.0, 60, "1/s", "#1B2A4A", "o", "-"),
        (2.0, 120, "2/s", "#0072B2", "s", "-"),
        (3.0, 180, "3/s", PALETTE["green"], "D", "--"),
        (5.0, 300, "5/s", "#D55E00", "^", "-."),
        (10.0, 600, "10/s", PALETTE["red"], "P", "-"),
    ]
    node_series = [
        ((4, 2), "6 nodes (4c+2a)", PALETTE["slate"], "v", ":"),
        ((10, 4), "14 nodes (10c+4a)", "#1B2A4A", "o", "--"),
        ((20, 8), "28 nodes (20c+8a)", "#0072B2", "s", "-"),
        ((30, 12), "42 nodes (30c+12a)", PALETTE["green"], "D", "-."),
        ((40, 16), "56 nodes (40c+16a)", "#D55E00", "^", "-"),
    ]
    tx_ticks = [tx60 for _, tx60, _, _, _, _ in rate_defs]

    specs = [
        ("L8a_avg_hops_vs_nodes", "L8b_avg_hops_vs_offered_tx",
         "Average Round-Trip Hops [hops]", _campaign_t_extract_hops, "upper right", 1.32, 1200),
        ("L9a_mac_drops_vs_nodes", "L9b_mac_drops_vs_offered_tx",
         "MAC Packet Drops", _campaign_t_mac_drops, "upper left", 1.28, 1300),
        ("L9c_payload_drops_vs_nodes", "L9d_payload_drops_vs_offered_tx",
         "Payload drops", _campaign_t_payload_drops, "upper left", 1.28, 1400),
    ]

    all_files: list[str] = []
    csv_rows: list[dict[str, Any]] = []

    for nodes_stem, tx_stem, ylabel, val_fn, legend_loc, y_pad, seed_base in specs:
        # 1) vs Network Size N
        fig, ax = plt.subplots(1, 1, figsize=(6.8, 4.4))
        max_y = 0.0
        for r_idx, (rate, tx60, lbl, col, mk, ls) in enumerate(rate_defs):
            xs, ys, ylo, yhi = [], [], [], []
            for n_i, (nc, na) in enumerate(node_configs):
                rows = suite.get(f"t_scale_{nc}c_{na}a_r{int(round(rate * 10)):03d}", [])
                vals = [v for r in rows if (v := val_fn(r)) is not None]
                if not vals:
                    continue
                m, lo, hi = _mean_ci(vals, seed=seed_base + r_idx * 10 + n_i)
                xs.append(n_i); ys.append(m); ylo.append(lo); yhi.append(hi)
                max_y = max(max_y, m + hi)
                csv_rows.append({
                    "figure": nodes_stem, "series": lbl, "nodes": nc + na,
                    "offered_tx_60s": tx60, "mean": round(m, 3), "n_seeds": len(vals),
                })
            if xs:
                ax.errorbar(xs, ys, yerr=[ylo, yhi], color=col, marker=mk, ls=ls,
                            lw=1.8, ms=6, capsize=3, label=lbl)
        ax.set_xticks(range(len(node_configs)), node_labels)
        ax.set_xlim(-0.3, len(node_configs) - 0.7)
        ax.set_ylim(0, max_y * y_pad if max_y > 0 else 1.0)
        ax.set_xlabel("Network Size $N$ (Clients + Authorities)")
        ax.set_ylabel(ylabel)
        _style_ax(ax)
        ax.legend(loc=legend_loc, frameon=True, edgecolor="black", facecolor="white",
                  framealpha=0.95, fontsize=7.8, ncol=2)
        fig.tight_layout()
        all_files.extend(save_pub_fig(fig, out_dir, nodes_stem))
        plt.close(fig)

        # 2) vs Offered Transactions
        if vs_nodes_only:
            continue
        fig, ax = plt.subplots(1, 1, figsize=(6.8, 4.4))
        max_y = 0.0
        for n_i, ((nc, na), lbl, col, mk, ls) in enumerate(node_series):
            xs, ys, ylo, yhi = [], [], [], []
            for r_i, (rate, tx60, _, _, _, _) in enumerate(rate_defs):
                rows = suite.get(f"t_scale_{nc}c_{na}a_r{int(round(rate * 10)):03d}", [])
                vals = [v for r in rows if (v := val_fn(r)) is not None]
                if not vals:
                    continue
                m, lo, hi = _mean_ci(vals, seed=seed_base + 50 + n_i * 10 + r_i)
                xs.append(r_i); ys.append(m); ylo.append(lo); yhi.append(hi)
                max_y = max(max_y, m + hi)
                csv_rows.append({
                    "figure": tx_stem, "series": lbl, "nodes": nc + na,
                    "offered_tx_60s": tx60, "mean": round(m, 3), "n_seeds": len(vals),
                })
            if xs:
                ax.errorbar(xs, ys, yerr=[ylo, yhi], color=col, marker=mk, ls=ls,
                            lw=1.8, ms=6, capsize=3, label=lbl)
        ax.set_xticks(range(len(tx_ticks)), [str(t) for t in tx_ticks])
        ax.set_xlim(-0.3, len(tx_ticks) - 0.7)
        ax.set_ylim(0, max_y * y_pad if max_y > 0 else 1.0)
        ax.set_xlabel("Offered Transactions per 60 s Window")
        ax.set_ylabel(ylabel)
        _style_ax(ax)
        ax.legend(loc=legend_loc, frameon=True, edgecolor="black", facecolor="white",
                  framealpha=0.95, fontsize=8.0)
        fig.tight_layout()
        all_files.extend(save_pub_fig(fig, out_dir, tx_stem))
        plt.close(fig)

    write_csv(out_dir / "L8_L9_hops_and_drops_vs_nodes_and_tx.csv", csv_rows)
    return {"files": all_files, "points": len(csv_rows)}


def generate_c2_packet_drop_table(
    suite: dict[str, list[dict]], out_dir: Path
) -> dict[str, Any]:
    """Generate MAC / NET / DTN packet & bundle drop comparison table across scenarios."""
    csv_rows: list[dict[str, Any]] = []
    tex_rows: list[str] = []

    for cid, label in DROP_TABLE_SCENARIOS:
        rows = suite.get(cid, [])
        if not rows:
            continue
        offered = round(_mean_field(rows, "n_created"))
        certified_deadline = round(_mean_field(rows, "n_certified_60s"))
        certified = round(_mean_field(rows, "n_confirmed"))
        cert_pct = 100.0 * certified / offered if offered else 0.0
        mac_tx = round(_mean_field(rows, "mac_unicast_tx_frames"))
        mac_retx = round(_mean_field(rows, "mac_unicast_tx_retries"))
        mac_drop = round(_mean_field(rows, "mac_total_drops"))
        net_pkts = round(_mean_field(rows, "net_packets_total"))
        net_drop = round(_mean_field(rows, "net_total_drops"))
        exch_fail = round(_mean_field(rows, "dtn_exchanges_failed"))
        buf_drop = round(_mean_field(rows, "capacity_drops_total"))
        ttl_drop = round(_mean_field(rows, "dtn_bundle_ttl_or_dup_drops"))
        byz_drop = round(_mean_field(rows, "suppressed_bundles"))
        dtn_drop_honest = buf_drop + ttl_drop
        mac_avail = any(bool(r.get("mac_stats_available")) for r in rows)

        csv_rows.append({
            "case_id": cid,
            "scenario": label,
            "n_seeds": len(rows),
            "offered_tx": offered,
            "certified_tx": certified,
            "certified_deadline_60s_tx": certified_deadline,
            "certified_run_end_tx": certified,
            "cert_rate_pct": round(cert_pct, 1),
            "mac_tx_frames": mac_tx,
            "mac_retries": mac_retx,
            "mac_drops": mac_drop,
            "mac_stats_available": mac_avail,
            "net_packets": net_pkts,
            "net_drops": net_drop,
            "dtn_exch_failed": exch_fail,
            "dtn_buffer_drops": buf_drop,
            "dtn_ttl_dup_drops": ttl_drop,
            "dtn_honest_drops": dtn_drop_honest,
            "dtn_byz_suppress": byz_drop,
        })
        mac_s = f"{mac_drop:,}".replace(",", "{,}") if mac_avail else "---"
        retx_s = f"{mac_retx:,}".replace(",", "{,}") if mac_avail else "---"
        net_s = f"{net_drop:,}".replace(",", "{,}")
        buf_s = f"{buf_drop:,}".replace(",", "{,}")
        ttl_s = f"{ttl_drop:,}".replace(",", "{,}")
        byz_s = f"{byz_drop:,}".replace(",", "{,}")
        exf_s = f"{exch_fail:,}".replace(",", "{,}")
        tex_rows.append(
            f"    {label} & ${certified_deadline}/{certified}/{offered}$ & "
            f"{retx_s} / {mac_s} & {net_s} & {exf_s} & {buf_s} / {ttl_s} & {byz_s} \\\\"
        )

    csv_path = out_dir / "C2_packet_drops_table.csv"
    tex_path = out_dir / "C2_packet_drops_table.tex"
    write_csv(csv_path, csv_rows)
    out_dir.mkdir(parents=True, exist_ok=True)
    tex_path.write_text("\n".join(tex_rows) + "\n", encoding="utf-8")
    return {"csv": str(csv_path), "tex": str(tex_path), "rows": len(csv_rows)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite-root", type=Path, default=ROOT / "results/btvn_suite")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "figures/btvn_liveness")
    parser.add_argument("--campaign-t-only", action="store_true",
                        help="Generate only the Campaign T dual-outcome figure and diagnostic tables")
    parser.add_argument("--vs-nodes-only", action="store_true",
                        help="Generate only the 4 vs-nodes figures (L7a, L8a, L9a, L9c) and diagnostic tables")
    args = parser.parse_args()

    apply_pub_style(plt)
    suite = load_btvn_suite_runs(args.suite_root)
    out_dir = args.output_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    has_t_dens = any(k.startswith("t_dens_") for k in suite)

    if args.campaign_t_only or args.vs_nodes_only:
        if has_t_dens:
            summary = {"T_density": generate_campaign_t_density_figures(suite, out_dir)}
        else:
            summary = {
                "L7": generate_l7_throughput_vs_nodes_and_tx(suite, out_dir, vs_nodes_only=args.vs_nodes_only),
                "L8_L9": generate_campaign_t_hops_and_drops(suite, out_dir, vs_nodes_only=args.vs_nodes_only),
            }
        print(json.dumps(summary, indent=2))
        return 0

    summary = {
        "L1a": generate_l1a_uniform_mobility(suite, out_dir),
        "L1b": generate_l1b_mixed_mobility(suite, out_dir),
        "L2a": generate_l2a_storage_and_bandwidth(suite, out_dir),
        "L2b": generate_l2b_load_mobility_ceiling(suite, out_dir),
        "L3": generate_l3_byzantine_placement(suite, out_dir),
        "L3b": generate_l3b_byzantine_authorities_and_joint(suite, out_dir),
        "L3c": generate_l3c_byzantine_cliff_and_latency(suite, out_dir),
        "L4": generate_l4_compounding_conditions(suite, out_dir),
        "L5": generate_l5_scalability(suite, out_dir),
        "L6": generate_l6_quorum_weight_accumulation(suite, out_dir),
        "L7": generate_l7_throughput_vs_nodes_and_tx(suite, out_dir),
        "L8": generate_l8_roundtrip_hops(suite, out_dir),
        "L8_L9": generate_campaign_t_hops_and_drops(suite, out_dir),
        "drops_table": generate_c2_packet_drop_table(suite, out_dir),
    }
    if has_t_dens:
        summary["T_density"] = generate_campaign_t_density_figures(suite, out_dir)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
