"""Matched request-expiry comparison. Preview unless --run is explicit."""
import argparse
import hashlib
import platform
import statistics
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys

from .icdcs2027 import case, manifest
from .icdcs_audit import records
from .icdcs_pilot import review
from .icdcs_load import MIN_FREE, write_json

ROOT = Path(__file__).resolve().parents[3]
POLICIES = ("off", "deadline_only", "full")



def cells():
    for seed in range(20, 30):
        for slots in (16, 128):
            order = list(POLICIES)
            random.Random(f"phase2-{seed}-{slots}").shuffle(order)
            for policy in order:
                yield seed, slots, policy


def plan(root, seed, slots, policy, cap):
    dest = root / f"seed-{seed}" / f"slots-{slots}" / policy
    spec = manifest(dest, 0, case(seed, 1, store=slots))
    cmd = spec["command"]
    cmd[0] = sys.executable
    cmd[cmd.index("--max-store-bytes")+1] = str(cap)
    cmd.extend(["--quorum-policy", policy, "--quorum-deadline", "60", "--bundle-ttl", "900"])
    env = dict(spec["environment"], MESHPAY_REQUEST_EXPIRY="1",
               WMEDIUMD_DIR=os.environ.get("WMEDIUMD_DIR", str(ROOT.parent / "wmediumd")))
    return dest, dict(spec, environment=env, policy=policy, byte_cap=cap)


