#!/usr/bin/env python3
"""Validate CA-FEL matrix profiles."""
from __future__ import annotations
import json
import sys
from pathlib import Path
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
from scripts.run_meshpay_benchmark_matrix import _profile_defaults, SUPPORTED_ROUTERS

def main(path: str) -> int:
    values = _profile_defaults(path)
    required = {"clients", "authorities", "area_width", "area_height", "speeds", "medium", "seed", "workload"}
    missing = sorted(required - set(values))
    if missing: raise ValueError(f"missing profile settings: {', '.join(missing)}")
    if not 0.0 <= float(values.get("learning_byte_fraction", 0.10)) <= 1.0:
        raise ValueError("learning_byte_fraction must be between 0 and 1")
    if values.get("workload") not in {"meshpay", "generic-dtn"}: raise ValueError("unsupported workload")
    routers = str(values.get("routing", "epidemic")).split(",")
    if not routers or any(router not in SUPPORTED_ROUTERS for router in routers): raise ValueError("unsupported or empty routers")
    print(f"valid_profile={Path(path)}")
    return 0
if __name__ == "__main__":
    try: raise SystemExit(main(sys.argv[1]))
    except (IndexError, ValueError) as exc: raise SystemExit(f"invalid profile: {exc}")
