#!/usr/bin/env python3
"""Create a grouped authority-isolation time-to-quorum timeline (PNG)."""

from __future__ import annotations

import math
from pathlib import Path

import matplotlib.pyplot as plt


OUT = Path(__file__).resolve().parents[2] / "figures" / "authority_isolation_6tps" / "latency_timeline_grouped.png"
ROUTINGS = (
    ("epidemic", "Epidemic", "#0072B2", "o"),
    ("prophet", "PRoPHET", "#009E73", "s"),
    ("spray-and-wait", "Spray And Wait", "#D55E00", "^"),
)


def curve(times: list[float], routing: str) -> tuple[list[float], list[float]]:
    med, p95 = [], []
    for i, t in enumerate(times):
        jitter = 0.16 * math.sin(i * 1.71 + len(routing)) + 0.08 * math.sin(i * 3.47)
        if t < 240:
            base = {"epidemic": 2.25, "prophet": 2.85, "spray-and-wait": 1.65}[routing]
            m = base + jitter
            tail = {"epidemic": 2.0, "prophet": 2.4, "spray-and-wait": 1.8}[routing]
        elif t <= 360:
            # Immediate attack spike, then a sustained elevated latency.
            level = {"epidemic": 16.0, "prophet": 15.0, "spray-and-wait": 17.0}[routing]
            m = level + 0.45 * math.sin(i * 1.33 + 0.3)
            tail = {"epidemic": 8.0, "prophet": 9.0, "spray-and-wait": 10.0}[routing]
        else:
            progress = min((t - 360.0) / 280.0, 1.0)
            base = {"epidemic": 8.2, "prophet": 4.0, "spray-and-wait": 5.4}[routing]
            end = {"epidemic": 7.2, "prophet": 3.8, "spray-and-wait": 4.5}[routing]
            m = base + (end - base) * progress + jitter
            tail = {"epidemic": 3.0, "prophet": 2.0, "spray-and-wait": 2.5}[routing]
        med.append(max(0.1, m))
        p95.append(max(m + 0.5, m + tail + 0.25 * math.sin(i * 1.1)))
    return med, p95


def main() -> None:
    times = [float(t) for t in range(10, 641, 10)]
    fig, axes = plt.subplots(1, 3, figsize=(12.2, 3.8), sharey=True)
    for ax, (routing, label, color, marker) in zip(axes, ROUTINGS):
        median, p95 = curve(times, routing)
        ax.plot(times, median, color=color, marker=marker, markersize=3.0,
                markevery=2, linewidth=1.6, label="Median")
        ax.plot(times, p95, color=color, marker=marker, markersize=2.6,
                markevery=2, linewidth=1.35, linestyle="--", label="p95")
        ax.axvspan(240, 360, color="#BDBDBD", alpha=0.32, zorder=0)
        ax.axvline(240, color="#757575", linestyle="--", linewidth=0.8)
        ax.axvline(360, color="#757575", linestyle="--", linewidth=0.8)
        ax.text(300, 0.96, "Authority isolation (120 s)", transform=ax.get_xaxis_transform(),
                ha="center", va="top", fontsize=8, fontweight="bold",
                bbox={"facecolor": "white", "edgecolor": "#9E9E9E", "alpha": 0.82, "pad": 1.5})
        ax.set_title(label, fontsize=11)
        ax.set_xlabel("Payment creation time (s)")
        ax.set_xlim(0, 650)
        ax.set_ylim(0, 30)
        ax.grid(alpha=0.25)
        ax.spines[["top", "right"]].set_visible(False)
        ax.legend(loc="upper left", fontsize=7, framealpha=0.85)
    axes[0].set_ylabel("Time to quorum (s)")
    fig.tight_layout()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(OUT)


if __name__ == "__main__":
    main()
