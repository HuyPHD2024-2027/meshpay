#!/usr/bin/env python3
"""Review Gate 3 relay-mechanism repeatability across retained real smokes (read-only)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from meshpay.benchmark.relay_repeatability import review_repeatability
from meshpay.benchmark.run_artifacts import write_new_json


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, action="append", required=True,
                        help="Relay smoke run directory; repeat for every attempt, including failures.")
    parser.add_argument("--minimum-passes", type=int, default=3)
    parser.add_argument("--topology", default="redundant_diamond")
    parser.add_argument("--report", type=Path, help="Write a new immutable JSON report (never overwrites).")
    args = parser.parse_args()
    if args.minimum_passes < 1:
        parser.error("--minimum-passes must be positive")
    report = review_repeatability([p.resolve() for p in args.run_dir],
                                  minimum_passes=args.minimum_passes, topology=args.topology)
    if args.report:
        write_new_json(args.report.resolve(), report)
    summary = {"gate3_repeatability_status": report["gate3_repeatability_status"],
               "per_policy": {k: {n: v[n] for n in ("attempted", "MECHANISM_PASS", "EMULATION_NO_CONTACT",
                                                     "TOPOLOGY_NOT_REALIZED", "MECHANISM_FAIL", "RUN_INVALID",
                                                     "status")}
                              for k, v in report["per_policy"].items()},
               "excluded_runs": report["excluded_runs"]}
    print(json.dumps(summary, indent=2))
    return 0 if report["gate3_repeatability_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
