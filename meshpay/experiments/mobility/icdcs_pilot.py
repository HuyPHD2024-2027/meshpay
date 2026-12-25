"""One honest pilot. Preview by default, execute only with --run as root."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import shlex
from datetime import datetime, timezone
import subprocess

from .icdcs2027 import case, manifest
from .icdcs_audit import audit, records


def review(folder, spec, *, include_rows=False):
    result = audit(folder, spec)
    config = json.loads((folder / "benchmark_config.json").read_text())
    expected = dict(clients=16, authorities=8, attack="none", byzantine_config=None,
                    routing="epidemic", medium="adhoc", payment_rate=spec["rate"], seed=spec["seed"],
                    duration=120, settle_time=60, warmup=5, no_mobility=False,
                    min_velocity=.5, max_velocity=2, node_range=30, area_width=200,
                    area_height=160, max_store_bundles=spec.get("store", 0),
                    max_bundles_per_exchange=spec.get("exchange", 64))
    if spec.get("protocol"):
        expected["routing"] = spec["routing"]
        if spec["validators"]:
            expected.pop("byzantine_config")
    issues = list(result["issues"])
    issues.extend("config_" + k for k, v in expected.items() if k not in config or config[k] != v)
    arrivals = {e["order_id"] for e in records(folder / "traces/payments.jsonl")
                if e["event"] == "transfer_order_delivered_to_authority"}
    initial = {}
    growth = set()
    for sample in records(folder / "network_raw.jsonl"):
        for counter in ("rx_bytes", "tx_bytes"):
            if counter in sample:
                key = (sample["node"], sample.get("iface"), counter)
                if sample[counter] > initial.setdefault(key, sample[counter]):
                    growth.add(counter)
    for counter in ("rx_bytes", "tx_bytes"):
        if counter not in growth:
            issues.append("no_growth_" + counter)
    submitted = [e["submitted"] for e in records(folder / "payment.log")
                 if e["event"] == "payment_submission_finished"]
    if submitted != [spec["expected"]]:
        issues.append("submission_mismatch")
    rows = result.pop("requests")
    if not any(row["order_id"] in arrivals for row in rows):
        issues.append("no_authority_receipt")
    if not result["eligible_honest_control"] and spec.get("store", 0) == 0 and not spec.get("protocol"):
        issues.append("honest_control_check_failed")
    bins = result["certifications_per_10s"]
    backlog = [sum(row["created_s"] < t for row in rows) - sum(bins[:t // 10])
               for t in range(10, 181, 10)]
    deadlines = [row["deadlines"][60] for row in rows]
    summary = dict(issues=issues, scheduled=spec["expected"], submission_reports=submitted,
                created=len(rows), received_at_authority=sum(r["order_id"] in arrivals for r in rows),
                orders_with_verified_returns=sum(bool(r["replies_s"]) for r in rows),
                network_growth=sorted(growth),
                certified=sum(bins), accepted=sum(row["accepted"] for row in rows),
                deadline_hits=sum(bool(x and x["success"]) for x in deadlines),
                incomplete_windows=deadlines.count(None), pending_every_10s=backlog,
                last_30s_injection_certified_tps=sum(bins[9:12]) / 30,
                certifications_per_10s=bins, safety=result["safety"])
    if include_rows:
        summary["requests"] = rows
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3]
    target = root / "results/icdcs27/pilot-2-seed30"
    spec = manifest(target, 0, case(30, 2))
    spec["command"][0] = sys.executable
    env = dict(spec["environment"])
    env["WMEDIUMD_DIR"] = os.environ.get("WMEDIUMD_DIR", str(root.parent / "wmediumd"))
    print(shlex.join(["env", *(f"{k}={v}" for k, v in env.items()), *spec["command"]]), flush=True)
    if not args.run:
        return
    if os.geteuid() != 0:
        parser.error("--run requires root for Mininet-WiFi")
    if not Path(env["WMEDIUMD_DIR"]).is_dir():
        parser.error("set WMEDIUMD_DIR to the local radio emulator directory")
    if target.exists():
        parser.error(f"refusing to reuse {target}")
    revision = subprocess.check_output(["git", "-c", f"safe.directory={root}", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    dirty = subprocess.check_output(["git", "-c", f"safe.directory={root}", "status", "--porcelain", "--", "meshpay", "examples"],
                                    cwd=root, text=True)
    if dirty:
        parser.error("benchmark source differs from the checked-out revision")
    target.mkdir(parents=True, exist_ok=False)
    metadata = dict(spec, environment=env, revision=revision, host=platform.node(),
                    start_utc=datetime.now(timezone.utc).isoformat(),
                    free_bytes=shutil.disk_usage(target).free)
    (target / "manifest.json").write_text(json.dumps(metadata, indent=2) + "\n")
    subprocess.run(spec["command"], cwd=root, env={**os.environ, **env}, check=True)
    summary = review(target / "run-0000", spec)
    output = json.dumps(summary, indent=2)
    (target / "review.json").write_text(output + "\n")
    print(output)
    if summary["issues"]:
        raise SystemExit("Pilot requires investigation. Retain the run directory.")


if __name__ == "__main__":
    main()
