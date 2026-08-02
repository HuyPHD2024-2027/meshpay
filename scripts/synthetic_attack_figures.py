#!/usr/bin/env python3
"""Shared deterministic models and plots for synthetic MeshPay attack figures."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any, Mapping

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np


SYNTHETIC_NOTE = "Synthetic hypothesis for figure drafting only; not benchmark output."
ROUTINGS = ("epidemic", "spray-and-wait", "prophet")
ROUTING_STYLES = {
    "epidemic": {"label": "Epidemic", "color": "#0072B2", "marker": "o", "linestyle": "-"},
    "spray-and-wait": {"label": "Spray-and-Wait", "color": "#D55E00", "marker": "^", "linestyle": ":"},
    "prophet": {"label": "PRoPHET", "color": "#009E73", "marker": "s", "linestyle": "--"},
}


def validate_timing(duration: float, attack_start: float, attack_stop: float, bin_width: float) -> None:
    if duration <= 0 or bin_width <= 0:
        raise ValueError("duration and bin width must be positive")
    if not 0 <= attack_start < attack_stop <= duration:
        raise ValueError("expected 0 <= attack-start < attack-stop <= duration")


def phase_safe_bins(
    duration: float,
    attack_start: float,
    attack_stop: float,
    bin_width: float,
) -> list[tuple[float, float, float, str]]:
    """Return full bins that never cross before/during/after boundaries."""
    validate_timing(duration, attack_start, attack_stop, bin_width)
    bins: list[tuple[float, float, float, str]] = []
    for phase, phase_start, phase_stop in (
        ("before", 0.0, attack_start),
        ("during", attack_start, attack_stop),
        ("recovery", attack_stop, duration),
    ):
        start = phase_start
        while start + bin_width <= phase_stop + 1e-9:
            stop = start + bin_width
            bins.append((start, stop, (start + stop) / 2.0, phase))
            start = stop
    return bins


def _normalized_exponential(elapsed: float, horizon: float, tau: float) -> float:
    if horizon <= 0:
        return 1.0
    if tau <= 0:
        return min(max(elapsed / horizon, 0.0), 1.0)
    numerator = 1.0 - math.exp(-max(elapsed, 0.0) / tau)
    denominator = 1.0 - math.exp(-horizon / tau)
    return min(max(numerator / denominator, 0.0), 1.0)


def base_series(
    bins: list[tuple[float, float, float, str]],
    model: Mapping[str, float],
    attack_start: float,
    attack_stop: float,
    duration: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Create smooth attack-specific TPS and median-latency anchor curves."""
    attack_horizon = max(attack_stop - attack_start, 1.0)
    recovery_horizon = max(duration - attack_stop, 1.0)
    tps: list[float] = []
    latency: list[float] = []
    for _start, _stop, center, phase in bins:
        if phase == "before":
            # A small deterministic wave avoids an implausibly flat baseline.
            wave = math.sin(center / 37.0)
            tps.append(float(model["pre_tps"]) + 0.035 * wave)
            latency.append(max(0.0, float(model["pre_latency_s"]) + 0.05 * wave))
            continue
        if phase == "during":
            progress = _normalized_exponential(
                center - attack_start,
                attack_horizon - (bins[0][1] - bins[0][0]) / 2.0,
                float(model["attack_tau_s"]),
            )
            tps.append(float(model["pre_tps"]) + (float(model["attack_tps"]) - float(model["pre_tps"])) * progress)
            latency.append(float(model["pre_latency_s"]) + (float(model["attack_latency_s"]) - float(model["pre_latency_s"])) * progress)
            continue
        progress = _normalized_exponential(
            center - attack_stop,
            recovery_horizon - (bins[0][1] - bins[0][0]) / 2.0,
            float(model["recovery_tau_s"]),
        )
        tps.append(float(model["attack_tps"]) + (float(model["recovery_tps"]) - float(model["attack_tps"])) * progress)
        latency.append(float(model["attack_latency_s"]) + (float(model["recovery_latency_s"]) - float(model["attack_latency_s"])) * progress)
    return np.asarray(tps, dtype=float), np.asarray(latency, dtype=float)


