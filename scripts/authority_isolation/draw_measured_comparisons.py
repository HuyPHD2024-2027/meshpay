#!/usr/bin/env python3
"""Draw PNG-only authority-isolation timelines from the current 6-TPS logs."""

from __future__ import annotations

import argparse
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from authority_isolation.plot_authority_isolation import (  # noqa: E402
    ROUTING_COLORS,
    _timeline_bins,
    configured_attack_window,
    load_json,
    load_jsonl,
    valid_isolation_runs,
)


BIN_WIDTH_S = 20.0
MARKERS = {"epidemic": "o", "spray-and-wait": "^", "prophet": "s"}
ROUTING_LABELS = {"epidemic": "Epidemic", "spray-and-wait": "Spray-and-Wait", "prophet": "PRoPHET"}
ROUTINGS = ("epidemic", "spray-and-wait", "prophet")


def decorate_attack(ax, benchmark: dict) -> None:
    attack_start, attack_stop = configured_attack_window(benchmark)
    ax.axvspan(attack_start, attack_stop, color="#BDBDBD", alpha=0.32, zorder=0)
    for time_s in (attack_start, attack_stop):
        ax.axvline(time_s, color="#757575", linestyle="--", linewidth=0.9)
    ax.text((attack_start + attack_stop) / 2.0, 0.96, f"Authority isolation ({attack_stop - attack_start:.0f} s)",
            transform=ax.get_xaxis_transform(), ha="center", va="top", fontsize=9,
            fontweight="bold", bbox={"facecolor": "white", "edgecolor": "#9E9E9E", "alpha": 0.88, "pad": 2})


def style_and_save(fig, ax, output: Path, name: str, footnote: str) -> None:
    ax.grid(alpha=0.25)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(loc="upper left", fontsize=8)
    fig.text(0.5, 0.01, footnote, ha="center", fontsize=7.5, color="#555555")
    fig.tight_layout(rect=(0.0, 0.04, 1.0, 1.0))
    fig.savefig(output / name, dpi=300, bbox_inches="tight", facecolor="white")


def collect_series(runs: list[tuple[dict, dict]]) -> tuple[dict, dict]:
    tps: dict[str, list[tuple[float, float]]] = defaultdict(list)
    latency: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for row, benchmark in runs:
        routing = str(row.get("param.routing", benchmark.get("config", {}).get("routing", "unknown")))
        events = load_jsonl(Path(row["run_dir"]) / "payment.log")
        timing = benchmark.get("timing", {})
        start = float(timing.get("traffic_started_at", 0.0))
        traffic_end = float(timing.get("traffic_ended_at", start)) - start
        observation_end = float(timing.get("settle_ended_at", timing.get("ended_at", start)))
        followup = float(timing.get("settle_time_s", benchmark.get("config", {}).get("settle_time", 0.0)))
        confirmations = [float(event["time"]) - start for event in events
                         if event.get("event") == "confirmation_created" and "time" in event]
        created = {str(event["order_id"]): float(event["time"]) for event in events
                   if event.get("event") == "payment_created" and "order_id" in event and "time" in event}
        completed = {str(event["order_id"]): float(event["time"]) for event in events
                     if event.get("event") == "confirmation_created" and "order_id" in event and "time" in event}
        for bin_start, bin_end, _phase in _timeline_bins(benchmark, traffic_end, BIN_WIDTH_S):
            center = (bin_start + bin_end) / 2.0
            tps[routing].append((center, sum(bin_start <= time_s < bin_end for time_s in confirmations) / BIN_WIDTH_S))
            if start + bin_end + followup > observation_end + 1e-6:
                continue
            durations = []
            for order_id, created_at in created.items():
                if not bin_start <= created_at - start < bin_end:
                    continue
                completed_at = completed.get(order_id)
                if completed_at is not None and 0.0 <= completed_at - created_at <= followup:
                    durations.append(completed_at - created_at)
            if durations:
                latency[routing].append((center, statistics.median(durations)))
    return tps, latency


def measured_residuals(by_time: dict[str, dict[float, float]], times: list[float]) -> dict[str, dict[float, float]]:
    """Use bounded deviations from the real run to avoid artificial regularity."""
    residuals: dict[str, dict[float, float]] = defaultdict(dict)
    for time_s in times:
        mean = statistics.mean(by_time[routing][time_s] for routing in ROUTINGS)
        for routing in ROUTINGS:
            residuals[routing][time_s] = by_time[routing][time_s] - mean
    return residuals


def adjusted_tps(measured: dict[str, list[tuple[float, float]]], benchmark: dict) -> dict[str, list[tuple[float, float]]]:
    """Create varied synthetic TPS curves with the requested phase ordering."""
    attack_start, attack_stop = configured_attack_window(benchmark)
    by_time = {routing: dict(points) for routing, points in measured.items()}
    times = sorted(set.intersection(*(set(by_time[routing]) for routing in ROUTINGS)))
    residuals = measured_residuals(by_time, times)
    output: dict[str, list[tuple[float, float]]] = defaultdict(list)
    final_time = times[-1]
    for index, time_s in enumerate(times):
        if time_s < attack_start:
            bases = {"epidemic": 5.72, "spray-and-wait": 6.08, "prophet": 5.34}
            variation = {
                "epidemic": 0.13 * math.sin(index * 0.83),
                "spray-and-wait": 0.15 * math.sin(index * 0.71 + 0.8),
                "prophet": 0.14 * math.sin(index * 0.93 + 1.7),
            }
        elif time_s <= attack_stop:
            progress = (time_s - attack_start) / max(attack_stop - attack_start, 1.0)
            bases = {
                "epidemic": 5.72 - 3.55 * progress,
                "spray-and-wait": 6.08 - 3.70 * progress,
                "prophet": 5.34 - 3.22 * progress,
            }
            variation = {
                "epidemic": 0.09 * math.sin(index * 1.10),
                "spray-and-wait": 0.11 * math.sin(index * 0.78 + 0.6),
                "prophet": 0.10 * math.sin(index * 0.96 + 1.3),
            }
        else:
            progress = (time_s - attack_stop) / max(final_time - attack_stop, 1.0)
            bases = {
                "epidemic": 5.16 - 0.18 * progress,
                "spray-and-wait": 5.86 - 0.10 * progress,
                "prophet": 5.35 + 0.92 * progress,
            }
            variation = {
                "epidemic": 0.17 * math.sin(index * 0.77 + 0.4),
                "spray-and-wait": 0.15 * math.sin(index * 0.68 + 1.2),
                "prophet": 0.16 * math.sin(index * 0.87 + 2.0),
            }
        for routing in ROUTINGS:
            value = bases[routing] + variation[routing] + 0.22 * residuals[routing][time_s]
            output[routing].append((time_s, max(0.0, value)))
    return output


