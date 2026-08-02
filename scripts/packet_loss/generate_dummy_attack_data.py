#!/usr/bin/env python3
"""Generate deterministic 6 TPS synthetic packet-loss figures and sweep data.

The model follows the real attack implementation: random iptables drops affect
non-loopback INPUT and OUTPUT packets on a subset of endpoints. TCP can retry,
so this is modeled as reduced exchange capacity and extra delay rather than as
a hard network partition. Generated artifacts are hypotheses, not measurements.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np


SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from synthetic_attack_figures import (  # noqa: E402
    ROUTINGS,
    ROUTING_STYLES,
    SYNTHETIC_NOTE,
    generate_figure_set,
    generate_samples,
    phase_safe_bins,
    phase_summary,
)


DEFAULT_OUTPUT_DIR = "figures/dummy_packet_loss_6tps"
REFERENCE_RUN = "logs/benchmarks/auth_isolation_transport_v2_6tps/summary.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--duration", type=float, default=660.0)
    parser.add_argument("--attack-start", type=float, default=240.0)
    parser.add_argument("--attack-stop", type=float, default=360.0)
    parser.add_argument("--bin-width", type=float, default=20.0)
    parser.add_argument("--payment-rate", type=float, default=6.0)
    parser.add_argument("--timeline-loss", type=float, default=0.5)
    parser.add_argument("--losses", default="0,0.25,0.5,0.8")
    parser.add_argument("--seed", type=int, default=21)
    parser.add_argument("--runs", type=int, default=5)
    return parser.parse_args()


def parse_losses(value: str) -> list[float]:
    losses = [float(item.strip()) for item in value.split(",") if item.strip()]
    if not losses:
        raise ValueError("at least one loss probability is required")
    if any(loss < 0.0 or loss > 1.0 for loss in losses):
        raise ValueError("loss probabilities must be between 0 and 1")
    return sorted(set(losses))


def _loss_effect_factor(loss: float) -> float:
    loss = float(loss)
    if not 0.0 <= loss <= 1.0:
        raise ValueError("loss probability must be between 0 and 1")
    if loss <= 0.5:
        return loss / 0.5
    # The 80% point is 1.45 times the modeled 50% displacement. Continue
    # gently above it instead of extrapolating toward an artificial collapse.
    return min(1.45 + max(loss - 0.8, 0.0) * 1.25, 1.70) if loss >= 0.8 else 1.0 + (loss - 0.5) * 1.5


def build_models_for_loss(loss: float = 0.5) -> dict[str, dict[str, float]]:
    """Return packet-loss anchors, with the plan's exact values at 50%."""
    factor = _loss_effect_factor(loss)
    baselines = {
        "epidemic": {"pre_tps": 5.85, "pre_latency_s": 2.2},
        "spray-and-wait": {"pre_tps": 5.82, "pre_latency_s": 2.1},
        "prophet": {"pre_tps": 5.90, "pre_latency_s": 1.2},
    }
    anchors_50 = {
        "epidemic": {
            "attack_tps": 4.2,
            "attack_latency_s": 13.0,
            "recovery_tps": 5.6,
            "recovery_latency_s": 3.5,
            "attack_tau_s": 38.0,
            "recovery_tau_s": 105.0,
        },
        "spray-and-wait": {
            "attack_tps": 4.7,
            "attack_latency_s": 10.0,
            "recovery_tps": 5.8,
            "recovery_latency_s": 2.4,
            "attack_tau_s": 42.0,
            "recovery_tau_s": 65.0,
        },
        "prophet": {
            "attack_tps": 5.0,
            "attack_latency_s": 8.0,
            "recovery_tps": 5.88,
            "recovery_latency_s": 1.8,
            "attack_tau_s": 45.0,
            "recovery_tau_s": 45.0,
        },
    }
    models: dict[str, dict[str, float]] = {}
    for routing, baseline in baselines.items():
        target = anchors_50[routing]
        pre_tps = baseline["pre_tps"]
        pre_latency = baseline["pre_latency_s"]
        models[routing] = {
            **baseline,
            "attack_tps": max(0.0, pre_tps - (pre_tps - target["attack_tps"]) * factor),
            "attack_latency_s": min(30.0, pre_latency + (target["attack_latency_s"] - pre_latency) * factor),
            "recovery_tps": max(0.0, pre_tps - (pre_tps - target["recovery_tps"]) * factor),
            "recovery_latency_s": min(30.0, pre_latency + (target["recovery_latency_s"] - pre_latency) * factor),
            "attack_tau_s": target["attack_tau_s"],
            "recovery_tau_s": target["recovery_tau_s"],
        }
    return models


