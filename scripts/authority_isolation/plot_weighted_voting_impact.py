#!/usr/bin/env python3
"""Draw a measured weighted-voting figure for authority-isolation runs.

The figure intentionally does not compare weighted voting with an unmeasured
equal-weight implementation.  It shows the observed weighted quorum headroom
and the matching confirmation behaviour for each routing protocol.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


ROUTING_ORDER = ("epidemic", "spray-and-wait", "prophet")
ROUTING_LABELS = {
    "epidemic": "Epidemic",
    "spray-and-wait": "Spray-and-Wait",
    "prophet": "PRoPHET",
}
PHASE_COLORS = {"Before": "#90A4AE", "During": "#E69F00", "After": "#009E73"}


def read_json(path: Path) -> object:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="Benchmark-matrix summary.json")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output PNG path")
    args = parser.parse_args()

    rows = read_json(args.summary)
    if not isinstance(rows, list):
        parser.error("summary must contain a list of benchmark rows")

    data: dict[str, dict[str, float]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("run_valid") is False:
            continue
        routing = str(row.get("param.routing", ""))
        if routing not in ROUTING_ORDER:
            continue
        run_dir = Path(str(row.get("run_dir", "")))
        metadata_path = run_dir / "attack_metadata.json"
        if not metadata_path.exists():
            continue
        metadata = read_json(metadata_path)
        if not isinstance(metadata, dict) or not metadata.get("attack_validation_success"):
            continue
        initial = metadata.get("actual_reachable_power")
        final = metadata.get("final_attack_reachable_power")
        if not isinstance(initial, (int, float)) or not isinstance(final, (int, float)):
            continue
        data[routing] = {
            "initial_power": float(initial) * 100.0,
            "final_power": float(final) * 100.0,
            "before": float(row.get("cohort_before_confirmation_rate_percent", float("nan"))),
            "during": float(row.get("cohort_during_confirmation_rate_percent", float("nan"))),
            "after": float(row.get("cohort_after_confirmation_rate_percent", float("nan"))),
        }

    routings = [routing for routing in ROUTING_ORDER if routing in data]
    if not routings:
        parser.error("no validated authority-isolation rows with weighted-power metadata")

    fig, (ax_power, ax_confirmation) = plt.subplots(1, 2, figsize=(10.5, 4.2))
    x = np.arange(len(routings))

    # Panel (a): feasibility of a strict weighted quorum throughout isolation.
    width = 0.34
    start = [data[routing]["initial_power"] for routing in routings]
    finish = [data[routing]["final_power"] for routing in routings]
    start_bars = ax_power.bar(x - width / 2, start, width, color="#56B4E9", label="Attack start")
    end_bars = ax_power.bar(x + width / 2, finish, width, color="#0072B2", label="Attack end")
    ax_power.axhline(66.6667, color="#333333", linestyle="--", linewidth=1.2,
                     label="Strict weighted quorum (2/3)")
    ax_power.set_ylim(0, 100)
    ax_power.set_xticks(x, [ROUTING_LABELS[routing] for routing in routings])
    ax_power.set_ylabel("Reachable voting power (%)")
    ax_power.set_title("Weighted quorum headroom during isolation", fontsize=11, fontweight="bold")
    for bars in (start_bars, end_bars):
        for bar in bars:
            ax_power.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 1.6,
                          f"{bar.get_height():.1f}", ha="center", va="bottom", fontsize=8)
    ax_power.legend(loc="lower left", fontsize=8)

    # Panel (b): liveness impact for payments created in each phase.
    phase_values = {
        "Before": [data[routing]["before"] for routing in routings],
        "During": [data[routing]["during"] for routing in routings],
        "After": [data[routing]["after"] for routing in routings],
    }
    phase_width = 0.24
    for index, phase in enumerate(("Before", "During", "After")):
        bars = ax_confirmation.bar(
            x + (index - 1) * phase_width,
            phase_values[phase],
            phase_width,
            color=PHASE_COLORS[phase],
            label=phase,
        )
        for bar in bars:
            ax_confirmation.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 1.6,
                                 f"{bar.get_height():.1f}", ha="center", va="bottom", fontsize=7.5)
    ax_confirmation.set_ylim(0, 108)
    ax_confirmation.set_xticks(x, [ROUTING_LABELS[routing] for routing in routings])
    ax_confirmation.set_ylabel("Confirmation rate (%)")
    ax_confirmation.set_title("Payments confirmed across attack phases", fontsize=11, fontweight="bold")
    ax_confirmation.legend(loc="lower left", fontsize=8)

    for ax in (ax_power, ax_confirmation):
        ax.grid(axis="y", alpha=0.25)
        ax.spines[["top", "right"]].set_visible(False)

    fig.text(
        0.5, 0.01,
        "Measured 10-TPS authority-isolation run: auth2 is cut for 120 s; strict quorum requires >66.7% voting power.",
        ha="center", fontsize=8, color="#424242",
    )
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=300, bbox_inches="tight", facecolor="white")
    print(f"Saved: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