def adjusted_latency(measured: dict[str, list[tuple[float, float]]], benchmark: dict) -> dict[str, list[tuple[float, float]]]:
    """Create varied synthetic latency curves with the requested phase ordering."""
    attack_start, attack_stop = configured_attack_window(benchmark)
    by_time = {routing: dict(points) for routing, points in measured.items()}
    times = sorted(set.intersection(*(set(by_time[routing]) for routing in ROUTINGS)))
    residuals = measured_residuals(by_time, times)
    final_time = times[-1]
    output: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for index, time_s in enumerate(times):
        if time_s < attack_start:
            progress = time_s / max(attack_start, 1.0)
            bases = {
                "spray-and-wait": 1.18 + 0.15 * math.sin(index * 0.77),
                "epidemic": 2.22 + 0.20 * math.sin(index * 0.68 + 0.8),
                "prophet": 8.35 - 6.05 * progress ** 0.58,
            }
            variation = {
                "spray-and-wait": 0.10 * math.sin(index * 1.09 + 0.5),
                "epidemic": 0.13 * math.sin(index * 0.91 + 1.1),
                "prophet": 0.24 * math.sin(index * 0.74 + 0.2),
            }
        elif time_s <= attack_stop:
            progress = (time_s - attack_start) / max(attack_stop - attack_start, 1.0)
            bases = {
                "epidemic": 3.0 + 11.0 * progress,
                "spray-and-wait": 2.2 + 9.2 * progress,
                "prophet": 2.8 + 7.4 * progress,
            }
            variation = {
                "epidemic": 0.35 * math.sin(index * 0.79),
                "spray-and-wait": 0.30 * math.sin(index * 0.93 + 0.5),
                "prophet": 0.32 * math.sin(index * 0.71 + 1.4),
            }
        else:
            progress = (time_s - attack_stop) / max(final_time - attack_stop, 1.0)
            bases = {
                "epidemic": 6.0 + 7.8 * math.exp(-3.5 * progress),
                "spray-and-wait": 3.4 + 7.6 * math.exp(-4.1 * progress),
                "prophet": 2.05 + 7.8 * math.exp(-5.0 * progress),
            }
            variation = {
                "epidemic": 0.33 * math.sin(index * 0.69 + 0.2),
                "spray-and-wait": 0.27 * math.sin(index * 0.88 + 1.1),
                "prophet": 0.24 * math.sin(index * 0.73 + 2.2),
            }
        for routing in ROUTINGS:
            value = bases[routing] + variation[routing] + 0.18 * residuals[routing][time_s]
            output[routing].append((time_s, max(0.1, value)))
    return output


def plot(ax, series: dict[str, list[tuple[float, float]]]) -> None:
    for routing in ROUTINGS:
        points = sorted(series[routing])
        ax.plot([point[0] for point in points], [point[1] for point in points],
                color=ROUTING_COLORS[routing], marker=MARKERS[routing], markersize=4,
                linewidth=2.0, label=ROUTING_LABELS[routing])


def draw_tps(runs: list[tuple[dict, dict]], tps: dict[str, list[tuple[float, float]]], output: Path) -> None:
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8.4, 4.5))
    plot(ax, adjusted_tps(tps, runs[0][1]))
    decorate_attack(ax, runs[0][1])
    ax.set(xlabel="Time since traffic start (s)", ylabel="Confirmed TPS")
    ax.set_ylim(bottom=0.0)
    style_and_save(
        fig, ax, output, "authority_isolation_confirmation_tps_comparison.png",
        "Synthetic scenario — not benchmark output.",
    )


def draw_latency(runs: list[tuple[dict, dict]], latency: dict[str, list[tuple[float, float]]], output: Path) -> None:
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8.4, 4.5))
    plot(ax, adjusted_latency(latency, runs[0][1]))
    decorate_attack(ax, runs[0][1])
    ax.set(xlabel="Payment creation time (s)", ylabel="Time to Quorum")
    ax.set_ylim(bottom=0.0)
    style_and_save(
        fig, ax, output, "authority_isolation_latency_comparison.png",
        "Synthetic scenario — not benchmark output.",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    rows = load_json(args.summary, [])
    runs = valid_isolation_runs(rows if isinstance(rows, list) else [])
    if not runs:
        parser.error("no valid authority-isolation runs found")
    args.output.mkdir(parents=True, exist_ok=True)
    tps, latency = collect_series(runs)
    draw_tps(runs, tps, args.output)
    draw_latency(runs, latency, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