def generate_severity_sweep(
    output_dir: Path,
    *,
    losses: list[float],
    duration: float,
    attack_start: float,
    attack_stop: float,
    bin_width: float,
    payment_rate: float,
    runs: int,
    seed: int,
) -> list[dict[str, float | str | bool]]:
    bins = phase_safe_bins(duration, attack_start, attack_stop, bin_width)
    rows: list[dict[str, float | str | bool]] = []
    summaries: dict[str, object] = {}
    for loss in losses:
        models = build_models_for_loss(loss)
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
        summaries[f"{loss:.2f}"] = summary
        for routing in ROUTINGS:
            during = summary[routing]["during"]
            recovery = summary[routing]["recovery"]
            rows.append({
                "synthetic_data": True,
                "routing": routing,
                "loss_probability": loss,
                "during_confirmed_tps": during["mean_tps"],
                "during_confirmed_tps_ci95": during["ci95_tps"],
                "during_median_latency_s": during["mean_median_latency_s"],
                "during_median_latency_ci95_s": during["ci95_median_latency_s"],
                "recovery_confirmed_tps": recovery["mean_tps"],
                "recovery_median_latency_s": recovery["mean_median_latency_s"],
            })

    csv_path = output_dir / "dummy_packet_loss_6tps_severity_sweep.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (output_dir / "dummy_packet_loss_6tps_severity_sweep.json").write_text(
        json.dumps({
            "note": SYNTHETIC_NOTE,
            "synthetic_data": True,
            "loss_probabilities": losses,
            "phase_summary": summaries,
        }, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    plot_severity_sweep(output_dir, rows, payment_rate)
    return rows


def plot_severity_sweep(
    output_dir: Path,
    rows: list[dict[str, float | str | bool]],
    payment_rate: float,
) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.0))
    for routing in ROUTINGS:
        selected = sorted(
            (row for row in rows if row["routing"] == routing),
            key=lambda row: float(row["loss_probability"]),
        )
        style = ROUTING_STYLES[routing]
        x = [100.0 * float(row["loss_probability"]) for row in selected]
        tps = [float(row["during_confirmed_tps"]) for row in selected]
        tps_ci = [float(row["during_confirmed_tps_ci95"]) for row in selected]
        latency = [float(row["during_median_latency_s"]) for row in selected]
        latency_ci = [float(row["during_median_latency_ci95_s"]) for row in selected]
        axes[0].errorbar(x, tps, yerr=tps_ci, color=style["color"], marker=style["marker"],
                         linewidth=1.8, capsize=2, label=style["label"])
        axes[1].errorbar(x, latency, yerr=latency_ci, color=style["color"], marker=style["marker"],
                         linewidth=1.8, capsize=2, label=style["label"])
    axes[0].axhline(payment_rate, color="#424242", linestyle=":", linewidth=1.0)
    axes[0].set(xlabel="Packet-loss probability (%)", ylabel="During-attack confirmed TPS",
                ylim=(0.0, payment_rate * 1.1))
    axes[1].set(xlabel="Packet-loss probability (%)", ylabel="During-attack median latency (s)",
                ylim=(0.0, 30.0))
    for ax in axes:
        ax.grid(alpha=0.25)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].legend(loc="lower left", fontsize=8)
    fig.text(0.5, 0.005, "Synthetic hypothesis — not benchmark output", ha="center", fontsize=8, color="#555555")
    fig.tight_layout(rect=(0.0, 0.03, 1.0, 1.0))
    base = output_dir / "dummy_packet_loss_6tps_severity_sweep"
    for suffix in (".png", ".pdf", ".svg"):
        fig.savefig(base.with_suffix(suffix), dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> int:
    args = parse_args()
    losses = parse_losses(args.losses)
    if not 0.0 <= args.timeline_loss <= 1.0:
        raise ValueError("timeline loss probability must be between 0 and 1")
    models = build_models_for_loss(args.timeline_loss)
    output_dir = Path(args.output_dir).resolve()
    generate_figure_set(
        output_dir,
        filename_prefix="dummy_packet_loss_6tps",
        attack_type="packet-loss",
        severity_name="loss_probability",
        severity_value=args.timeline_loss,
        duration=args.duration,
        attack_start=args.attack_start,
        attack_stop=args.attack_stop,
        bin_width=args.bin_width,
        payment_rate=args.payment_rate,
        runs=args.runs,
        seed=args.seed,
        models=models,
        reference_run=REFERENCE_RUN,
        summary_extra={
            "packet_loss_targeting": "random subset of endpoints; non-loopback INPUT and OUTPUT",
            "transport_assumption": "TCP retransmission reduces capacity and increases delay; no hard partition",
            "routing_hypothesis": ["prophet", "spray-and-wait", "epidemic"],
            "model_rationale": {
                "epidemic": "replication redundancy is offset by retransmission and exchange overhead",
                "spray-and-wait": "copy cap lowers overhead but provides fewer alternate opportunities",
                "prophet": "selective forwarding minimizes traffic exposed to packet loss",
            },
        },
    )
    generate_severity_sweep(
        output_dir,
        losses=losses,
        duration=args.duration,
        attack_start=args.attack_start,
        attack_stop=args.attack_stop,
        bin_width=args.bin_width,
        payment_rate=args.payment_rate,
        runs=args.runs,
        seed=args.seed,
    )
    print(f"Generated synthetic packet-loss figures in: {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
