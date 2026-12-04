#!/usr/bin/env python3
"""Plot 3-seed (seeds 20, 21, 22; 84 runs) Mobility & Capacity stress figures (PNG-only)."""

from __future__ import annotations
import argparse
from experiments.paths import ROOT, FIGURES_ROOT

import glob
import json
import os
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


STRESS_DIR = ROOT / 'results/btvn_load_stress/stress'
OUT_DIR = FIGURES_ROOT / 'btvn_load_stress'


def load_groups() -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for d in sorted(glob.glob(str(STRESS_DIR / "*"))):
        fs = glob.glob(f"{d}/**/*metrics.json", recursive=True)
        if not fs:
            continue
        r = json.load(open(fs[0], encoding="utf-8"))
        if "p_q_60s" not in r:
            continue
        key = os.path.basename(d).rsplit("_seed", 1)[0]
        groups[key].append(r)
    return groups


def _plot_panel_group(groups: dict[str, list[dict]], series: list[tuple[str, str, str, str, str]], out_path: Path) -> None:
    rates = [("r0p5", 0.5), ("r1", 1.0), ("r2", 2.0), ("r5", 5.0)]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.6, 4.1), sharey=True)

    for prefix, lbl, col, mk, ls in series:
        xs, m60, s60, m120, s120 = [], [], [], [], []
        for rkey, rval in rates:
            rs = groups.get(f"{prefix}_{rkey}", [])
            if not rs:
                continue
            v60 = [100.0 * float(r["p_q_60s"]) for r in rs]
            v120 = [100.0 * float(r["p_q_120s"]) for r in rs]
            xs.append(rval)
            m60.append(float(np.mean(v60)))
            s60.append(float(np.std(v60)))
            m120.append(float(np.mean(v120)))
            s120.append(float(np.std(v120)))
        if xs:
            kw = dict(color=col, marker=mk, ls=ls, lw=1.9, ms=6.2, capsize=3.2, capthick=1.1, elinewidth=1.1, label=lbl)
            ax1.errorbar(xs, m60, yerr=s60, **kw)
            ax2.errorbar(xs, m120, yerr=s120, **kw)

    for ax, ttl in ((ax1, "(a) Tight Deadline (T = 60 s)"), (ax2, "(b) Standard Deadline (T = 120 s)")):
        ax.set_xticks([0.5, 1.0, 2.0, 5.0], ["0.5", "1.0", "2.0", "5.0"])
        ax.set_xlim(0.2, 5.3)
        ax.set_ylim(-3, 108)
        ax.set_xlabel("Offered Payment Rate [tx/s]", fontsize=9.5)
        ax.set_title(ttl, fontsize=10.2, fontweight="bold", color="#14213D")
        ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.35)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    ax1.set_ylabel("Certified Payment Rate [%]", fontsize=9.5)
    ax2.legend(loc="upper right", frameon=True, edgecolor="#CBD5E1", facecolor="white", fontsize=8.3)
    fig.tight_layout()
    fig.savefig(out_path, dpi=300, bbox_inches="tight")
    plt.close(fig)


def _plot_60s_only(
    groups: dict[str, list[dict]],
    series: list[tuple[str, str, str, str, str]],
    out_path: Path,
    title: str,
) -> None:
    """Single-panel T = 60 s plot with 3-seed mean +/- std error bars."""
    rates = [("r0p5", 0.5), ("r1", 1.0), ("r2", 2.0), ("r5", 5.0)]
    fig, ax = plt.subplots(figsize=(7.0, 4.3))
    for prefix, lbl, col, mk, ls in series:
        xs, m60, s60 = [], [], []
        for rkey, rval in rates:
            rs = groups.get(f"{prefix}_{rkey}", [])
            if not rs:
                continue
            v60 = [100.0 * float(r["p_q_60s"]) for r in rs]
            xs.append(rval)
            m60.append(float(np.mean(v60)))
            s60.append(float(np.std(v60)))
        if xs:
            ax.errorbar(xs, m60, yerr=s60, color=col, marker=mk, ls=ls,
                        lw=2.0, ms=6.4, capsize=3.2, capthick=1.1, elinewidth=1.1, label=lbl)
    ax.set_xticks([0.5, 1.0, 2.0, 5.0], ["0.5", "1.0", "2.0", "5.0"])
    ax.set_xlim(0.2, 5.3)
    ax.set_ylim(-3, 108)
    ax.set_xlabel("Offered Payment Rate [tx/s]", fontsize=9.8)
    ax.set_ylabel("Certified Payment Rate (T = 60 s) [%]", fontsize=9.8)
    ax.set_title(title, fontsize=10.5, fontweight="bold", color="#14213D")
    ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.35)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(loc="upper right", frameon=True, edgecolor="#CBD5E1", facecolor="white", fontsize=8.4)
    fig.tight_layout()
    fig.savefig(out_path, dpi=300, bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    global STRESS_DIR, OUT_DIR
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=STRESS_DIR)
    parser.add_argument('--output-dir',type=Path,default=FIGURES_ROOT / 'paper_2026')
    args=parser.parse_args()
    STRESS_DIR=args.root
    OUT_DIR=args.output_dir

    groups = load_groups()
    if not groups:
        raise RuntimeError(f"No stress runs found in {STRESS_DIR}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    mob_series = [
        ("low", "Low Speed (0.5–2 m/s)", "#1B2A4A", "o", "-"),
        ("medium", "Medium Speed (3–5 m/s)", "#0072B2", "s", "-"),
        ("mixed", "Mixed (50% Slow + 50% Fast)", "#2E8B75", "D", "--"),
        ("high", "High Speed (8–12 m/s)", "#D55E00", "^", "-."),
    ]
    cap_series = [
        ("medium", "Baseline (Unlimited Buffer, 64/contact)", "#1B2A4A", "o", "-"),
        ("exchange2", "Tight Link Only (2 bundles/contact)", "#0072B2", "s", "--"),
        ("tight", "Small Buffer (16) + Tight Link (2/contact)", "#2E8B75", "D", "-."),
        ("store16", "Small Buffer Only (16 bundles max)", "#D55E00", "^", ":"),
    ]

    _plot_60s_only(groups, mob_series, OUT_DIR / "stress_mobility_3seed.png",
                   "Condition 1 (Mobility): Tight Deadline (T = 60 s)")
    _plot_60s_only(groups, cap_series, OUT_DIR / "stress_capacity_3seed.png",
                   "Condition 2 (Capacity): Tight Deadline (T = 60 s)")
    print(f"Generated 3-seed stress PNGs in {OUT_DIR} from {sum(len(v) for v in groups.values())} runs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

