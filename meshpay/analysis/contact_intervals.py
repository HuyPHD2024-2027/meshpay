"""Offline nominal-contact analysis using existing position and TCP traces.

Contacts are sampled geometric opportunities, not measured PHY reachability.
Use monotonic timestamps throughout. Censored intervals are retained but
excluded from the complete-contact duration curve.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import csv
import gzip
import json
import math
from pathlib import Path


def records(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def contacts(samples, radius=30., max_gap_s=2.5):
    """Left-endpoint sample-and-hold; do not bridge missing samples."""
    active = {}
    result = []
    previous = None
    known_out = set()
    for row in samples:
        t = row["monotonic_ns"]
        pos = row["positions"]
        names = sorted(pos)
        valid = len(names) == 24 and not row.get("missing")
        pairs = {(a,b) for i,a in enumerate(names) for b in names[i+1:]} if valid else set()
        inside = {p for p in pairs if math.dist(pos[p[0]],pos[p[1]]) <= radius}
        gap = previous is None or not 0 < t-previous <= max_gap_s*1e9
        if previous is not None and t <= previous:
            raise ValueError("position timestamps not increasing")
        if gap or not valid:
            for p,(start,left) in active.items():
                if previous > start:
                    result.append((p,start,previous,left,True))
            active.clear()
            known_out.clear()
        if valid:
            for p in set(active)-inside:
                start,left = active.pop(p)
                result.append((p,start,t,left,False))
            for p in inside-set(active):
                active[p] = (t,p not in known_out)
            known_out = pairs-inside
        previous = t
    if previous is not None:
        for p,(start,left) in active.items():
            if previous > start:
                result.append((p,start,previous,left,True))
    return sorted(result)


def summarize(samples, events, radius=30.):
    samples = list(samples)
    windows = contacts(samples,radius)
    sample_times = [r['monotonic_ns'] for r in samples]
    unmatched = Counter()
    by_pair = defaultdict(list)
    rows = []
    for p,a,b,left,right in windows:
        row = dict(node=p[0],peer=p[1],begin_ns=a,end_ns=b,
                   duration_s=(b-a)/1e9,left_censored=left,right_censored=right,
                   admitted_attempts=0,successful_attempts_within=0,
                   successful_attempts_after=0,failed_attempts=0,
                   failed_attempts_after=0)
        by_pair[p].append(row)
        rows.append(row)
    starts = {p:[r["begin_ns"] for r in v] for p,v in by_pair.items()}
    counters = Counter()
    seen = set()
    attempts = []
    for e in events:
        if e.get("event") != "phase1_attempt_finished" or not e.get("admitted"):
            continue
        key = (e["node"],e["attempt_id"])
        if key in seen:
            raise ValueError("duplicate attempt")
        seen.add(key)
        a,b = e["begin_ns"],e["end_ns"]
        if b<a or type(e["success"]) is not bool:
            raise ValueError("invalid attempt")
        p = tuple(sorted((e["node"],e["peer"])))
        counters["admitted_attempts"] += 1
        idx = bisect_right(starts.get(p,[]),a)-1
        if idx<0 or a>=by_pair[p][idx]["end_ns"]:
            counters["unmatched_attempts"] += 1
            j = bisect_right(sample_times, a)-1
            if j < 0 or j+1 >= len(samples):
                reason = "outside_position_observation"
            elif sample_times[j+1]-sample_times[j] > 2.5e9:
                reason = "position_sampling_gap"
            elif len(samples[j]["positions"]) != 24 or samples[j].get("missing"):
                reason = "incomplete_positions"
            elif any(n not in samples[j]["positions"] for n in p):
                reason = "unknown_node_name"
            elif math.dist(*(samples[j]["positions"][n] for n in p)) > radius:
                reason = "outside_nominal_radius"
            else:
                reason = "inside_sample_but_no_contact_interval"
            unmatched[reason] += 1
            if e["success"]:
                unmatched[reason+"_successful"] += 1
            continue
        row = by_pair[p][idx]
        row["admitted_attempts"] += 1
        within = b<=row["end_ns"]
        if e["success"]:
            row["successful_attempts_within" if within else "successful_attempts_after"] += 1
        else:
            row["failed_attempts" if within else "failed_attempts_after"] += 1
        attempts.append(dict(node=e["node"],peer=e["peer"],
            contact_begin_ns=row["begin_ns"],contact_end_ns=row["end_ns"],
            remaining_s=(row["end_ns"]-a)/1e9,attempt_duration_s=(b-a)/1e9,
            success=e["success"],completed_within=within,
            left_censored=row["left_censored"],right_censored=row["right_censored"]))
    bins = []
    for lo,hi in zip((0,2,5,10,20,60),(2,5,10,20,60,math.inf)):
        group = [r for r in rows if not r["left_censored"] and not r["right_censored"]
                 and lo<=r["duration_s"]<hi]
        n=len(group)
        success=sum(r["successful_attempts_within"]>0 for r in group)
        bins.append(dict(min_s=lo,max_s=hi if math.isfinite(hi) else None,
            contacts=n,contacts_with_attempt=sum(r["admitted_attempts"]>0 for r in group),
            contacts_with_completed_exchange=success,
            success_fraction=success/n if n else None))
    # Use residual time at attempt start rather than total contact duration.
    # Right-censored contact ends cannot supply a known remaining duration.
    residual_bins = []
    for lo,hi in zip((0,1,2,5,10,20,60),(1,2,5,10,20,60,math.inf)):
        group = [r for r in attempts if not r["right_censored"]
                 and lo<=r["remaining_s"]<hi]
        n = len(group)
        ok = sum(r["success"] and r["completed_within"] for r in group)
        residual_bins.append(dict(min_s=lo,max_s=hi if math.isfinite(hi) else None,
            attempts=n,successful_within=ok,success_fraction=ok/n if n else None))
    report=dict(radius_m=radius,contacts=len(rows),
        unmatched_breakdown=dict(unmatched),remaining_time_bins=residual_bins,
        complete_contacts=sum(not r["left_censored"] and not r["right_censored"] for r in rows),
        **dict(counters),matched_attempts=len(attempts),duration_bins=bins,
        scope="Sample-and-hold nominal geometric contacts; complete-contact bins include contacts without attempts. Completion after nominal departure is not counted as within-contact success. Boundary/gap censoring excluded from bins; static contacts may all be censored. Residual bins condition on admitted attempts with observed nominal contact ends, not all contact opportunities. Unmatched reason counts use sampled positions at attempt start; successful counts are subsets. No bundle novelty or PHY reachability claim.")
    return report,rows,attempts


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--radius",type=float,default=30.)
    args=parser.parse_args()
    if not math.isfinite(args.radius) or args.radius<=0:
        parser.error("radius must be positive")
    timing=json.loads((args.run/"benchmark.json").read_text())["timing"]
    start,end=timing["started_at"],timing["ended_at"]
    samples=[r for r in records(args.run/"phase1_positions.jsonl") if start<=r["time"]<=end]
    if len(samples)<2:
        raise ValueError("insufficient position samples")
    paths=sorted((args.run/"traces").glob("router-*.jsonl*"))
    if not paths:
        raise ValueError("missing raw router traces")
    events=(e for p in paths for e in records(p)
            if start<=e.get("time",-1)<=end)
    report,rows,attempts=summarize(samples,events,args.radius)
    if not report.get("admitted_attempts"):
        raise ValueError("no admitted attempt events")
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/"summary.json").write_text(json.dumps(report,indent=2)+"\n")
    for name,data in (("contacts.csv",rows),("attempts.csv",attempts),("duration_bins.csv",report["duration_bins"])):
        if data:
            with (args.output/name).open("w",newline="") as stream:
                writer=csv.DictWriter(stream,fieldnames=list(data[0]))
                writer.writeheader()
                writer.writerows(data)
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