def source_digest():
    digest = hashlib.sha256()
    for folder in ("meshpay", "examples"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            digest.update(str(path.relative_to(ROOT)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def validate(folder, spec):
    result = review(folder, spec, include_rows=True)
    rows = result.pop("requests")
    result["requester_sequence"] = [row["host"] for row in rows]
    config = json.loads((folder / "benchmark_config.json").read_text())
    issues = result["issues"]
    for k,v in dict(quorum_policy=spec["policy"], max_store_bytes=spec["byte_cap"],
                    bundle_ttl=900, quorum_deadline=60, legacy_vaccine_pruning=False,
                    wifi_mode="ax5", channel=36, bw_mhz=20, max_bytes_per_exchange=262144).items():
        if config.get(k) != v:
            issues.append(k)
    deadlines = {}
    counts = {"transfer_order":0, "signed_transfer_order":0}
    for e in records(folder / "payment.log"):
        event = e["event"]
        if event == "payment_created":
            deadlines[e["order_id"].replace("-", "")] = e["time"] + 60
        if event in ("async_routing_error","payload_batch_injected","payload_batch_injection_error"):
            issues.append(event)
        if event == "payload_injected" and e["payload_type"] in counts:
            counts[e["payload_type"]] += 1
            if abs(deadlines[e["request_key"]] - e["expires_at"]) > 1e-5:
                issues.append("expiry_mismatch")
    if counts["transfer_order"] != 120:
        issues.append("missing_request_injection")
    if not spec.get("protocol") and spec["seed"] == 30 and (not result["certified"] or not result["orders_with_verified_returns"]):
        issues.append("pilot_without_verified_certification")
    if result["safety"].get("safety_violation_observed") is not False:
        issues.append("safety_check_failed")
    samples, windows, payload = [], 0, 0
    if spec.get("protocol"):
        start=json.loads((folder/"benchmark.json").read_text())["timing"]["started_at"]
        stages={r["order_id"]:(set(),set()) for r in rows}
        created={r["order_id"]:start+r["created_s"] for r in rows}
        for path in (folder/"payment.log",folder/"traces/payments.jsonl"):
            for e in records(path):
                oid=e.get("order_id")
                if oid not in stages or not 0<=e["time"]-created[oid]<=60:
                    continue
                if e["event"]=="transfer_order_delivered_to_authority":
                    stages[oid][0].add(e["node"])
                elif e["event"]=="authority_signed_transfer":
                    stages[oid][1].add(e["authority"])
        result["outcomes"]=[]
        for r in rows:
            reached,signed=stages[r["order_id"]]
            replies={a for a,t in r["replies_s"].items() if t<=60}
            if not replies<=signed<=reached:
                issues.append("invalid_stage_order")
            outcome=("timely" if r["deadlines"][60] and r["deadlines"][60]["success"]
                     else "reach" if len(reached)<6 else "unsigned" if len(signed)<6
                     else "return" if len(replies)<6 else "assembly")
            result["outcomes"].append(outcome)
        counters={}
        for e in records(folder/"network_raw.jsonl"):
            if "tx_bytes" in e:
                counters.setdefault((e["node"],e.get("iface")),[]).append(e["tx_bytes"])
        if any(min(b-a for a,b in zip(v,v[1:]))<0 for v in counters.values() if len(v)>1):
            issues.append("tx_counter_reset")
        result["interface_tx_bytes"]=sum(v[-1]-v[0] for v in counters.values())
        result["latencies"] = [r["latency_s"] for r in rows]
        result["valid_returns"] = [sum(t<=60 for t in r["replies_s"].values()) for r in rows]
        if spec["scenario"] == "reference" and spec["seed"] >= 30 and not result["deadline_hits"]:
            issues.append("pilot_no_timely_certificate")
        if spec["validators"] and result["certified"]:
            issues.append("threshold_violation")
        if result["incomplete_windows"] or result["created"] != 120:
            issues.append("incomplete_requests")
    peak = summary_bytes = routing_bytes = rejected = evicted = 0
    attempted = 0
    paths = sorted((folder / "traces").glob("router-*.jsonl.gz"))
    if len(paths) != 24:
        issues.append("missing_router_traces")
    for path in paths:
        before = len(samples)
        for e in records(path):
            if e["event"] == "payload_accounting":
                peak = max(peak,e["peak"])
                rejected += e["rejected"]
                evicted += e["evicted"]
            if e["event"] == "summary_sent":
                summary_bytes += e["size_bytes"]
                routing_bytes += e["routing_bytes"]
            if e["event"] == "bundle_forward_attempted":
                attempted += e["size_bytes"]
            if e["event"] == "buffer_sample":
                samples.append(e["stored_payload_bytes"])
                if (e["quorum_policy"] != spec["policy"] or (spec["store"] and e["logical_slots"] > spec["store"])
                        or (spec["byte_cap"] and samples[-1] > spec["byte_cap"])):
                    issues.append("router_config_or_capacity")
            if e["event"] == "contact_ended" and e.get("acknowledged_payload_bytes") is not None:
                windows += 1
                payload += e["acknowledged_payload_bytes"]
        if before == len(samples):
            issues.append("missing_buffer_samples")
    if spec.get("protocol"):
        if not summary_bytes or not max(samples,default=0) <= peak <= spec["byte_cap"] or not peak:
            issues.append("invalid_payload_or_summary_accounting")
        if spec["protocol"] == "rapid" and not routing_bytes:
            issues.append("missing_rapid_metadata")
        result.update(protocol=spec["protocol"],scenario=spec["scenario"],peak=peak,
                      summary_bytes=summary_bytes,routing_bytes=routing_bytes,
                      rejected=rejected,evicted=evicted)
    if not windows:
        issues.append("no_measured_exchange_windows")
    result.update(attempted_payload_bytes=attempted,
                  attempted_bytes_per_timely=attempted/result["deadline_hits"] if result["deadline_hits"] else None,
                  ack_bytes_per_measured_window=payload/windows if windows else None,
                  seed=spec["seed"], slots=spec["store"], policy=spec["policy"],
                  sampled_max_payload_bytes=max(samples, default=None), ack_payload_bytes=payload,
                  windows_with_ack_counts=windows, timely_tps=result["deadline_hits"]/180,
                  late_tps=(result["certified"]-result["deadline_hits"])/180)
    if issues:
        raise ValueError((folder, issues))
    return result


def paired_report(results):
    """Report only complete pairs, with whole-seed percentile intervals."""
    cells_by_key = {(r["seed"], r["slots"], r["policy"]):r for r in results}
    report = []
    for slots in (16, 128):
        for reference in ("off", "deadline_only"):
            deltas = []
            for seed in range(20,30):
                qae = cells_by_key[seed,slots,"full"]
                base = cells_by_key[seed,slots,reference]
                if qae["requester_sequence"] != base["requester_sequence"]:
                    raise ValueError(f"Unmatched requester sequence for {slots=} {seed=}")
                deltas.append((qae["deadline_hits"]-base["deadline_hits"])/120)
            rng = random.Random(42)
            bootstrap = sorted(sum(rng.choices(deltas,k=10))/10 for _ in range(20000))
            report.append(dict(slots=slots, reference=reference, delta_p60=statistics.mean(deltas),
                               interval95=[bootstrap[500],bootstrap[19499]], per_seed=deltas))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results/icdcs27/request-expiry-v1")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--core", action="store_true", help="Continue from pilots to 60 paired runs")
    parser.add_argument("--max-store-bytes", type=int, default=0)
    args = parser.parse_args()
    if args.max_store_bytes < 0:
        parser.error("negative byte cap")
    root = args.out.resolve()
    todo = [(30,b,p) for b in (128,16) for p in POLICIES]
    if args.core:
        todo.extend(cells())
    revision = source_digest()
    results = []
    for seed,slots,policy in todo:
        dest, spec = plan(root, seed, slots, policy, args.max_store_bytes)
        spec.update(source_sha256=revision, host=platform.node())
        if not args.run:
            print(json.dumps(spec))
            continue
        if os.geteuid() != 0:
            parser.error("Mininet-WiFi requires root")
        if source_digest() != revision:
            raise SystemExit("Source changed during campaign")
        previous = dest / "manifest.json"
        marker = dest / "completed.json"
        if dest.exists():
            if not marker.exists() or json.loads(previous.read_text()) != spec:
                raise SystemExit(f"Incomplete or mismatched cell: {dest}")
            saved = json.loads(marker.read_text())
            if saved["issues"] or (saved["seed"], saved["slots"], saved["policy"]) != (seed, slots, policy):
                raise SystemExit(f"Invalid cached cell: {dest}")
            results.append(saved)
            continue
        root.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(root).free < MIN_FREE:
            raise SystemExit("Below 2 GiB free. Preserve results and resume after adding space.")
        dest.mkdir(parents=True, exist_ok=False)
        previous.write_text(json.dumps(spec, indent=2))
        print(dest, flush=True)
        with (dest / "console.log").open("x") as log:
            subprocess.run(spec["command"], cwd=ROOT, check=True, stdout=log,
                           stderr=subprocess.STDOUT, env={**os.environ, **spec["environment"]})
        summary = validate(dest / "run-0000", spec)
        write_json(marker, summary)
        results.append(summary)
    if args.run:
        report = {"source_sha256":revision, "cells":results}
        if args.core:
            report["comparisons"] = paired_report(results)
        write_json(root / ("core.json" if args.core else "pilots.json"), report)


if __name__ == "__main__":
    main()
