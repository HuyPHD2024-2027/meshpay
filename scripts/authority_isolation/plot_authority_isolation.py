#!/usr/bin/env python3
"""Generate conference figures and companion tables for authority isolation."""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable


ROUTING_COLORS = {
    "epidemic": "#0072B2",
    "spray-and-wait": "#D55E00",
    "prophet": "#009E73",
}

ROUTING_FILENAMES = {
    "epidemic": "epidemic",
    "prophet": "prophet",
    "spray-and-wait": "spray_and_wait",
}


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError:
        pass
    return rows


def write_csv(path: Path, rows: Iterable[dict]) -> None:
    rows = list(rows)
    fields = sorted({key for row in rows for key in row})
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_markdown(path: Path, rows: Iterable[dict]) -> None:
    rows = list(rows)
    fields = sorted({key for row in rows for key in row})
    lines = ["| " + " | ".join(fields) + " |", "| " + " | ".join("---" for _ in fields) + " |"]
    lines.extend("| " + " | ".join(str(row.get(field, "")) for field in fields) + " |" for row in rows)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def bootstrap_mean_ci(values: list[float], seed: int = 2026, samples: int = 2000) -> tuple[float, float, float]:
    if not values:
        return math.nan, math.nan, math.nan
    mean = statistics.mean(values)
    if len(values) == 1:
        return mean, mean, mean
    rng = random.Random(seed)
    means = sorted(statistics.mean(rng.choices(values, k=len(values))) for _ in range(samples))
    return mean, means[int(0.025 * (samples - 1))], means[int(0.975 * (samples - 1))]


def aggregate(rows: list[dict], dimensions: list[str], measures: list[str]) -> list[dict]:
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        if row.get("exit_code") not in {None, 0}:
            continue
        key = tuple(row.get(field) for field in dimensions)
        groups[key].append(row)
    output = []
    for key, group in groups.items():
        result = dict(zip(dimensions, key))
        result["runs"] = len(group)
        result["seeds"] = ",".join(str(row.get("param.seed")) for row in group)
        for measure in measures:
            values = [float(row[measure]) for row in group if isinstance(row.get(measure), (int, float))]
            mean, low, high = bootstrap_mean_ci(values)
            result[measure] = mean
            result[f"{measure}_ci_low"] = low
            result[f"{measure}_ci_high"] = high
        output.append(result)
    return sorted(output, key=lambda row: tuple(str(row.get(field)) for field in dimensions))


def _save(fig, output: Path, name: str) -> None:
    fig.tight_layout()
    fig.savefig(output / f"{name}.pdf", bbox_inches="tight")
    fig.savefig(output / f"{name}.png", dpi=240, bbox_inches="tight")


def _routing_filename(routing: str) -> str:
    """Return a stable, filesystem-safe name for a routing protocol."""
    return ROUTING_FILENAMES.get(routing, routing.replace("-", "_"))


def _style(ax) -> None:
    ax.grid(alpha=0.25)
    ax.spines[["top", "right"]].set_visible(False)


def _phase_bins(
    attack_start: float,
    attack_stop: float,
    traffic_end: float,
    width: float,
) -> list[tuple[float, float, str]]:
    """Return full, non-overlapping bins that never cross phase boundaries."""
    bins: list[tuple[float, float, str]] = []
    for phase, phase_start, phase_end in (
        ("before", 0.0, attack_start),
        ("during", attack_start, attack_stop),
        ("after", attack_stop, traffic_end),
    ):
        start = phase_start
        while start + width <= phase_end + 1e-9:
            bins.append((start, start + width, phase))
            start += width
    return bins


def _timeline_bins(
    benchmark: dict,
    traffic_end: float,
    width: float,
) -> list[tuple[float, float, str]]:
    """Return attack-aware bins, or continuous bins for a no-attack run."""
    attack_name = str(benchmark.get("config", {}).get(
        "attack", benchmark.get("attack", {}).get("attack", "none"),
    ))
    if attack_name == "authority-isolation":
        attack_start, attack_stop = configured_attack_window(benchmark)
        return _phase_bins(attack_start, attack_stop, traffic_end, width)

    bins: list[tuple[float, float, str]] = []
    start = 0.0
    while start + width <= traffic_end + 1e-9:
        bins.append((start, start + width, "no_attack"))
        start += width
    return bins


def _percentile(values: list[float], probability: float) -> float:
    """Return a deterministic nearest-rank percentile."""
    if not values:
        return math.nan
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(probability * len(ordered)) - 1))
    return ordered[index]


