#!/usr/bin/env python3
"""Review an instrumented benign smoke; this does not grant scientific validity."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from meshpay.benchmark.run_artifacts import write_new_json
from meshpay.benchmark.trace_validation import review_trace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--deadline", type=float, default=120)
    args = parser.parse_args()
    result = review_trace(args.run_dir, deadline_s=args.deadline)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_new_json(args.output, result)
    print(json.dumps(result, indent=2))
    return 0 if result["trace_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