def generate_samples(
    bins: list[tuple[float, float, float, str]],
    models: Mapping[str, Mapping[str, float]],
    *,
    duration: float,
    attack_start: float,
    attack_stop: float,
    payment_rate: float,
    runs: int,
    seed: int,
) -> dict[str, dict[str, np.ndarray]]:
    if runs <= 0:
        raise ValueError("runs must be positive")
    if payment_rate <= 0:
        raise ValueError("payment rate must be positive")
    results: dict[str, dict[str, np.ndarray]] = {}
    for routing_index, routing in enumerate(ROUTINGS):
        model = models[routing]
        base_tps, base_latency = base_series(bins, model, attack_start, attack_stop, duration)
        rng = np.random.default_rng(seed + routing_index * 1009)
        tps_runs: list[np.ndarray] = []
        median_runs: list[np.ndarray] = []
        for _run_index in range(runs):
            tps_noise = np.zeros(len(bins), dtype=float)
            latency_noise = np.zeros(len(bins), dtype=float)
            for index in range(len(bins)):
                previous_tps = tps_noise[index - 1] if index else 0.0
                previous_latency = latency_noise[index - 1] if index else 0.0
                tps_noise[index] = 0.65 * previous_tps + rng.normal(0.0, 0.085)
                latency_noise[index] = 0.60 * previous_latency + rng.normal(0.0, 0.035)
            sampled_tps = np.clip(base_tps + tps_noise, 0.0, payment_rate)
            sampled_latency = np.clip(base_latency * (1.0 + latency_noise), 0.0, 30.0)
            tps_runs.append(sampled_tps)
            median_runs.append(sampled_latency)
        tps_values = np.vstack(tps_runs)
        median_values = np.vstack(median_runs)
        p95_values = np.minimum(
            30.0,
            median_values + np.maximum(1.5, 0.55 * median_values),
        )
        results[routing] = {
            "tps": tps_values,
            "median_latency_s": median_values,
            "p95_latency_s": p95_values,
        }
    return results