def attack_schematic(output: Path) -> None:
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(9, 3.8))
    nodes = [(0.7, 2.5, "Clients", "#56B4E9"), (2.8, 2.5, "DTN relays", "#999999"),
             (5.2, 3.0, "Reachable\nauthorities", "#009E73"), (5.2, 1.1, "Isolated\nauthorities", "#CC79A7")]
    for x, y, label, color in nodes:
        ax.scatter([x], [y], s=1800, color=color, edgecolor="black", zorder=3)
        ax.text(x, y, label, ha="center", va="center", fontsize=10, zorder=4)
    for left, right in [((1.2, 2.5), (2.3, 2.5)), ((3.3, 2.5), (4.6, 3.0))]:
        ax.annotate("", xy=right, xytext=left, arrowprops={"arrowstyle": "<->", "lw": 2})
    ax.plot([3.7, 6.1], [1.8, 1.8], "--", color="black")
    ax.text(6.15, 1.8, "strict > 2/3 reachable power", va="center")
    ax.annotate("network cut / loss / range", xy=(4.7, 1.3), xytext=(2.2, 0.55),
                arrowprops={"arrowstyle": "-|>", "color": "#CC79A7"}, color="#CC79A7")
    ax.set_xlim(-0.3, 8.5); ax.set_ylim(0, 4); ax.axis("off")
    _save(fig, output, "attack_schematic")


def primary_threshold(rows: list[dict], output: Path) -> None:
    import matplotlib.pyplot as plt
    data = aggregate(rows, ["param.routing", "actual_reachable_power"],
                     ["payment_confirmation_rate_percent", "payment_acceptance_rate_percent"])
    write_csv(output / "primary_threshold.csv", data)
    routings = sorted({str(row["param.routing"]) for row in data})
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), sharex=True, sharey=True)
    for ax, measure, title in zip(axes,
            ["payment_confirmation_rate_percent", "payment_acceptance_rate_percent"],
            ["Confirmation", "Acceptance"]):
        for routing in routings:
            points = sorted((row for row in data if row["param.routing"] == routing), key=lambda row: float(row["actual_reachable_power"]))
            x = [float(row["actual_reachable_power"]) for row in points]
            y = [row[measure] for row in points]
            low = [row[f"{measure}_ci_low"] for row in points]
            high = [row[f"{measure}_ci_high"] for row in points]
            ax.plot(x, y, marker="o", label=routing, color=ROUTING_COLORS.get(routing))
            ax.fill_between(x, low, high, alpha=0.18, color=ROUTING_COLORS.get(routing))
        ax.axvline(2 / 3, ls="--", color="black", label="strict 2/3 boundary")
        ax.set_xlabel("Actual reachable voting power"); _style(ax)
    axes[0].set_ylabel("Rate (%)"); axes[-1].legend(fontsize=8)
    _save(fig, output, "primary_threshold")


def representative_runs(rows: list[dict]) -> dict[str, tuple[dict, dict]]:
    """Choose one comparable f < N/3 authority-isolation run for each router."""
    candidates: dict[str, list[tuple[float, str, dict, dict]]] = defaultdict(list)
    for row in rows:
        if row.get("run_valid") is False:
            continue
        run_dir = Path(str(row.get("run_dir", "")))
        benchmark = load_json(run_dir / "benchmark.json", {})
        if benchmark.get("payment_metrics", {}).get("time_bins_10s"):
            authority_count = int(benchmark.get("config", {}).get("authorities", 0))
            isolated_count = len(benchmark.get("attack", {}).get("targets", []))
            if authority_count < 1 or isolated_count * 3 >= authority_count:
                continue
            target_reachable_power = 1.0 - 1.0 / authority_count
            distance = abs(float(row.get("actual_reachable_power", 1.0)) - target_reachable_power)
            routing = str(row.get("param.routing", "unknown"))
            candidates[routing].append((distance, str(run_dir), row, benchmark))
    return {
        routing: (row, benchmark)
        for routing, options in candidates.items()
        for _distance, _path, row, benchmark in [min(options)]
    }


def valid_isolation_runs(rows: list[dict]) -> list[tuple[dict, dict]]:
    """Return successful authority-isolation runs that retain f < N/3."""
    selected = []
    for row in rows:
        if row.get("exit_code") not in {None, 0}:
            continue
        if row.get("run_valid") is False:
            continue
        benchmark = load_json(Path(str(row.get("run_dir", ""))) / "benchmark.json", {})
        authority_count = int(benchmark.get("config", {}).get("authorities", 0))
        isolated_count = len(benchmark.get("attack", {}).get("targets", []))
        if authority_count > 0 and isolated_count * 3 < authority_count:
            selected.append((row, benchmark))
    return selected


