#!/usr/bin/env python3
"""Generate deterministic 6 TPS synthetic figures for a targeted-load attack.

The curves model confirmations from the original 6 TPS workload. Targeted
attack payments are valid MeshPay traffic, but are treated as competing load
and are deliberately excluded from the plotted confirmed-TPS numerator.
Every generated artifact is synthetic and must not be presented as benchmark
output.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from synthetic_attack_figures import generate_figure_set  # noqa: E402


DEFAULT_OUTPUT_DIR = "figures/dummy_targeted_load_6tps"
REFERENCE_RUN = "logs/benchmarks/auth_isolation_transport_v2_6tps/summary.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--duration", type=float, default=660.0)
    parser.add_argument("--attack-start", type=float, default=240.0)
    parser.add_argument("--attack-stop", type=float, default=360.0)
    parser.add_argument("--bin-width", type=float, default=20.0)
    parser.add_argument("--payment-rate", type=float, default=6.0)
    parser.add_argument("--attack-load-rate", type=float, default=50.0)
    parser.add_argument("--seed", type=int, default=21)
    parser.add_argument("--runs", type=int, default=5)
    return parser.parse_args()


def build_models(attack_load_rate: float = 50.0) -> dict[str, dict[str, float]]:
    """Return theory-informed anchors for valid competing MeshPay load.

    The default 50 TPS request is already far above the measured 6 TPS service
    capacity.  A mild scale factor lets CLI experiments change the severity
    without changing the stated routing ordering.
    """
    requested_rate = max(float(attack_load_rate), 0.0)
    severity = min(max(requested_rate / 50.0, 0.25), 2.0)
    baselines = {
        "epidemic": {"pre_tps": 5.85, "pre_latency_s": 2.2},
        "spray-and-wait": {"pre_tps": 5.82, "pre_latency_s": 2.1},
        "prophet": {"pre_tps": 5.90, "pre_latency_s": 1.2},
    }
    anchors = {
        "epidemic": {
            "attack_tps": 2.6,
            "attack_latency_s": 19.0,
            "recovery_tps": 5.2,
            "recovery_latency_s": 7.0,
            "attack_tau_s": 35.0,
            "recovery_tau_s": 140.0,
        },
        "spray-and-wait": {
            "attack_tps": 4.6,
            "attack_latency_s": 11.0,
            "recovery_tps": 5.8,
            "recovery_latency_s": 2.5,
            "attack_tau_s": 45.0,
            "recovery_tau_s": 50.0,
        },
        "prophet": {
            "attack_tps": 3.9,
            "attack_latency_s": 15.0,
            "recovery_tps": 5.7,
            "recovery_latency_s": 3.5,
            "attack_tau_s": 40.0,
            "recovery_tau_s": 75.0,
        },
    }
    models: dict[str, dict[str, float]] = {}
    for routing, baseline in baselines.items():
        target = anchors[routing]
        pre_tps = baseline["pre_tps"]
        pre_latency = baseline["pre_latency_s"]
        # Scale only the displacement from baseline; the 50 TPS anchors remain
        # exact and the 6 TPS ceiling is enforced by the shared sampler.
        models[routing] = {
            **baseline,
            "attack_tps": max(0.0, pre_tps - (pre_tps - target["attack_tps"]) * severity),
            "attack_latency_s": min(30.0, pre_latency + (target["attack_latency_s"] - pre_latency) * severity),
            "recovery_tps": max(0.0, pre_tps - (pre_tps - target["recovery_tps"]) * severity),
            "recovery_latency_s": min(30.0, pre_latency + (target["recovery_latency_s"] - pre_latency) * severity),
            "attack_tau_s": target["attack_tau_s"],
            "recovery_tau_s": target["recovery_tau_s"],
        }
    return models


def main() -> int:
    args = parse_args()
    models = build_models(args.attack_load_rate)
    output_dir = Path(args.output_dir).resolve()
    generate_figure_set(
        output_dir,
        filename_prefix="dummy_targeted_load_6tps",
        attack_type="targeted-load",
        severity_name="requested_attack_load_tps",
        severity_value=args.attack_load_rate,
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
            "tps_metric": "confirmed goodput of the original workload only",
            "attack_payments_in_tps_numerator": False,
            "routing_hypothesis": ["spray-and-wait", "prophet", "epidemic"],
            "model_rationale": {
                "epidemic": "broad replication amplifies store and exchange backlog",
                "spray-and-wait": "copy cap limits amplification and accelerates recovery",
                "prophet": "selective forwarding is intermediate under signing and confirmation contention",
            },
        },
    )
    print(f"Generated synthetic targeted-load figures in: {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
