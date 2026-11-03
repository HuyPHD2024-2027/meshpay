#!/usr/bin/env python3
"""Review a legacy benign smoke run; preserve raw data and write a separate report."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from meshpay.benchmark.preflight import review_preflight


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = review_preflight(args.run_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print(json.dumps(result.get("observations", {}), indent=2))
    print(f"preflight_status={result['preflight_status']}; scientific_eligibility={result['scientific_eligibility']}")
    return 0 if result["preflight_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
