"""Describe admitted TCP exchange outcomes by distance at attempt start."""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter
import csv
import json
import math
from pathlib import Path
from statistics import mean

from meshpay.analysis.contact_intervals import records


def summarize(samples, events):
    samples = list(samples)
    times = [r["monotonic_ns"] for r in samples]
    if len(times)<2 or any(b<=a for a,b in zip(times,times[1:])):
        raise ValueError("need increasing position timestamps")
    rows, seen = [], set()
    missing = Counter()
    total = successes = 0
    for e in events:
        if e.get("event")!="phase1_attempt_finished" or not e.get("admitted"):
            continue
        key = (e["node"],e["attempt_id"])
        if key in seen:
            raise ValueError("duplicate attempt")
        seen.add(key)
        a,b = e["begin_ns"],e["end_ns"]
        success = e["success"]
        if b<a or type(success) is not bool:
            raise ValueError("invalid attempt")
        total += 1
        successes += success
        j = bisect_right(times,a)-1
        if j<0 or j+1>=len(times):
            missing["outside_observation"] += 1
            continue
        if times[j+1]-times[j]>2.5e9:
            missing["sampling_gap"] += 1
            continue
        pos = samples[j]["positions"]
        if len(pos)!=24 or samples[j].get("missing"):
            missing["incomplete_positions"] += 1
            continue
        if any(n not in pos for n in (e["node"],e["peer"])):
            missing["unknown_node"] += 1
            continue
        d = math.dist(pos[e["node"]],pos[e["peer"]])
        if not math.isfinite(d):
            raise ValueError("invalid distance")
        rows.append(dict(node=e["node"],peer=e["peer"],attempt_id=e["attempt_id"],
            distance_m=d,success=success,duration_ms=(b-a)/1e6,
            position_age_ms=(a-times[j])/1e6,phase=e.get("phase")))
    if not total or not rows:
        raise ValueError("no matched admitted attempts")
    bins = []
    for lo,hi in zip((0,10,20,30,40,50,60),(10,20,30,40,50,60,math.inf)):
        group = [r for r in rows if lo<=r["distance_m"]<hi]
        ok = [r for r in group if r["success"]]
        bins.append(dict(min_m=lo,max_m=hi if math.isfinite(hi) else None,
            attempts=len(group),successful=len(ok),
            success_fraction=len(ok)/len(group) if group else None,
            mean_success_ms=mean(r["duration_ms"] for r in ok) if ok else None,
            distinct_pairs=len({tuple(sorted((r["node"],r["peer"]))) for r in group})))
    report=dict(admitted_attempts=total,successful_attempts=successes,
        matched_attempts=len(rows),unmatched_attempts=total-len(rows),
        unmatched_successful=successes-sum(r["success"] for r in rows),
        unmatched_breakdown=dict(missing),distance_bins=bins,
        scope="Sample-and-hold distance at admitted attempt start; success may occur later at a different distance. Conditional on completed admitted attempts, not all encounters. Single-run descriptive analysis; no hard radio boundary or independent prediction.")
    return report,rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    timing=json.loads((args.run/"benchmark.json").read_text())["timing"]
    start,end=timing["started_at"],timing["ended_at"]
    samples=[r for r in records(args.run/"phase1_positions.jsonl") if start<=r["time"]<=end]
    paths=sorted((args.run/"traces").glob("router-*.jsonl*"))
    events=(e for p in paths for e in records(p) if start<=e.get("time",-1)<=end)
    report,rows=summarize(samples,events)
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    for filename,data in (("distance_bins.csv",report["distance_bins"]),("attempts.csv",rows)):
        with (args.output/filename).open("w",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=list(data[0]))
            writer.writeheader()
            writer.writerows(data)
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
