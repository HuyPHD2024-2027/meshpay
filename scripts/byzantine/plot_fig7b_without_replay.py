#!/usr/bin/env python3
"""Generate fig7b_byzantine_users_latency.png without the Replay series."""

from pathlib import Path
import json
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[2]
SUMMARY_PATH = ROOT / "figures" / "byzantine_publication_drafts" / "emulation_results_summary.json"
OUTPUT_PATH = ROOT / "figures" / "byzantine_publication_drafts" / "fig7b_byzantine_users_latency.png"


def main():
    data = json.loads(SUMMARY_PATH.read_text())

    shares = [0, 10, 25, 50, 75]
    double_spend_lat = [
        data["fig7_double_spend_u00"]["latency_p95_s"],
        data["fig7_double_spend_u10"]["latency_p95_s"],
        data["fig7_double_spend_u25"]["latency_p95_s"],
        data["fig7_double_spend_u50"]["latency_p95_s"],
        data["fig7_double_spend_u75"]["latency_p95_s"],
    ]
    flood_lat = [
        data["fig7_flood_u00"]["latency_p95_s"],
        data["fig7_flood_u10"]["latency_p95_s"],
        data["fig7_flood_u25"]["latency_p95_s"],
        data["fig7_flood_u50"]["latency_p95_s"],
        data["fig7_flood_u75"]["latency_p95_s"],
    ]

    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Helvetica", "Arial"],
    })

    fig, ax = plt.subplots(figsize=(7.5, 4.8), dpi=300)
    fig.subplots_adjust(
        left=187 / 2250,
        right=2204 / 2250,
        bottom=(1440 - 1261) / 1440,
        top=(1440 - 63) / 1440,
    )

    ax.plot(
        shares,
        double_spend_lat,
        color="#008080",
        linestyle="-.",
        marker="o",
        linewidth=2.4,
        markersize=8.5,
        label="Double Spend",
    )
    ax.plot(
        shares,
        flood_lat,
        color="#d35400",
        linestyle="--",
        marker="s",
        linewidth=2.4,
        markersize=8.5,
        label="Protocol Flood",
    )

    ax.set_xlabel("Byzantine User Share (%)", fontweight="bold", fontsize=11, labelpad=7)
    ax.set_ylabel("Confirmation latency P95 (s)", fontweight="bold", fontsize=11, labelpad=8)

    ax.set_xticks(shares)
    ax.set_xticklabels(["0%", "10%", "25%", "50%", "75%"], fontweight="bold", fontsize=9.5)
    ax.set_yticks([4, 6, 8, 10, 12, 14, 16])
    ax.set_yticklabels(["4", "6", "8", "10", "12", "14", "16"], fontsize=9.5)

    ax.set_ylim(3.48, 16.0)
    ax.margins(x=0.05)
    ax.grid(True, linestyle="--", alpha=0.5, color="#d3d3d3")

    ax.legend(
        loc="upper left",
        frameon=True,
        fontsize=9.5,
        framealpha=1.0,
        edgecolor="#d3d3d3",
    )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT_PATH, dpi=300)
    plt.close(fig)
    print(f"Updated {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
