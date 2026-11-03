#!/usr/bin/env python3
"""Audit a real MeshPay run and optionally write an immutable scientific review."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from meshpay.benchmark.scientific_validation import review_experiment_run
from meshpay.benchmark.run_artifacts import write_new_json


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--experiment", choices=["E0", "E1", "E2", "E3", "E4"], required=True)
    parser.add_argument("--report", type=Path, help="Fresh JSON path; omitted for read-only review")
    args = parser.parse_args()
    review = review_experiment_run(args.run_dir, args.experiment)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        write_new_json(args.report, review)
    print(json.dumps(review, indent=2))
    return 0 if review["validation_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
