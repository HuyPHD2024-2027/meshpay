"""Publication styles and statistics shared by research exporters."""
from __future__ import annotations
import csv
import math
from pathlib import Path
import random
import statistics
from typing import Any, Iterable
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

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