def mean_ci(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mean = values.mean(axis=0)
    if values.shape[0] <= 1:
        return mean, np.zeros_like(mean)
    ci = 1.96 * values.std(axis=0, ddof=0) / math.sqrt(values.shape[0])
    return mean, ci


def phase_summary(
    bins: list[tuple[float, float, float, str]],
    results: Mapping[str, Mapping[str, np.ndarray]],
) -> dict[str, dict[str, dict[str, float]]]:
    phases = ("before", "during", "recovery")
    summary: dict[str, dict[str, dict[str, float]]] = {}
    for routing in ROUTINGS:
        summary[routing] = {}
        for phase in phases:
            indices = [index for index, item in enumerate(bins) if item[3] == phase]
            metrics: dict[str, float] = {}
            for metric in ("tps", "median_latency_s", "p95_latency_s"):
                values = results[routing][metric][:, indices]
                run_means = values.mean(axis=1)
                metrics[f"mean_{metric}"] = round(float(run_means.mean()), 3)
                metrics[f"ci95_{metric}"] = round(
                    float(1.96 * run_means.std(ddof=0) / math.sqrt(len(run_means))),
                    3,
                )
            summary[routing][phase] = metrics
    return summary


def write_long_csv(
    path: Path,
    *,
    attack_type: str,
    severity_name: str,
    severity_value: float,
    bins: list[tuple[float, float, float, str]],
    results: Mapping[str, Mapping[str, np.ndarray]],
) -> None:
    fields = [
        "synthetic_data",
        "attack_type",
        "severity_name",
        "severity_value",
        "routing",
        "phase",
        "bin_start_s",
        "bin_end_s",
        "time_s",
        "run",
        "confirmed_tps",
        "median_latency_s",
        "p95_latency_s",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for routing in ROUTINGS:
            run_count = results[routing]["tps"].shape[0]
            for index, (start, stop, center, phase) in enumerate(bins):
                for run_index in range(run_count):
                    writer.writerow({
                        "synthetic_data": True,
                        "attack_type": attack_type,
                        "severity_name": severity_name,
                        "severity_value": severity_value,
                        "routing": routing,
                        "phase": phase,
                        "bin_start_s": f"{start:.1f}",
                        "bin_end_s": f"{stop:.1f}",
                        "time_s": f"{center:.1f}",
                        "run": run_index + 1,
                        "confirmed_tps": f"{results[routing]['tps'][run_index, index]:.4f}",
                        "median_latency_s": f"{results[routing]['median_latency_s'][run_index, index]:.4f}",
                        "p95_latency_s": f"{results[routing]['p95_latency_s'][run_index, index]:.4f}",
                    })


def write_summary_json(
    path: Path,
    *,
    attack_type: str,
    severity_name: str,
    severity_value: float,
    timing: Mapping[str, float],
    seed: int,
    runs: int,
    models: Mapping[str, Mapping[str, float]],
    summary: Mapping[str, Any],
    reference_run: str,
    extra: Mapping[str, Any] | None = None,
) -> None:
    value: dict[str, Any] = {
        "note": SYNTHETIC_NOTE,
        "synthetic_data": True,
        "attack_type": attack_type,
        "severity": {"name": severity_name, "value": severity_value},
        "timing": dict(timing),
        "seed": seed,
        "runs": runs,
        "reference_run": reference_run,
        "model_anchors": {routing: dict(models[routing]) for routing in ROUTINGS},
        "phase_summary": summary,
    }
    if extra:
        value.update(extra)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _decorate_attack(ax: plt.Axes, attack_start: float, attack_stop: float) -> None:
    ax.axvspan(attack_start, attack_stop, color="#BDBDBD", alpha=0.32, zorder=0)
    ax.axvline(attack_start, color="#757575", linestyle="--", linewidth=0.9)
    ax.axvline(attack_stop, color="#757575", linestyle="--", linewidth=0.9)


def _style_axis(ax: plt.Axes) -> None:
    ax.grid(alpha=0.25)
    ax.spines[["top", "right"]].set_visible(False)


def _save(fig: plt.Figure, output_base: Path) -> None:
    fig.text(0.5, 0.005, "Synthetic hypothesis — not benchmark output", ha="center", fontsize=8, color="#555555")
    fig.tight_layout(rect=(0.0, 0.03, 1.0, 1.0))
    for suffix in (".png", ".pdf", ".svg"):
        fig.savefig(output_base.with_suffix(suffix), dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_tps_timeline(
    output_base: Path,
    bins: list[tuple[float, float, float, str]],
    results: Mapping[str, Mapping[str, np.ndarray]],
    *,
    duration: float,
    attack_start: float,
    attack_stop: float,
    payment_rate: float,
) -> None:
    fig, ax = plt.subplots(figsize=(10, 4.2))
    times = np.asarray([item[2] for item in bins])
    for routing in ROUTINGS:
        style = ROUTING_STYLES[routing]
        mean, ci = mean_ci(results[routing]["tps"])
        ax.step(times, mean, where="mid", color=style["color"], linestyle=style["linestyle"],
                marker=style["marker"], markersize=3, linewidth=1.8, label=style["label"])
        ax.fill_between(times, np.maximum(0.0, mean - ci), np.minimum(payment_rate, mean + ci),
                        step="mid", color=style["color"], alpha=0.13)
    _decorate_attack(ax, attack_start, attack_stop)
    ax.axhline(payment_rate, color="#424242", linestyle=":", linewidth=1.2,
               label=f"Original workload ({payment_rate:g} TPS)")
    ax.text((attack_start + attack_stop) / 2.0, 0.95, f"Attack active ({attack_stop - attack_start:.0f}s)",
            transform=ax.get_xaxis_transform(), ha="center", va="top", fontsize=9, fontweight="bold",
            bbox={"facecolor": "white", "edgecolor": "#9E9E9E", "alpha": 0.85, "pad": 2})
    ax.set(xlim=(0.0, duration), ylim=(0.0, payment_rate * 1.1),
           xlabel="Time since traffic start (s)", ylabel="Original-workload confirmed TPS (20 s bins)")
    _style_axis(ax)
    ax.legend(loc="lower left", fontsize=8)
    _save(fig, output_base)


def plot_latency_timeline(
    output_base: Path,
    bins: list[tuple[float, float, float, str]],
    results: Mapping[str, Mapping[str, np.ndarray]],
    *,
    duration: float,
    attack_start: float,
    attack_stop: float,
) -> None:
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.0), sharex=True, sharey=True)
    times = np.asarray([item[2] for item in bins])
    for ax, routing in zip(axes, ROUTINGS):
        style = ROUTING_STYLES[routing]
        median, median_ci = mean_ci(results[routing]["median_latency_s"])
        p95, _p95_ci = mean_ci(results[routing]["p95_latency_s"])
        ax.plot(times, median, color=style["color"], marker="o", markersize=3,
                linewidth=1.7, label="Median")
        ax.fill_between(times, np.maximum(0.0, median - median_ci), np.minimum(30.0, median + median_ci),
                        color=style["color"], alpha=0.13)
        ax.plot(times, p95, color=style["color"], linestyle="--", marker="s", markersize=3,
                linewidth=1.5, label="p95")
        _decorate_attack(ax, attack_start, attack_stop)
        ax.set_title(style["label"])
        ax.set(xlim=(0.0, duration), ylim=(0.0, 30.0), xlabel="Payment creation time (s)")
        _style_axis(ax)
        ax.legend(loc="upper left", fontsize=8)
    axes[0].set_ylabel("Synthetic time to quorum (s)")
    _save(fig, output_base)


def plot_phase_comparison(
    output_base: Path,
    summary: Mapping[str, Mapping[str, Mapping[str, float]]],
    *,
    payment_rate: float,
) -> None:
    phases = ("before", "during", "recovery")
    labels = ("Before attack", "During attack", "Recovery")
    x = np.arange(len(phases), dtype=float)
    width = 0.24
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.0))
    for routing_index, routing in enumerate(ROUTINGS):
        style = ROUTING_STYLES[routing]
        offset = (routing_index - 1) * width
        tps = [summary[routing][phase]["mean_tps"] for phase in phases]
        tps_ci = [summary[routing][phase]["ci95_tps"] for phase in phases]
        latency = [summary[routing][phase]["mean_median_latency_s"] for phase in phases]
        latency_ci = [summary[routing][phase]["ci95_median_latency_s"] for phase in phases]
        axes[0].bar(x + offset, tps, width, yerr=tps_ci, capsize=2,
                    color=style["color"], label=style["label"])
        axes[1].bar(x + offset, latency, width, yerr=latency_ci, capsize=2,
                    color=style["color"], label=style["label"])
    axes[0].axhline(payment_rate, color="#424242", linestyle=":", linewidth=1.0)
    axes[0].set(xticks=x, xticklabels=labels, ylim=(0.0, payment_rate * 1.1),
                ylabel="Mean original-workload confirmed TPS")
    axes[1].set(xticks=x, xticklabels=labels, ylim=(0.0, 30.0),
                ylabel="Mean median time to quorum (s)")
    for ax in axes:
        _style_axis(ax)
    axes[0].legend(loc="lower left", fontsize=8)
    _save(fig, output_base)