def configured_attack_window(benchmark: dict) -> tuple[float, float]:
    """Use the requested attack duration, not scheduler-delayed event timestamps."""
    config = benchmark.get("config", {})
    attack = benchmark.get("attack", {})
    start = float(attack.get("tpre", config.get("attack_tpre", 0.0)))
    duration = float(attack.get("tatk", config.get("attack_tatk", 0.0)))
    return start, start + duration


def _draw_configured_attack(ax, benchmark: dict) -> None:
    attack_name = str(benchmark.get("config", {}).get(
        "attack", benchmark.get("attack", {}).get("attack", "none"),
    ))
    if attack_name != "authority-isolation":
        return
    attack_start, attack_stop = configured_attack_window(benchmark)
    ax.axvspan(attack_start, attack_stop, color="#BDBDBD", alpha=0.35, label="Isolation window", zorder=0)
    ax.axvline(attack_start, color="#757575", linestyle="--", linewidth=0.8, alpha=0.6)
    ax.axvline(attack_stop, color="#757575", linestyle="--", linewidth=0.8, alpha=0.6)
    ax.text((attack_start + attack_stop) / 2, 0.95, f"Authority isolation ({attack_stop - attack_start:.0f}s)",
            transform=ax.get_xaxis_transform(), ha="center", va="top", fontsize=9, fontweight="bold",
            bbox={"facecolor": "white", "edgecolor": "#9E9E9E", "alpha": 0.85, "pad": 2})


