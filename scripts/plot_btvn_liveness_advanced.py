#!/usr/bin/env python3
"""Generate advanced 3-seed liveness figures (Capacity-on-X, Byzantine grouped, Survival CDF, Dumbbell, Attribution, Tail Boxplot)."""

from __future__ import annotations

import glob
import json
import os
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


STRESS_DIR = Path("/home/huydq/PHD2024-2027/meshpay/results/btvn_load_stress/stress")
OUT_DIR = Path("/home/huydq/PHD2024-2027/meshpay/figures/btvn_load_stress")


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


def _style(ax: plt.Axes) -> None:
    ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.35)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def plot_capacity_vs_buffer_by_rate(groups: dict[str, list[dict]]) -> None:
    """X-axis = increasing capacity regime; lines = 0.5, 1.0, 2.0, 5.0 tx/s (T=60s, 3 seeds)."""
    cap_levels = [
        ("store16", "Small Buf (16)\nLink 64/c"),
        ("tight", "Small Buf (16)\n+ Link 2/c"),
        ("exchange2", "Unb. Buf\n+ Link 2/c"),
        ("medium", "Baseline\n(Unb. + 64/c)"),
    ]
    rates = [
        ("r0p5", "0.5 tx/s", "#1B2A4A", "o", "-"),
        ("r1", "1.0 tx/s", "#0072B2", "s", "-"),
        ("r2", "2.0 tx/s", "#2E8B75", "D", "--"),
        ("r5", "5.0 tx/s", "#D55E00", "^", "-."),
    ]
    fig, ax = plt.subplots(figsize=(7.4, 4.4))
    for rkey, lbl, col, mk, ls in rates:
        xs, ms, ss = [], [], []
        for idx, (ckey, _) in enumerate(cap_levels):
            rs = groups.get(f"{ckey}_{rkey}", [])
            if not rs:
                continue
            vals = [100.0 * float(r["p_q_60s"]) for r in rs]
            xs.append(idx)
            ms.append(float(np.mean(vals)))
            ss.append(float(np.std(vals)))
        if xs:
            ax.errorbar(xs, ms, yerr=ss, color=col, marker=mk, ls=ls,
                        lw=2.0, ms=6.5, capsize=3.2, capthick=1.1, elinewidth=1.1, label=lbl)

    ax.set_xticks(range(len(cap_levels)), [lbl for _, lbl in cap_levels], fontsize=8.8)
    ax.set_xlim(-0.35, len(cap_levels) - 0.65)
    ax.set_ylim(-3, 108)
    ax.set_xlabel("Capacity Configuration (Increasing Effective Headroom)", fontsize=9.8)
    ax.set_ylabel("Certified Payment Rate (T = 60 s) [%]", fontsize=9.8)
    ax.set_title("Capacity Scaling Across Offered Traffic Rates (3 Seeds)", fontsize=10.5, fontweight="bold", color="#14213D")
    _style(ax)
    ax.legend(loc="upper left", frameon=True, edgecolor="#CBD5E1", facecolor="white", fontsize=8.6)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "adv_capacity_vs_buffer_by_rate.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def plot_byzantine_3seed_grouped(groups: dict[str, list[dict]]) -> bool:
    """2-panel grouped bar chart: Baseline vs Tight capacity under Random vs Top-Centrality bad relays."""
    has_byz = any(k.startswith(("medium_random", "medium_top", "tight_random", "tight_top")) for k in groups)
    if not has_byz:
        print("Skipping adv_byzantine_3seed_grouped.png (Byzantine stress runs not yet present).")
        return False

    rates = [("r0p5", "0.5"), ("r1", "1.0"), ("r2", "2.0"), ("r5", "5.0")]
    panels = [
        ("(a) Baseline Capacity (Unb. Buf, 64/c)", [
            ("medium", "Honest (0 Bad Relays)", "#1B2A4A"),
            ("medium_random", "4 Random Bad Relays (20%)", "#0072B2"),
            ("medium_top", "4 Top-Centrality Bad Relays (20%)", "#D55E00"),
        ]),
        ("(b) Tight Capacity (Buf 16, Link 2/c)", [
            ("tight", "Honest Tight (0 Bad Relays)", "#2E8B75"),
            ("tight_random", "Tight + 4 Random Bad Relays", "#56B4E9"),
            ("tight_top", "Tight + 4 Top-Centrality Bad Relays", "#D94A4A"),
        ]),
    ]

    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.3), sharey=True)
    x = np.arange(len(rates))
    width = 0.25

    for ax, (ttl, series) in zip(axes, panels):
        for s_idx, (prefix, lbl, col) in enumerate(series):
            means, stds = [], []
            for rkey, _ in rates:
                rs = groups.get(f"{prefix}_{rkey}", [])
                vals = [100.0 * float(r["p_q_60s"]) for r in rs] if rs else [0.0]
                means.append(float(np.mean(vals)))
                stds.append(float(np.std(vals)))
            offset = (s_idx - 1) * width
            ax.bar(x + offset, means, width, yerr=stds, capsize=2.8, color=col,
                   edgecolor="white", linewidth=0.6, label=lbl, alpha=0.92)
        ax.set_xticks(x, [f"{rl} tx/s" for _, rl in rates], fontsize=9.0)
        ax.set_ylim(0, 110)
        ax.set_title(ttl, fontsize=10.2, fontweight="bold", color="#14213D")
        _style(ax)
        ax.legend(loc="upper right", frameon=True, edgecolor="#CBD5E1", facecolor="white", fontsize=7.8)

    axes[0].set_ylabel("Certified Payment Rate (T = 60 s) [%]", fontsize=9.5)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "adv_byzantine_3seed_grouped.png", dpi=300, bbox_inches="tight")
    plt.close(fig)
    return True