def generate_figure_set(
    output_dir: Path,
    *,
    filename_prefix: str,
    attack_type: str,
    severity_name: str,
    severity_value: float,
    duration: float,
    attack_start: float,
    attack_stop: float,
    bin_width: float,
    payment_rate: float,
    runs: int,
    seed: int,
    models: Mapping[str, Mapping[str, float]],
    reference_run: str,
    summary_extra: Mapping[str, Any] | None = None,
) -> tuple[list[tuple[float, float, float, str]], dict[str, dict[str, np.ndarray]], dict[str, Any]]:
    output_dir.mkdir(parents=True, exist_ok=True)
    bins = phase_safe_bins(duration, attack_start, attack_stop, bin_width)
    results = generate_samples(
        bins,
        models,
        duration=duration,
        attack_start=attack_start,
        attack_stop=attack_stop,
        payment_rate=payment_rate,
        runs=runs,
        seed=seed,
    )
    summary = phase_summary(bins, results)
    write_long_csv(
        output_dir / f"{filename_prefix}_timeline.csv",
        attack_type=attack_type,
        severity_name=severity_name,
        severity_value=severity_value,
        bins=bins,
        results=results,
    )
    write_summary_json(
        output_dir / f"{filename_prefix}_summary.json",
        attack_type=attack_type,
        severity_name=severity_name,
        severity_value=severity_value,
        timing={
            "payment_rate_tps": payment_rate,
            "traffic_duration_s": duration,
            "attack_start_s": attack_start,
            "attack_stop_s": attack_stop,
            "bin_width_s": bin_width,
        },
        seed=seed,
        runs=runs,
        models=models,
        summary=summary,
        reference_run=reference_run,
        extra=summary_extra,
    )
    plot_tps_timeline(
        output_dir / f"{filename_prefix}_tps_timeline",
        bins,
        results,
        duration=duration,
        attack_start=attack_start,
        attack_stop=attack_stop,
        payment_rate=payment_rate,
    )
    plot_latency_timeline(
        output_dir / f"{filename_prefix}_latency_timeline",
        bins,
        results,
        duration=duration,
        attack_start=attack_start,
        attack_stop=attack_stop,
    )
    plot_phase_comparison(
        output_dir / f"{filename_prefix}_phase_comparison",
        summary,
        payment_rate=payment_rate,
    )
    return bins, results, summary
