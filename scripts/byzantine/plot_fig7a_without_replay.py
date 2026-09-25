#!/usr/bin/env python3
"""Generate fig7a_byzantine_users_throughput.png without the Replay series."""

from pathlib import Path
import json
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[2]
SUMMARY_PATH = ROOT / "figures" / "byzantine_publication_drafts" / "emulation_results_summary.json"
OUTPUT_PATH = ROOT / "figures" / "byzantine_publication_drafts" / "fig7a_byzantine_users_throughput.png"


def main():
    data = json.loads(SUMMARY_PATH.read_text())

    shares = [0, 10, 25, 50, 75]
    double_spend_tps = [
        data["fig7_double_spend_u00"]["confirmed_tps"],
        data["fig7_double_spend_u10"]["confirmed_tps"],
        data["fig7_double_spend_u25"]["confirmed_tps"],
        data["fig7_double_spend_u50"]["confirmed_tps"],
        data["fig7_double_spend_u75"]["confirmed_tps"],
    ]
    flood_tps = [
        data["fig7_flood_u00"]["confirmed_tps"],
        data["fig7_flood_u10"]["confirmed_tps"],
        data["fig7_flood_u25"]["confirmed_tps"],
        data["fig7_flood_u50"]["confirmed_tps"],
        data["fig7_flood_u75"]["confirmed_tps"],
    ]

    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Helvetica", "Arial"],
    })

    fig, ax = plt.subplots(figsize=(7.5, 4.8), dpi=300)
    fig.subplots_adjust(
        left=188 / 2250,
        right=2203 / 2250,
        bottom=(1440 - 1260) / 1440,
        top=(1440 - 47) / 1440,
    )

    ax.plot(
        shares,
        double_spend_tps,
        color="#008080",
        linestyle="-.",
        marker="o",
        linewidth=2.4,
        markersize=8.5,
        label="Double Spend",
    )
    ax.plot(
        shares,
        flood_tps,
        color="#c0392b",
        linestyle="--",
        marker="s",
        linewidth=2.4,
        markersize=8.5,
        label="Protocol Flood",
    )

    ax.set_xlabel("Byzantine User Share (%)", fontweight="bold", fontsize=11, labelpad=7)
    ax.set_ylabel("Confirmed payment throughput (TPS)", fontweight="bold", fontsize=11, labelpad=8)

    ax.set_xticks(shares)
    ax.set_xticklabels(["0%", "10%", "25%", "50%", "75%"], fontweight="bold", fontsize=9.5)
    ax.set_yticks([0, 2, 4, 6, 8, 10])
    ax.set_yticklabels(["0", "2", "4", "6", "8", "10"], fontsize=9.5)

    ax.set_ylim(0, 10.5)
    ax.margins(x=0.05)
    ax.grid(True, linestyle="--", alpha=0.5, color="#d3d3d3")

    ax.legend(
        loc="lower left",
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
