#!/usr/bin/env python3
"""Focused, trace-retaining BTVN scale comparison; separate from Campaign T."""

from __future__ import annotations
from meshpay.paths import ROOT

import argparse
import json
import os
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from meshpay.experiments.liveness.suite import (
    ROOT,
    BtvnCaseSpec,
    DEFAULT_BASELINE,
    execute_case,
    load_baseline_config,
)


PAIRS = {"20c8a": (20, 8), "20c12a": (20, 12),
         "30c8a": (30, 8), "30c12a": (30, 12)}


def diagnostic_spec(pair: str) -> BtvnCaseSpec:
    clients, authorities = PAIRS[pair]
    return BtvnCaseSpec(
        f"d_scale_{clients}c_{authorities}a_r030", "D",
        f"Diagnostic scale comparison ({clients} clients, {authorities} authorities, 3 tx/s)",
        clients=clients, authorities=authorities,
        payment_rate=3.0, duration=60.0, warmup=10.0, settle_time=60.0,
        max_store_bundles=1024, max_bundles_per_exchange=128,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", required=True, help="Output label, e.g. baseline or transport_fix")
    parser.add_argument("--output-root", type=Path, default=ROOT / "results/btvn_scale_diagnostics_ax5")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--pairs", nargs="+", choices=sorted(PAIRS), default=["20c8a", "30c12a"])
    parser.add_argument("--seeds", nargs="+", type=int, default=[20])
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not args.variant.replace("_", "").replace("-", "").isalnum():
        parser.error("--variant must be a short alphanumeric label")

    output_root = args.output_root.resolve() / args.variant
    specs = [diagnostic_spec(pair) for pair in args.pairs]
    if args.dry_run:
        print(json.dumps({"output_root": str(output_root), "runs": [
            {"case_id": spec.case_id, "seed": seed, "clients": spec.clients,
             "authorities": spec.authorities, "payment_rate": spec.payment_rate,
             "max_store_bundles": spec.max_store_bundles,
             "max_bundles_per_exchange": spec.max_bundles_per_exchange}
            for seed in args.seeds for spec in specs]}, indent=2))
        return 0
    if os.geteuid() != 0:
        parser.error("Real Mininet-WiFi diagnostics require root privileges")

    baseline_config = load_baseline_config(args.baseline.resolve())
    outcomes = []
    for seed in args.seeds:
        for spec in specs:
            result = execute_case(
                spec, seed, output_root, baseline_config,
                skip_existing=not args.force,
                wifi_mode="ax5", channel=36, bw_mhz=20,
                retain_router_traces=True,
            )
            outcomes.append(result)
            print(json.dumps(result, sort_keys=True), flush=True)
    return 0 if all(row["status"] in {"PASS", "SKIPPED_PASS"} for row in outcomes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
