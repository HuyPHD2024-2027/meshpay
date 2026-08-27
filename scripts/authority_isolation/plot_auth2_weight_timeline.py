#!/usr/bin/env python3
"""Plot auth2's measured weighted-voting power over authority isolation runs."""

from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


ROUTINGS = ("epidemic", "spray-and-wait", "prophet")
LABELS = {"epidemic": "Epidemic", "spray-and-wait": "Spray-and-Wait", "prophet": "PRoPHET"}
COLORS = {"epidemic": "#0072B2", "spray-and-wait": "#D55E00", "prophet": "#009E73"}
MARKERS = {"epidemic": "o", "spray-and-wait": "^", "prophet": "s"}


def load_json(path: Path) -> object:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def load_jsonl(path: Path) -> list[dict]:
    records = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict):
                records.append(record)
    return records


def extract_timeline(run_dir: Path) -> tuple[list[tuple[float, float]], float, float, float]:
    """Return (relative-time, auth2-power-percent) observations by quorum epoch."""
    benchmark = load_json(run_dir / "benchmark.json")
    if not isinstance(benchmark, dict):
        raise ValueError(f"invalid benchmark.json: {run_dir}")
    timing = benchmark.get("timing", {})
    config = benchmark.get("config", {})
    start = float(timing["traffic_started_at"])
    traffic_end = float(timing["traffic_ended_at"]) - start
    attack_start = float(config.get("attack_tpre", 0.0))
    attack_stop = attack_start + float(config.get("attack_tatk", 0.0))

    state = load_json(run_dir / "weighted_quorum_state.json")
    if not isinstance(state, dict):
        raise ValueError(f"invalid weighted_quorum_state.json: {run_dir}")
    snapshots = state.get("snapshots", {})
    if not isinstance(snapshots, dict):
        raise ValueError(f"no snapshots: {run_dir}")

    epoch_times: dict[int, list[float]] = defaultdict(list)
    for event in load_jsonl(run_dir / "payment.log"):
        if event.get("event") != "confirmation_created":
            continue
        epoch = event.get("quorum_epoch")
        timestamp = event.get("time")
        if isinstance(epoch, int) and isinstance(timestamp, (int, float)):
            relative = float(timestamp) - start
            if 0.0 <= relative <= traffic_end:
                epoch_times[epoch].append(relative)

    points = []
    for epoch, timestamps in epoch_times.items():
        snapshot = snapshots.get(str(epoch))
        if not isinstance(snapshot, dict):
            continue
        weights = snapshot.get("weights", {})
        total = snapshot.get("total_weight_units")
        auth2 = weights.get("auth2") if isinstance(weights, dict) else None
        if not isinstance(auth2, (int, float)) or not isinstance(total, (int, float)) or total <= 0:
            continue
        points.append((statistics.median(timestamps), 100.0 * float(auth2) / float(total)))
    return sorted(points), attack_start, attack_stop, traffic_end


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="Benchmark-matrix summary.json")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output PNG path")
    args = parser.parse_args()

    rows = load_json(args.summary)
    if not isinstance(rows, list):
        parser.error("summary must contain a list")

    run_dirs: dict[str, Path] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("run_valid") is False:
            continue
        routing = str(row.get("param.routing", ""))
        candidate = Path(str(row.get("run_dir", "")))
        if routing in ROUTINGS and candidate.exists():
            run_dirs[routing] = candidate

    if not run_dirs:
        parser.error("no valid routing runs found")

    fig, ax = plt.subplots(figsize=(8.4, 4.5))
    attack_start = attack_stop = traffic_end = None
    for routing in ROUTINGS:
        run_dir = run_dirs.get(routing)
        if run_dir is None:
            continue
        points, start, stop, end = extract_timeline(run_dir)
        if not points:
            continue
        attack_start, attack_stop, traffic_end = start, stop, end
        times, powers = zip(*points)
        ax.step(times, powers, where="post", color=COLORS[routing], linewidth=2.0, label=LABELS[routing])
        ax.scatter(times, powers, color=COLORS[routing], marker=MARKERS[routing], s=22, zorder=3)

    if attack_start is not None and attack_stop is not None:
        ax.axvspan(attack_start, attack_stop, color="#BDBDBD", alpha=0.32, zorder=0, label="Authority isolation")
        ax.axvline(attack_start, color="#757575", linestyle="--", linewidth=0.9)
        ax.axvline(attack_stop, color="#757575", linestyle="--", linewidth=0.9)
        ax.text((attack_start + attack_stop) / 2.0, 0.96, "Authority isolation (120 s)",
                transform=ax.get_xaxis_transform(), ha="center", va="top", fontweight="bold", fontsize=9,
                bbox={"facecolor": "white", "edgecolor": "#9E9E9E", "alpha": 0.9, "pad": 2})

    ax.set_xlabel("Time since traffic start (s)")
    ax.set_ylabel("Isolated authorities voting power (%)")
    ax.set_ylim(bottom=0)
    if traffic_end is not None:
        ax.set_xlim(0, traffic_end)
    ax.grid(alpha=0.25)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=300, bbox_inches="tight", facecolor="white")
    print(f"Saved: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