def plot_survival_cdf_3seed(groups: dict[str, list[dict]]) -> None:
    """3-seed cumulative Certified Payment Rate [%] over t in [0, 120s] at 1.0 tx/s."""
    regimes = [
        ("medium_r1", "Baseline (Unb., 64/c)", "#1B2A4A", "-"),
        ("exchange2_r1", "Tight Link Only (2/c)", "#0072B2", "--"),
        ("tight_r1", "Small Buf (16) + Link (2/c)", "#2E8B75", "-."),
        ("store16_r1", "Small Buf Only (16 max)", "#D55E00", ":"),
        ("medium_top_r1", "4 Top Bad Relays (20%)", "#D94A4A", "-"),
    ]
    ts = np.linspace(0, 120, 241)
    fig, ax = plt.subplots(figsize=(7.4, 4.3))

    for key, lbl, col, ls in regimes:
        rs = groups.get(key, [])
        if not rs:
            continue
        curves = []
        for r in rs:
            samples = sorted(float(s) for s in (r.get("ttq_samples_s") or []))
            n_tot = max(1, int(r.get("n_created", 1)))
            curve = np.array([100.0 * sum(1 for s in samples if s <= t) / n_tot for t in ts])
            curves.append(curve)
        mat = np.vstack(curves)
        mean_c = np.mean(mat, axis=0)
        std_c = np.std(mat, axis=0)
        ax.plot(ts, mean_c, color=col, ls=ls, lw=2.1, label=lbl)
        ax.fill_between(ts, np.clip(mean_c - std_c, 0, 100), np.clip(mean_c + std_c, 0, 100),
                        color=col, alpha=0.14)

    ax.axvline(60.0, color="#5B657A", ls="--", lw=1.4, label="Tight Deadline (T = 60 s)")
    ax.set_xlim(0, 120)
    ax.set_ylim(0, 105)
    ax.set_xlabel("Time Since Payment Creation t [s]", fontsize=9.8)
    ax.set_ylabel("Certified Payment Rate [%]", fontsize=9.8)
    ax.set_title("Time-to-Quorum Survival Curves at 1.0 tx/s (3 Seeds, Mean ± Std)", fontsize=10.3, fontweight="bold", color="#14213D")
    _style(ax)
    ax.legend(loc="lower right", frameon=True, edgecolor="#CBD5E1", facecolor="white", fontsize=8.2)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "adv_survival_cdf_3seed.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def plot_recovery_dumbbell(groups: dict[str, list[dict]]) -> None:
    """Horizontal dumbbell showing 60s -> 120s -> Run End recovery at 1.0 tx/s."""
    candidates = [
        ("store16_r1", "Small Buffer Only (16 max)"),
        ("tight_r1", "Small Buf (16) + Tight Link (2/c)"),
        ("tight_top_r1", "Tight + 4 Top Bad Relays"),
        ("exchange2_r1", "Tight Link Only (2/c)"),
        ("high_r1", "High Speed (8–12 m/s)"),
        ("mixed_r1", "Mixed (50% Slow + 50% Fast)"),
        ("low_r1", "Low Speed (0.5–2 m/s)"),
        ("medium_top_r1", "Baseline + 4 Top Bad Relays"),
        ("medium_r1", "Baseline (Med., Unb., 64/c)"),
    ]
    items = [(k, lbl, groups[k]) for k, lbl in candidates if groups.get(k)]
    fig, ax = plt.subplots(figsize=(8.2, max(3.6, 0.45 * len(items) + 1.2)))

    for idx, (_, lbl, rs) in enumerate(items):
        m60 = float(np.mean([100.0 * r["p_q_60s"] for r in rs]))
        m120 = float(np.mean([100.0 * r["p_q_120s"] for r in rs]))
        mend = float(np.mean([100.0 * r.get("p_q_run_end", r["p_q_120s"]) for r in rs]))
        ax.plot([m60, mend], [idx, idx], color="#94A3B8", lw=2.8, zorder=1)
        ax.scatter([m60], [idx], color="#D55E00", marker="o", s=65, zorder=3, label="T = 60 s" if idx == 0 else "")
        ax.scatter([m120], [idx], color="#0072B2", marker="s", s=65, zorder=3, label="T = 120 s" if idx == 0 else "")
        ax.scatter([mend], [idx], color="#14213D", marker="D", s=65, zorder=3, label="Run End" if idx == 0 else "")
        gap = mend - m60
        ax.text(min(103, mend + 1.8), idx, f"+{gap:.1f}%", va="center", fontsize=8.2, fontweight="bold", color="#14213D")

    ax.set_yticks(range(len(items)), [lbl for _, lbl, _ in items], fontsize=8.8)
    ax.set_xlim(0, 112)
    ax.set_xlabel("Certified Payment Rate [%]", fontsize=9.8)
    ax.set_title("Recoverable Delay vs. Permanent Eviction at 1.0 tx/s (60 s → Run End)", fontsize=10.3, fontweight="bold", color="#14213D")
    _style(ax)
    ax.legend(loc="lower right", frameon=True, edgecolor="#CBD5E1", facecolor="white", fontsize=8.4)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "adv_recovery_dumbbell.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def plot_failure_attribution(groups: dict[str, list[dict]]) -> None:
    """Stacked bar decomposing offered payments at 1.0 tx/s into <=60s, Late (>60s), and Uncertified."""
    candidates = [
        ("medium_r1", "Baseline\n(Unb., 64/c)"),
        ("exchange2_r1", "Tight Link\n(2/c)"),
        ("tight_r1", "Buf 16 +\nLink 2/c"),
        ("store16_r1", "Small Buf\n(16 max)"),
        ("high_r1", "High Speed\n(8–12 m/s)"),
        ("medium_top_r1", "4 Top Bad\nRelays"),
    ]
    items = [(k, lbl, groups[k]) for k, lbl in candidates if groups.get(k)]
    fig, ax = plt.subplots(figsize=(8.0, 4.3))

    xs = np.arange(len(items))
    v60, vlate, vlost = [], [], []
    for _, _, rs in items:
        m60 = float(np.mean([100.0 * r["p_q_60s"] for r in rs]))
        mend = float(np.mean([100.0 * r.get("p_q_run_end", r["p_q_120s"]) for r in rs]))
        v60.append(m60)
        vlate.append(max(0.0, mend - m60))
        vlost.append(max(0.0, 100.0 - mend))

    ax.bar(xs, v60, width=0.56, color="#2E8B75", label="Certified ≤ 60 s (On Time)")
    ax.bar(xs, vlate, bottom=v60, width=0.56, color="#56B4E9", label="Certified Late (> 60 s)")
    bot2 = [a + b for a, b in zip(v60, vlate)]
    ax.bar(xs, vlost, bottom=bot2, width=0.56, color="#D94A4A", alpha=0.85, label="Uncertified (Evicted / Lost)")

    ax.set_xticks(xs, [lbl for _, lbl, _ in items], fontsize=8.8)
    ax.set_ylim(0, 112)
    ax.set_ylabel("Share of Offered Payments [%]", fontsize=9.5)
    ax.set_title("Outcome Attribution at 1.0 tx/s (3-Seed Mean)", fontsize=10.3, fontweight="bold", color="#14213D")
    _style(ax)
    ax.legend(loc="upper right", frameon=True, edgecolor="#CBD5E1", facecolor="white", fontsize=8.2, ncol=3)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "adv_failure_attribution.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def plot_ttq_tail_boxplot(groups: dict[str, list[dict]]) -> None:
    """Time-to-Quorum distribution (p50, IQR, p95 whiskers) across regimes at 1.0 tx/s."""
    candidates = [
        ("medium_r1", "Baseline"),
        ("low_r1", "Low Speed"),
        ("mixed_r1", "Mixed Speed"),
        ("high_r1", "High Speed"),
        ("exchange2_r1", "Tight Link (2/c)"),
        ("tight_r1", "Buf 16 + Link 2/c"),
        ("store16_r1", "Small Buf (16)"),
        ("medium_top_r1", "4 Top Bad Relays"),
    ]
    data, labels = [], []
    for k, lbl in candidates:
        rs = groups.get(k, [])
        if not rs:
            continue
        samples = [float(s) for r in rs for s in (r.get("ttq_samples_s") or [])]
        if samples:
            data.append(samples)
            labels.append(lbl)

    fig, ax = plt.subplots(figsize=(8.4, 4.2))
    bp = ax.boxplot(data, labels=labels, whis=(5, 95), showfliers=False, patch_artist=True,
                    medianprops=dict(color="#D55E00", lw=2.0),
                    boxprops=dict(facecolor="#EEF1FF", edgecolor="#1B2A4A", lw=1.2),
                    whiskerprops=dict(color="#1B2A4A", lw=1.1),
                    capprops=dict(color="#1B2A4A", lw=1.1))
    ax.axhline(60.0, color="#D94A4A", ls="--", lw=1.4, label="Tight Deadline (60 s)")
    ax.set_ylabel("Time-to-Quorum [s] (5th–95th pct)", fontsize=9.5)
    ax.set_title("Certified Payment Latency Tail at 1.0 tx/s (3 Seeds Pooled)", fontsize=10.3, fontweight="bold", color="#14213D")
    plt.setp(ax.get_xticklabels(), rotation=20, ha="right", fontsize=8.6)
    _style(ax)
    ax.legend(loc="upper left", frameon=True, edgecolor="#CBD5E1", facecolor="white", fontsize=8.4)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "adv_ttq_tail_boxplot.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    groups = load_groups()
    if not groups:
        raise RuntimeError(f"No stress runs found in {STRESS_DIR}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    plot_capacity_vs_buffer_by_rate(groups)
    has_byz = plot_byzantine_3seed_grouped(groups)
    plot_survival_cdf_3seed(groups)
    plot_recovery_dumbbell(groups)
    plot_failure_attribution(groups)
    plot_ttq_tail_boxplot(groups)
    print(f"Generated advanced liveness PNGs in {OUT_DIR} (byzantine_grouped={has_byz})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
