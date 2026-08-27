#!/usr/bin/env python3
"""Create cohort-centred figures for measured targeted-load benchmarks.

The figures deliberately avoid cumulative counters and aggregate radio traffic.
They show (1) the pressure applied by the attack and the resulting confirmation
rate, (2) normal-payment outcomes by phase, and (3) the payment pipeline
survival for normal payments created while the attack is active.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


COLORS = {"epidemic": "#0072B2", "spray-and-wait": "#D55E00", "prophet": "#009E73"}
LABELS = {"epidemic": "Epidemic", "spray-and-wait": "Spray-and-Wait", "prophet": "PRoPHET"}
MARKERS = {"epidemic": "o", "spray-and-wait": "^", "prophet": "s"}
STAGES = [
    ("created", "Created"),
    ("payment_payload_delivered", "Delivered\nto authority"),
    ("authority_signed_transfer", "Authority\nsigned"),
    ("confirmation_created", "Confirmed"),
    ("payment_accepted", "Accepted"),
]


def read_json(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def read_events(path: Path):
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def routing_name(config: dict, run_dir: Path) -> str:
    value = str(config.get("routing", config.get("param.routing", ""))).lower()
    if value in LABELS:
        return value
    name = run_dir.name.lower()
    if "prophet" in name:
        return "prophet"
    if "snw" in name or "spray" in name:
        return "spray-and-wait"
    return "epidemic"


def analyse(run_dir: Path, bin_seconds: int) -> dict:
    config = read_json(run_dir / "benchmark_config.json")
    events = read_events(run_dir / "payment.log")
    route = routing_name(config, run_dir)
    started = next(e for e in events if e.get("event") == "attack_started")
    t0 = float(started["time"]) - float(started["tpre"])
    a0, a1 = float(started["time"]), float(started["time"]) + float(started["tatk"])
    planned_traffic_end = t0 + float(started["tpre"]) + float(started["tatk"]) + float(started["tpost"])

    created = {}
    stage_ids = defaultdict(set)
    confirmed_at = {}
    attack_keys = []
    for e in events:
        kind = e.get("event")
        if kind == "attack_payment_created":
            attack_keys.append((e.get("sender"), e.get("recipient"), float(e["time"])))
        oid = e.get("order_id")
        if kind == "payment_created" and oid:
            created[oid] = e
        if kind in {name for name, _ in STAGES[1:]} and oid:
            stage_ids[kind].add(oid)
            if kind == "confirmation_created":
                confirmed_at[oid] = float(e["time"])
    # Some benchmark runs stop payment creation earlier than their nominal
    # tpost duration. Crop at that measured endpoint, never at settle time.
    last_creation = max((float(event["time"]) for event in created.values()), default=planned_traffic_end)
    traffic_end = min(planned_traffic_end, last_creation)

    # The injector's event omits order_id, but its endpoint pair and timestamp
    # match the corresponding payment_created event a few milliseconds earlier.
    # Match each injection once, using the nearest creation within 0.5 s.  This
    # separates attack traffic from the normal workload without fabricating data.
    by_pair = defaultdict(list)
    for oid, event in created.items():
        by_pair[(event.get("sender"), event.get("recipient"))].append((float(event["time"]), oid))
    attack_ids = set()
    for sender, recipient, when in attack_keys:
        choices = [(abs(time - when), oid) for time, oid in by_pair[(sender, recipient)] if oid not in attack_ids and abs(time - when) <= 0.5]
        if choices:
            attack_ids.add(min(choices)[1])
    normal_ids = set(created) - attack_ids
    phase_bounds = {"Before": (t0, a0), "During": (a0, a1), "After": (a1, traffic_end)}
    phase_stats = {}
    phase_latencies = {}
    for phase, (lo, hi) in phase_bounds.items():
        ids = {oid for oid in normal_ids if lo <= float(created[oid]["time"]) < hi}
        confirmed = ids & stage_ids["confirmation_created"]
        latencies = [(confirmed_at[oid] - float(created[oid]["time"])) for oid in confirmed if oid in confirmed_at]
        phase_stats[phase] = {
            "n": len(ids),
            "confirmation_pct": 100 * len(confirmed) / len(ids) if ids else np.nan,
            "median_latency": float(np.median(latencies)) if latencies else np.nan,
        }
        phase_latencies[phase] = latencies

    attack_normal = {oid for oid in normal_ids if a0 <= float(created[oid]["time"]) < a1}
    funnel = [100.0]
    for stage, _ in STAGES[1:]:
        funnel.append(100 * len(attack_normal & stage_ids[stage]) / len(attack_normal) if attack_normal else np.nan)

    bins = np.arange(0, int(np.ceil(traffic_end - t0)) + bin_seconds, bin_seconds)
    counts = {"normal_created": np.zeros(len(bins) - 1), "attack_created": np.zeros(len(bins) - 1), "confirmed": np.zeros(len(bins) - 1), "all_confirmed": np.zeros(len(bins) - 1)}
    for oid, e in created.items():
        sec = float(e["time"]) - t0
        index = np.searchsorted(bins, sec, side="right") - 1
        if 0 <= index < len(counts["confirmed"]):
            counts["attack_created" if oid in attack_ids else "normal_created"][index] += 1
    for oid, when in confirmed_at.items():
        sec = when - t0
        index = np.searchsorted(bins, sec, side="right") - 1
        if 0 <= index < len(counts["confirmed"]):
            counts["all_confirmed"][index] += 1
            if oid in normal_ids:
                counts["confirmed"][index] += 1
    for key in counts:
        counts[key] /= bin_seconds

    # Traffic is sampled as cumulative interface counters.  Compute each node's
    # byte share from the first and last samples inside the measured attack.
    network_rows = []
    network_path = run_dir / "network_raw.jsonl"
    if network_path.exists():
        network_rows = read_events(network_path)
    node_samples = defaultdict(list)
    for row in network_rows:
        when = float(row.get("time", 0.0))
        if a0 <= when <= a1:
            node_samples[row.get("node", "unknown")].append(row)
    node_bytes = {}
    for node, rows in node_samples.items():
        rows.sort(key=lambda item: float(item["time"]))
        if len(rows) > 1:
            first, last = rows[0], rows[-1]
            node_bytes[node] = max(0, (float(last["tx_bytes"]) + float(last["rx_bytes"])) -
                             (float(first["tx_bytes"]) + float(first["rx_bytes"])))
    total_bytes = sum(node_bytes.values())
    node_share = {node: 100 * value / total_bytes for node, value in node_bytes.items()} if total_bytes else {}

    return {"route": route, "tpre": a0 - t0, "tatk": a1 - a0, "tpost": traffic_end - a1,
            "phase": phase_stats, "phase_latencies": phase_latencies, "funnel": funnel, "bins": bins, "counts": counts,
            "node_share": node_share, "targets": set(started.get("targets", [])), "attack_matches": len(attack_ids), "attack_events": len(attack_keys)}


def shade_attack(ax, data):
    ax.axvspan(data["tpre"], data["tpre"] + data["tatk"], color="0.65", alpha=0.25, zorder=0)
    ax.axvline(data["tpre"], color="0.45", ls="--", lw=1)
    ax.axvline(data["tpre"] + data["tatk"], color="0.45", ls="--", lw=1)


def plot_pressure(results, output: Path):
    fig, axes = plt.subplots(3, 1, figsize=(9.0, 7.5), sharex=True, constrained_layout=True)
    for ax, result in zip(axes, results):
        mids = (result["bins"][:-1] + result["bins"][1:]) / 2
        shade_attack(ax, result)
        ax.plot(mids, result["counts"]["normal_created"], color="#0072B2", lw=1.7, label="All created")
        ax.plot(mids, result["counts"]["attack_created"], color="#D55E00", lw=1.7, label="Attack submissions")
        ax.plot(mids, result["counts"]["confirmed"], color="#009E73", lw=1.9, label="Background confirmed")
        ax.set_ylabel("Payments/s")
        ax.set_title(LABELS[result["route"]], loc="left", fontsize=12, fontweight="bold")
        ax.grid(alpha=0.22)
    axes[0].legend(ncol=3, loc="upper left", fontsize=9)
    axes[-1].set_xlabel("Time since traffic start (s)")
    axes[-1].set_xlim(0, results[0]["tpre"] + results[0]["tatk"] + results[0]["tpost"])
    fig.savefig(output / "targeted_load_attack_pressure.png", dpi=220)
    plt.close(fig)


def plot_confirmation_response(results, output: Path):
    """Direct comparison of normal-workload confirmation throughput over time."""
    fig, ax = plt.subplots(figsize=(10.0, 5.3), constrained_layout=True)
    for result in results:
        mids = (result["bins"][:-1] + result["bins"][1:]) / 2
        route = result["route"]
        ax.plot(mids, result["counts"]["confirmed"], color=COLORS[route], marker=MARKERS[route],
                ms=5.5, lw=2.8, label=LABELS[route])
    attack_start = results[0]["tpre"]
    attack_stop = attack_start + results[0]["tatk"]
    ax.axvspan(attack_start, attack_stop, color="#e15759", alpha=.11, zorder=0)
    ax.axvline(attack_start, color="#e15759", ls="--", lw=1.8)
    ax.axvline(attack_stop, color="#e15759", ls="--", lw=1.8)
    midpoint = results[0]["tpre"] + results[0]["tatk"] / 2
    ax.annotate("Targeted-load phase\n(50 TPS configured)", xy=(midpoint, ax.get_ylim()[1]), xytext=(0, -8),
                textcoords="offset points", ha="center", va="top", fontsize=14, fontweight="bold", color="#c52f2f",
                bbox={"boxstyle": "round,pad=.35", "facecolor": "white", "edgecolor": "#f3a0a0", "alpha": .88})
    ax.set_xlim(0, results[0]["tpre"] + results[0]["tatk"] + results[0]["tpost"])
    ax.set_xlabel("Time since traffic start (s)", fontsize=17)
    ax.set_ylabel("Throughput", fontsize=17)
    ax.tick_params(labelsize=12, width=1.4, length=6)
    ax.grid(alpha=0.18)
    ax.legend(ncol=1, loc="upper right", fontsize=14, framealpha=.9)
    fig.savefig(output / "targeted_load_confirmed_tps_comparison.png", dpi=220)
    plt.close(fig)


def plot_total_confirmation_response(results, output: Path):
    """Aggregate completed TPS, including attack-generated payments."""
    fig, ax = plt.subplots(figsize=(10.0, 5.3), constrained_layout=True)
    for result in results:
        mids = (result["bins"][:-1] + result["bins"][1:]) / 2
        route = result["route"]
        ax.plot(mids, result["counts"]["all_confirmed"], color=COLORS[route], marker=MARKERS[route],
                ms=5.5, lw=2.8, label=LABELS[route])
    attack_start = results[0]["tpre"]
    attack_stop = attack_start + results[0]["tatk"]
    ax.axvspan(attack_start, attack_stop, color="#e15759", alpha=.11, zorder=0)
    ax.axvline(attack_start, color="#e15759", ls="--", lw=1.8)
    ax.axvline(attack_stop, color="#e15759", ls="--", lw=1.8)
    midpoint = attack_start + results[0]["tatk"] / 2
    ax.annotate("Targeted-load phase\n(50 TPS configured)", xy=(midpoint, ax.get_ylim()[1]), xytext=(0, -8),
                textcoords="offset points", ha="center", va="top", fontsize=14, fontweight="bold", color="#c52f2f",
                bbox={"boxstyle": "round,pad=.35", "facecolor": "white", "edgecolor": "#f3a0a0", "alpha": .88})
    ax.set_xlim(0, results[0]["tpre"] + results[0]["tatk"] + results[0]["tpost"])
    ax.set_xlabel("Time since traffic start (s)", fontsize=17)
    ax.set_ylabel("Throughput", fontsize=17)
    ax.tick_params(labelsize=12, width=1.4, length=6)
    ax.grid(alpha=.18)
    ax.legend(loc="upper right", fontsize=14, framealpha=.9)
    fig.savefig(output / "targeted_load_total_confirmed_tps.png", dpi=220)
    plt.close(fig)


def plot_smoothed_throughput(results, output: Path):
    """Plot 60-second rolling mean of total workload throughput with 'Throughput' Y-axis."""
    attack_start = results[0]["tpre"]
    attack_stop = attack_start + results[0]["tatk"]
    half = 3

    # Total Workload Smoothed Throughput
    fig, ax = plt.subplots(figsize=(10.0, 5.0), constrained_layout=True)
    for result in results:
        mids = (result["bins"][:-1] + result["bins"][1:]) / 2
        values = result["counts"]["all_confirmed"]
        smooth = np.array([np.mean(values[max(0, i-half):min(len(values), i+half+1)])
                           for i in range(len(values))])
        route = result["route"]
        ax.plot(mids, smooth, color=COLORS[route], lw=3.0, label=LABELS[route])
    ax.axvspan(attack_start, attack_stop, color="#e15759", alpha=.10, zorder=0)
    ax.axvline(attack_start, color="#e15759", ls="--", lw=1.5)
    ax.axvline(attack_stop, color="#e15759", ls="--", lw=1.5)
    ax.set_ylabel("Throughput", fontsize=15)
    ax.set_xlabel("Time since traffic start (s)", fontsize=15)
    ax.set_xlim(0, results[0]["tpre"] + results[0]["tatk"] + results[0]["tpost"])
    ax.tick_params(labelsize=12, width=1.4, length=6)
    ax.grid(alpha=.20)
    ax.legend(ncol=3, loc="upper right", fontsize=12, framealpha=.9)
    ax.set_title("Total Workload (60s rolling mean)", loc="left", fontsize=13, fontweight="bold")
    fig.savefig(output / "targeted_load_smoothed_total_throughput_60s.png", dpi=220)
    fig.savefig(output / "targeted_load_smoothed_throughput_60s_total.png", dpi=220)
    fig.savefig(output / "targeted_load_smoothed_throughput_60s.png", dpi=220)
    plt.close(fig)


def plot_phase_outcomes(results, output: Path):
    phases = ["Before", "During", "After"]
    x = np.arange(len(phases))
    fig, axes = plt.subplots(1, 2, figsize=(9.0, 3.6), constrained_layout=True)
    for result in results:
        route = result["route"]
        values = [result["phase"][p]["confirmation_pct"] for p in phases]
        axes[0].plot(x, values, marker=MARKERS[route], color=COLORS[route], lw=2, label=LABELS[route])
        values = [result["phase"][p]["median_latency"] for p in phases]
        axes[1].plot(x, values, marker=MARKERS[route], color=COLORS[route], lw=2, label=LABELS[route])
    for ax in axes:
        ax.set_xticks(x, phases)
        ax.grid(axis="y", alpha=0.25)
    axes[0].set_ylabel("Created-payment confirmation (%)")
    axes[1].set_ylabel("Median time to quorum (s)")
    axes[0].legend(loc="best", fontsize=9)
    fig.savefig(output / "targeted_load_phase_outcomes.png", dpi=220)
    plt.close(fig)


def plot_funnel(results, output: Path):
    x = np.arange(len(STAGES))
    fig, ax = plt.subplots(figsize=(7.4, 4.2), constrained_layout=True)
    for result in results:
        route = result["route"]
        ax.plot(x, result["funnel"], marker=MARKERS[route], color=COLORS[route], lw=2.4, ms=7, label=LABELS[route])
    ax.set_xticks(x, [label for _, label in STAGES])
    ax.set_ylim(0, 105)
    ax.set_ylabel("Attack-window payments (%)")
    ax.grid(axis="y", alpha=0.25)
    ax.legend(loc="best")
    fig.savefig(output / "targeted_load_attack_window_funnel.png", dpi=220)
    plt.close(fig)


def plot_latency_distributions(results, output: Path):
    phases = ["Before", "During", "After"]
    fig, axes = plt.subplots(1, 3, figsize=(10.4, 3.5), sharey=True, constrained_layout=True)
    for ax, result in zip(axes, results):
        values = [result["phase_latencies"][phase] for phase in phases]
        violin = ax.violinplot(values, positions=np.arange(3), showmedians=True, showextrema=False, widths=0.78)
        for body in violin["bodies"]:
            body.set_facecolor(COLORS[result["route"]])
            body.set_edgecolor("none")
            body.set_alpha(0.38)
        violin["cmedians"].set_color(COLORS[result["route"]])
        violin["cmedians"].set_linewidth(2.4)
        for i, series in enumerate(values):
            if series:
                p10, p90 = np.percentile(series, [10, 90])
                ax.vlines(i, p10, p90, color=COLORS[result["route"]], lw=1.4)
                ax.hlines([p10, p90], i - .10, i + .10, color=COLORS[result["route"]], lw=1.4)
        ax.set_xticks(np.arange(3), phases)
        ax.set_title(LABELS[result["route"]], fontsize=11, fontweight="bold")
        ax.grid(axis="y", alpha=0.25)
    axes[0].set_ylabel("Time to quorum (s)")
    fig.savefig(output / "targeted_load_latency_distributions.png", dpi=220)
    plt.close(fig)


def plot_node_share(results, output: Path):
    nodes = sorted(set().union(*(set(result["node_share"]) for result in results)))
    fig, ax = plt.subplots(figsize=(8.1, 3.9), constrained_layout=True)
    left = np.zeros(len(results))
    cmap = plt.get_cmap("tab20")
    target_handles = None
    for i, node in enumerate(nodes):
        values = np.array([result["node_share"].get(node, 0.0) for result in results])
        targets = [node in result["targets"] for result in results]
        bars = ax.barh(np.arange(len(results)), values, left=left, color=cmap(i), edgecolor="white", linewidth=.5, label=node)
        for bar, targeted in zip(bars, targets):
            if targeted:
                bar.set_hatch("///")
                bar.set_edgecolor("black")
                bar.set_linewidth(.7)
        left += values
    ax.set_yticks(np.arange(len(results)), [LABELS[result["route"]] for result in results])
    ax.invert_yaxis()
    ax.set_xlim(0, 100)
    ax.set_xlabel("Share of attack-window aggregate TX + RX bytes (%)")
    ax.grid(axis="x", alpha=0.25)
    ax.legend(title="Node (hatched = targeted)", ncol=5, loc="upper center", bbox_to_anchor=(.5, -0.22), fontsize=8, title_fontsize=8)
    fig.savefig(output / "targeted_load_node_traffic_share.png", dpi=220)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input_root", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--bin-seconds", type=int, default=10)
    args = parser.parse_args()
    runs = sorted(p.parent for p in args.input_root.rglob("payment.log"))
    if not runs:
        raise SystemExit("No payment.log files found")
    results = sorted((analyse(run, args.bin_seconds) for run in runs), key=lambda item: ["epidemic", "spray-and-wait", "prophet"].index(item["route"]))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    plot_pressure(results, args.output_dir)
    plot_confirmation_response(results, args.output_dir)
    plot_total_confirmation_response(results, args.output_dir)
    plot_smoothed_throughput(results, args.output_dir)
    plot_phase_outcomes(results, args.output_dir)
    plot_funnel(results, args.output_dir)
    plot_latency_distributions(results, args.output_dir)
    plot_node_share(results, args.output_dir)
    for result in results:
        print(f"{LABELS[result['route']]}: matched {result['attack_matches']}/{result['attack_events']} attack-payment submissions")


if __name__ == "__main__":
    main()