def confirmation_tps_timeline(rows: list[dict], output: Path) -> None:
    """Plot phase-safe 20-second confirmation TPS without boundary smoothing."""
    import matplotlib.pyplot as plt
    runs = valid_isolation_runs(rows)
    if not runs:
        return
    bin_width = 20.0
    per_routing: dict[str, dict[float, list[float]]] = defaultdict(lambda: defaultdict(list))
    phases: dict[float, str] = {}
    for row, benchmark in runs:
        routing = str(row.get("param.routing", benchmark.get("config", {}).get("routing", "unknown")))
        events = load_jsonl(Path(row["run_dir"]) / "payment.log")
        timing = benchmark.get("timing", {})
        start = float(timing.get("traffic_started_at", 0.0))
        traffic_end = float(timing.get("traffic_ended_at", start)) - start
        confirmation_times = [
            float(event["time"]) - start
            for event in events
            if event.get("event") == "confirmation_created" and "time" in event
        ]
        for bin_start, bin_end, phase in _timeline_bins(
            benchmark, traffic_end, bin_width,
        ):
            center = round((bin_start + bin_end) / 2.0, 6)
            confirmed = sum(bin_start <= timestamp < bin_end for timestamp in confirmation_times)
            per_routing[routing][center].append(confirmed / bin_width)
            phases[center] = phase
    figure_rows = []
    fig, ax = plt.subplots(figsize=(10, 4.2))
    styles = {"epidemic": "-", "prophet": "--", "spray-and-wait": ":"}
    markers = {"epidemic": "o", "prophet": "s", "spray-and-wait": "^"}
    for routing in sorted(per_routing):
        times = sorted(per_routing[routing])
        triples = [bootstrap_mean_ci(per_routing[routing][time_s]) for time_s in times]
        means, lows, highs = zip(*triples)
        figure_rows.extend({"routing": routing, "time_s": time_s, "confirmed_tps_mean": mean,
                            "confirmed_tps_ci_low": low, "confirmed_tps_ci_high": high,
                            "phase": phases.get(time_s), "bin_width_s": bin_width,
                            "runs": len(per_routing[routing][time_s])}
                           for time_s, mean, low, high in zip(times, means, lows, highs))
        ax.step(times, means, where="mid", color=ROUTING_COLORS.get(routing),
                linestyle=styles.get(routing, "-"), marker=markers.get(routing, "o"),
                markevery=max(1, len(times) // 20), markersize=3, linewidth=1.8,
                label=routing.replace("-", " ").title())
        ax.fill_between(times, lows, highs, step="mid", color=ROUTING_COLORS.get(routing), alpha=0.14)
    _draw_configured_attack(ax, runs[0][1])
    ax.set(xlabel="Time since traffic start (s)", ylabel="Confirmed TPS")
    ax.set_ylim(bottom=0.0)
    _style(ax); ax.legend(loc="upper right", fontsize=8)
    write_csv(output / "confirmation_tps_timeline.csv", figure_rows)
    _save(fig, output, "confirmation_tps_timeline")

def confirmation_tps_comparison(rows: list[dict], output: Path) -> None:
    """Overlay measured confirmation TPS without an offered-load reference."""
    import matplotlib.pyplot as plt

    runs = valid_isolation_runs(rows)
    if not runs:
        return
    window_s = 40.0
    sample_interval_s = 10.0
    half_window_s = window_s / 2.0
    per_routing: dict[str, dict[float, list[float]]] = defaultdict(lambda: defaultdict(list))
    for row, benchmark in runs:
        routing = str(row.get("param.routing", benchmark.get("config", {}).get("routing", "unknown")))
        events = load_jsonl(Path(row["run_dir"]) / "payment.log")
        timing = benchmark.get("timing", {})
        start = float(timing.get("traffic_started_at", 0.0))
        traffic_end = float(timing.get("traffic_ended_at", start)) - start
        confirmation_times = [
            float(event["time"]) - start
            for event in events
            if event.get("event") == "confirmation_created" and "time" in event
        ]
        time_s = half_window_s
        while time_s <= traffic_end - half_window_s + 1e-9:
            confirmed = sum(time_s - half_window_s <= timestamp < time_s + half_window_s
                            for timestamp in confirmation_times)
            per_routing[routing][round(time_s, 6)].append(confirmed / window_s)
            time_s += sample_interval_s

    figure_rows = []
    fig, ax = plt.subplots(figsize=(8.2, 4.4))
    markers = {"epidemic": "o", "prophet": "s", "spray-and-wait": "^"}
    for routing in sorted(per_routing):
        times = sorted(per_routing[routing])
        means = [statistics.mean(per_routing[routing][time_s]) for time_s in times]
        figure_rows.extend({
            "routing": routing, "time_s": time_s, "rolling_confirmed_tps": mean,
            "window_s": window_s, "sample_interval_s": sample_interval_s,
            "runs": len(per_routing[routing][time_s]),
        } for time_s, mean in zip(times, means))
        ax.plot(times, means, color=ROUTING_COLORS.get(routing), marker=markers.get(routing, "o"),
                markevery=4, markersize=3.6, linewidth=2.1,
                label=routing.replace("-", " ").title())
    _draw_configured_attack(ax, runs[0][1])
    ax.set(xlabel="Time since traffic start (s)", ylabel="Confirmed TPS")
    ax.set_ylim(bottom=0.0)
    _style(ax); ax.legend(loc="upper right", fontsize=8, ncol=2)
    write_csv(output / "authority_isolation_confirmation_tps_comparison.csv", figure_rows)
    _save(fig, output, "authority_isolation_confirmation_tps_comparison")


def latency_timeline(rows: list[dict], output: Path) -> None:
    """Plot fixed-horizon cohort latency and expose censoring as yield.

    Median and p95 use only confirmations observed within the common horizon.
    Unconfirmed payments are reported through the fixed-horizon confirmation
    yield rather than being assigned an artificial latency at the horizon.
    """
    import matplotlib.pyplot as plt
    runs = valid_isolation_runs(rows)
    if not runs:
        return
    bin_width = 20.0
    per_routing: dict[str, dict[float, list[dict]]] = defaultdict(lambda: defaultdict(list))
    phases: dict[float, str] = {}
    for row, benchmark in runs:
        routing = str(row.get("param.routing", benchmark.get("config", {}).get("routing", "unknown")))
        events = load_jsonl(Path(row["run_dir"]) / "payment.log")
        timing = benchmark.get("timing", {})
        start = float(timing.get("traffic_started_at", 0.0))
        traffic_end = float(timing.get("traffic_ended_at", start)) - start
        observation_end = float(timing.get(
            "settle_ended_at", benchmark.get("timing", {}).get("ended_at", start),
        ))
        followup = float(timing.get(
            "settle_time_s", benchmark.get("config", {}).get("settle_time", 0.0),
        ))
        if followup <= 0:
            continue
        created = {str(event["order_id"]): float(event["time"]) for event in events
                   if event.get("event") == "payment_created" and "order_id" in event and "time" in event}
        completed_at = {
            str(event["order_id"]): float(event["time"])
            for event in events
            if event.get("event") == "confirmation_created" and "order_id" in event and "time" in event
        }
        for bin_start, bin_end, phase in _timeline_bins(
            benchmark, traffic_end, bin_width,
        ):
            absolute_end = start + bin_end
            if absolute_end + followup > observation_end + 1e-6:
                continue
            completed_durations: list[float] = []
            created_count = 0
            confirmed = 0
            for order_id, created_at in created.items():
                relative_created = created_at - start
                if not bin_start <= relative_created < bin_end:
                    continue
                created_count += 1
                finished_at = completed_at.get(order_id)
                latency = math.inf if finished_at is None else max(0.0, finished_at - created_at)
                if latency <= followup:
                    completed_durations.append(latency)
                    confirmed += 1
            if not created_count:
                continue
            center = round((bin_start + bin_end) / 2.0, 6)
            per_routing[routing][center].append({
                "median": statistics.median(completed_durations) if completed_durations else math.nan,
                "p95": _percentile(completed_durations, 0.95),
                "created": created_count,
                "confirmed": confirmed,
                "followup": followup,
            })
            phases[center] = phase
    figure_rows = []
    fig, axes = plt.subplots(1, len(per_routing), figsize=(5.6 * len(per_routing), 3.8), sharey=True)
    axes = [axes] if len(per_routing) == 1 else axes
    for ax, routing in zip(axes, sorted(per_routing)):
        times = sorted(per_routing[routing])
        medians = [statistics.mean(item["median"] for item in per_routing[routing][time_s]) for time_s in times]
        p95s = [statistics.mean(item["p95"] for item in per_routing[routing][time_s]) for time_s in times]
        yields = []
        for time_s, median, p95 in zip(times, medians, p95s):
            items = per_routing[routing][time_s]
            created_count = sum(int(item["created"]) for item in items)
            confirmed_count = sum(int(item["confirmed"]) for item in items)
            confirmation_yield = 100.0 * confirmed_count / created_count
            yields.append(confirmation_yield)
            figure_rows.append({
                "routing": routing,
                "payment_created_time_s": time_s,
                "phase": phases.get(time_s),
                "bin_width_s": bin_width,
                "fixed_followup_s": items[0]["followup"],
                "median_confirmed_time_s": median,
                "p95_confirmed_time_s": p95,
                "payments_created": created_count,
                "payments_confirmed_within_horizon": confirmed_count,
                "payments_censored_at_horizon": created_count - confirmed_count,
                "confirmation_yield_percent": confirmation_yield,
                "runs": len(items),
            })
        color = ROUTING_COLORS.get(routing)
        ax.plot(times, medians, "o-", color=color, ms=3, label="Median")
        ax.plot(times, p95s, "s--", color=color, ms=3, label="p95")
        _draw_configured_attack(ax, runs[0][1])
        ax.set_title(routing.replace("-", " ").title())
        ax.set(xlabel="Payment creation time (s)",
               ylabel="Time to quorum for confirmed payments (s)")
        ax.set_ylim(bottom=0.0); _style(ax)
        yield_ax = ax.twinx()
        yield_ax.plot(times, yields, color="#616161", linestyle=":", linewidth=1.2,
                      label="Confirmed within horizon")
        yield_ax.set_ylabel("Fixed-horizon confirmation yield (%)", color="#616161")
        yield_ax.set_ylim(0.0, 105.0)
        yield_ax.tick_params(axis="y", colors="#616161")
        lines, labels = ax.get_legend_handles_labels()
        yield_lines, yield_labels = yield_ax.get_legend_handles_labels()
        ax.legend(lines + yield_lines, labels + yield_labels, loc="upper left", fontsize=8)
    write_csv(output / "latency_timeline.csv", figure_rows)
    _save(fig, output, "latency_timeline")

def latency_comparison(output: Path) -> None:
    """Overlay only the measured median latency for all routing protocols."""
    import matplotlib.pyplot as plt

    source = output / "latency_timeline.csv"
    if not source.exists():
        return
    with source.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    per_routing: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        try:
            row["payment_created_time_s"] = float(row["payment_created_time_s"])
            row["median_confirmed_time_s"] = float(row["median_confirmed_time_s"])
        except (KeyError, TypeError, ValueError):
            continue
        per_routing[str(row.get("routing", "unknown"))].append(row)
    if not per_routing:
        return
    fig, ax = plt.subplots(figsize=(8.2, 4.4))
    markers = {"epidemic": "o", "prophet": "s", "spray-and-wait": "^"}
    for routing in sorted(per_routing):
        values = sorted(per_routing[routing], key=lambda row: row["payment_created_time_s"])
        ax.plot([row["payment_created_time_s"] for row in values],
                [row["median_confirmed_time_s"] for row in values],
                color=ROUTING_COLORS.get(routing), marker=markers.get(routing, "o"),
                markevery=2, markersize=3.6, linewidth=2.1,
                label=routing.replace("-", " ").title())
    first = next(iter(per_routing.values()))
    attack_start = next((float(row["payment_created_time_s"]) - 10.0 for row in first
                         if row.get("phase") == "during"), None)
    attack_stop = next((float(row["payment_created_time_s"]) + 10.0 for row in reversed(first)
                        if row.get("phase") == "during"), None)
    if attack_start is not None and attack_stop is not None:
        ax.axvspan(attack_start, attack_stop, color="#BDBDBD", alpha=0.35,
                   label="Isolation window", zorder=0)
        ax.axvline(attack_start, color="#757575", linestyle="--", linewidth=0.8, alpha=0.6)
        ax.axvline(attack_stop, color="#757575", linestyle="--", linewidth=0.8, alpha=0.6)
    ax.set(xlabel="Payment creation time (s)",
           ylabel="Median time to quorum for confirmed payments (s)")
    # Pin the label to the primary axes: the isolation band is also represented
    # in the legend, and tight-layout otherwise can shift this label right.
    ax.xaxis.set_label_coords(0.5, -0.09)
    ax.set_ylim(bottom=0.0)
    _style(ax); ax.legend(loc="upper left", fontsize=8, ncol=2)
    _save(fig, output, "authority_isolation_latency_comparison")


def outstanding_backlog_timeline(rows: list[dict], output: Path) -> None:
    """Plot created minus confirmed payments through the settle interval."""
    import matplotlib.pyplot as plt
    runs = valid_isolation_runs(rows)
    if not runs:
        return
    bin_width = 20.0
    per_routing: dict[str, dict[float, list[float]]] = defaultdict(lambda: defaultdict(list))
    traffic_end_by_routing: dict[str, list[float]] = defaultdict(list)
    for row, benchmark in runs:
        routing = str(row.get("param.routing", benchmark.get("config", {}).get("routing", "unknown")))
        events = load_jsonl(Path(row["run_dir"]) / "payment.log")
        timing = benchmark.get("timing", {})
        start = float(timing.get("traffic_started_at", 0.0))
        traffic_end = float(timing.get("traffic_ended_at", start)) - start
        observation_end = float(timing.get("settle_ended_at", timing.get("ended_at", start))) - start
        traffic_end_by_routing[routing].append(traffic_end)
        created_times = sorted(float(event["time"]) - start for event in events
                               if event.get("event") == "payment_created" and "time" in event)
        confirmed_times = sorted(float(event["time"]) - start for event in events
                                 if event.get("event") == "confirmation_created" and "time" in event)
        time_s = bin_width
        while time_s <= observation_end + 1e-9:
            created_count = sum(timestamp <= time_s for timestamp in created_times)
            confirmed_count = sum(timestamp <= time_s for timestamp in confirmed_times)
            per_routing[routing][round(time_s, 6)].append(float(created_count - confirmed_count))
            time_s += bin_width
    figure_rows = []
    fig, ax = plt.subplots(figsize=(10, 4.2))
    for routing in sorted(per_routing):
        times = sorted(per_routing[routing])
        triples = [bootstrap_mean_ci(per_routing[routing][time_s]) for time_s in times]
        means, lows, highs = zip(*triples)
        figure_rows.extend({
            "routing": routing,
            "time_s": time_s,
            "outstanding_payments_mean": mean,
            "outstanding_ci_low": low,
            "outstanding_ci_high": high,
            "runs": len(per_routing[routing][time_s]),
        } for time_s, mean, low, high in zip(times, means, lows, highs))
        ax.plot(times, means, color=ROUTING_COLORS.get(routing), linewidth=1.8,
                label=routing.replace("-", " ").title())
        ax.fill_between(times, lows, highs, color=ROUTING_COLORS.get(routing), alpha=0.14)
    _draw_configured_attack(ax, runs[0][1])
    traffic_ends = [value for values in traffic_end_by_routing.values() for value in values]
    if traffic_ends:
        traffic_end = statistics.mean(traffic_ends)
        ax.axvline(traffic_end, color="#424242", linestyle="-.", linewidth=1.1,
                   label="Payment submission ends")
    ax.set(xlabel="Time since traffic start (s)", ylabel="Outstanding payments (created - confirmed)")
    ax.set_ylim(bottom=0.0); _style(ax); ax.legend(loc="upper left", fontsize=8)
    write_csv(output / "outstanding_backlog_timeline.csv", figure_rows)
    _save(fig, output, "outstanding_backlog_timeline")


def network_timeline(rows: list[dict], output: Path, *, isolated_only: bool = False) -> None:
    import matplotlib.pyplot as plt
    selected = representative_runs(rows)
    if not selected:
        return
    out = []
    fig, axes = plt.subplots(1, len(selected), figsize=(5.2 * len(selected), 3.6), sharey=False)
    axes = [axes] if len(selected) == 1 else axes
    for ax, routing in zip(axes, sorted(selected)):
        row, benchmark = selected[routing]
        targets = set(benchmark.get("attack", {}).get("targets", []))
        samples: dict[str, list[dict]] = defaultdict(list)
        for item in load_jsonl(Path(row["run_dir"]) / "network_raw.jsonl"):
            node = str(item.get("node"))
            if not isolated_only or node in targets:
                samples[node].append(item)
        grouped = defaultdict(lambda: {"tx_bytes_per_second": 0.0, "rx_bytes_per_second": 0.0})
        for values in samples.values():
            values.sort(key=lambda item: float(item.get("time", 0)))
            for first, last in zip(values, values[1:]):
                duration = float(last["time"]) - float(first["time"])
                if duration > 0:
                    key = round(float(last["time"]))
                    grouped[key]["tx_bytes_per_second"] += max(int(last["tx_bytes"]) - int(first["tx_bytes"]), 0) / duration
                    grouped[key]["rx_bytes_per_second"] += max(int(last["rx_bytes"]) - int(first["rx_bytes"]), 0) / duration
        if not grouped:
            continue
        start = benchmark.get("timing", {}).get("traffic_started_at", min(grouped))
        values = [{"routing": routing, "time_s": time_s - start, **rates} for time_s, rates in sorted(grouped.items())]
        out.extend(values)
        ax.plot([item["time_s"] for item in values], [item["tx_bytes_per_second"] / 1000 for item in values], color="#1E88E5", label="TX")
        ax.plot([item["time_s"] for item in values], [item["rx_bytes_per_second"] / 1000 for item in values], color="#E53935", label="RX")
        _draw_configured_attack(ax, benchmark)
        label = "Isolated authority throughput (KB/s)" if isolated_only else "Network throughput (KB/s)"
        ax.set_title(routing.replace("-", " ").title())
        ax.set(xlabel="Time (s)", ylabel=label); _style(ax)
        ax.legend(loc="upper right", fontsize=8)
    if not out:
        return
    filename = "isolated_authority_timeline" if isolated_only else "network_timeline"
    write_csv(output / f"{filename}.csv", out)
    _save(fig, output, filename)


def recovery_figure(rows: list[dict], output: Path) -> None:
    import matplotlib.pyplot as plt
    measures = ["time_to_recover_90_percent_three_bins_s", "backlog_at_restoration", "attack_window_eventual_confirmation_percent"]
    data = aggregate(rows, ["param.routing", "actual_reachable_power"], measures)
    write_csv(output / "recovery.csv", data)
    fig, axes = plt.subplots(1, 3, figsize=(13, 4))
    for ax, measure, title in zip(axes, measures, ["90% recovery time", "Backlog at restoration", "Eventual attack-cohort confirmation"]):
        for routing in sorted({str(row["param.routing"]) for row in data}):
            points = sorted((row for row in data if row["param.routing"] == routing), key=lambda row: float(row["actual_reachable_power"]))
            ax.plot([row["actual_reachable_power"] for row in points], [row[measure] for row in points], "o-", label=routing, color=ROUTING_COLORS.get(routing))
        ax.axvline(2 / 3, ls="--", color="black"); ax.set_xlabel("Reachable power"); _style(ax)
    axes[0].set_ylabel("Seconds"); axes[1].set_ylabel("Payments"); axes[2].set_ylabel("Percent")
    axes[-1].legend(fontsize=8); _save(fig, output, "recovery")


def count_vs_power(rows: list[dict], output: Path) -> None:
    import matplotlib.pyplot as plt
    data = [row for row in rows if isinstance(row.get("payment_confirmation_rate_percent"), (int, float))]
    write_csv(output / "count_vs_power.csv", data)
    fig, axes = plt.subplots(1, 2, figsize=(9, 4), sharey=True)
    for routing in sorted({str(row.get("param.routing")) for row in data}):
        points = [row for row in data if row.get("param.routing") == routing]
        axes[0].scatter([row.get("reachable_authority_count") for row in points], [row["payment_confirmation_rate_percent"] for row in points], label=routing, alpha=0.75, color=ROUTING_COLORS.get(routing))
        axes[1].scatter([row.get("actual_reachable_power") for row in points], [row["payment_confirmation_rate_percent"] for row in points], label=routing, alpha=0.75, color=ROUTING_COLORS.get(routing))
    axes[0].set_xlabel("Reachable authority count"); axes[1].set_xlabel("Reachable voting power")
    axes[0].set_ylabel("Confirmation rate (%)"); axes[1].axvline(2 / 3, ls="--", color="black")
    for ax in axes: _style(ax)
    axes[-1].legend(fontsize=8); _save(fig, output, "count_vs_power")


def grouped_validation(rows: list[dict], output: Path, dimension: str, name: str, xlabel: str) -> None:
    import matplotlib.pyplot as plt
    data = aggregate(rows, [dimension, "actual_reachable_power"], ["payment_confirmation_rate_percent"])
    write_csv(output / f"{name}.csv", data)
    fig, ax = plt.subplots(figsize=(6, 4))
    for value in sorted({str(row[dimension]) for row in data}):
        points = sorted((row for row in data if str(row[dimension]) == value), key=lambda row: float(row["actual_reachable_power"]))
        ax.plot([row["actual_reachable_power"] for row in points], [row["payment_confirmation_rate_percent"] for row in points], "o-", label=value)
    ax.axvline(2 / 3, ls="--", color="black"); ax.set_xlabel("Actual reachable voting power")
    ax.set_ylabel("Confirmation rate (%)"); ax.legend(title=xlabel, fontsize=8); _style(ax); _save(fig, output, name)


def tables(rows: list[dict], output: Path) -> None:
    funnel_rows, validation_rows = [], []
    for row in rows:
        run_dir = Path(str(row.get("run_dir", "")))
        benchmark = load_json(run_dir / "benchmark.json", {})
        attack = benchmark.get("attack", {})
        for phase, phase_data in benchmark.get("payment_metrics", {}).get("post_attack_funnel", {}).get("cohorts_by_created_phase", {}).items():
            funnel_rows.append({"run_id": row.get("run_id"), "routing": row.get("param.routing"), "phase": phase,
                                "actual_reachable_power": row.get("actual_reachable_power"), **phase_data.get("totals", {})})
        validation_rows.append({
            "run_id": row.get("run_id"), "exit_code": row.get("exit_code"), "targets": attack.get("targets"),
            "requested_power": attack.get("requested_reachable_power"), "actual_power": attack.get("actual_reachable_power"),
            "weight_epoch": attack.get("pre_attack_weight_epoch"), "mode": attack.get("isolation_mode"),
            "installed_rules": (attack.get("isolation_installation") or {}).get("installed_rules"),
            "drop_packets": (attack.get("isolation_rule_counters") or {}).get("totals", {}).get("drop_packets"),
            "pre_probe_success": (attack.get("connectivity_probes") or {}).get("pre", {}).get("succeeded"),
            "during_probe_success": (attack.get("connectivity_probes") or {}).get("during", {}).get("succeeded"),
            "post_probe_success": (attack.get("connectivity_probes") or {}).get("post", {}).get("succeeded"),
            "cleanup_success": (attack.get("isolation_cleanup") or {}).get("cleanup_success"),
            "validation_success": attack.get("attack_validation_success"),
        })
    for name, data in [("phase_funnel_table", funnel_rows), ("attack_validation_table", validation_rows)]:
        write_csv(output / f"{name}.csv", data); write_markdown(output / f"{name}.md", data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, nargs="+", help="One or more matrix summary.json files.")
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    rows = []
    for summary in args.summary:
        loaded = load_json(summary, [])
        if not isinstance(loaded, list):
            parser.error(f"{summary} must contain a JSON list")
        rows.extend(loaded)
    normalized = []
    for original in rows:
        row = dict(original)
        if row.get("param.attack") == "none":
            row.setdefault("actual_reachable_power", 1.0)
            if row.get("actual_reachable_power") is None:
                row["actual_reachable_power"] = 1.0
            row["requested_reachable_power"] = 1.0
            row["isolation_mode"] = "no_attack"
            row["reachable_authority_count"] = row.get("param.authorities")
        normalized.append(row)
    rows = normalized
    plot_rows = [
        row for row in rows
        if isinstance(row.get("actual_reachable_power"), (int, float))
    ]
    args.output.mkdir(parents=True, exist_ok=True)
    confirmation_tps_timeline(plot_rows, args.output)
    confirmation_tps_comparison(plot_rows, args.output)
    latency_timeline(plot_rows, args.output)
    latency_comparison(args.output)
    outstanding_backlog_timeline(plot_rows, args.output)
    network_timeline(plot_rows, args.output)
    network_timeline(plot_rows, args.output, isolated_only=True)
    tables(rows, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
