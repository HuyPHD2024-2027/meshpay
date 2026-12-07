"""Calibrate service using geometry exposure and transport observations only.

Offered rate is a proxy counting admitted starts plus explicit outbound slot
and scheduled-worker refusals.
Useful admissions are grouped by receiver/previous hop and distance at
receipt, NOT falsely assigned to individual TCP attempts.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import json
import math
from pathlib import Path

from meshpay.analysis.contact_intervals import records


def calibrate(samples, events, start, end):
    times=[s["time"] for s in samples]
    if len(times)<2 or any(b<=a for a,b in zip(times,times[1:])):
        raise ValueError("invalid position timestamps")
    exposure=Counter()
    def valid(i):
        return 0<=i<len(samples)-1 and times[i+1]-times[i]<=2.5 and len(samples[i]["positions"])==24 and not samples[i].get("missing")
    for i,s in enumerate(samples[:-1]):
        if not valid(i):
            continue
        dt=max(0,min(end,times[i+1])-max(start,times[i]))
        p=s["positions"]
        for n in p:
            for m in p:
                if n!=m:
                    exposure[int(math.dist(p[n],p[m])//10)]+=dt
    def locate(t,n,m):
        i=bisect_right(times,t)-1
        if not valid(i):
            return None
        p=samples[i]["positions"]
        if n not in p or m not in p or n==m:
            return None
        return int(math.dist(p[n],p[m])//10)
    offered,admitted,novel,unmatched=Counter(),Counter(),Counter(),Counter()
    seen=set()
    refusal_reasons=Counter()
    matched_refusals=Counter()
    for e in events:
        t=e["time"]
        name=e["event"]
        if name=="received":
            key=(e["node"],e["bundle_id"])
            first=key not in seen
            seen.add(key)
            if not first or e["src"]==e["node"] or not start<=t<=end:
                continue
            hops=e.get("hops") or []
            k=locate(t,hops[-2],e["node"]) if len(hops)>=2 and hops[-1]==e["node"] else None
            if k is None:
                unmatched["novel"]+=1
            else:
                novel[k]+=1
        elif start<=t<=end and name in ("phase1_attempt_admitted","exchange_deferred"):
            if name=="exchange_deferred":
                reason=str(e.get("reason"))
                refusal_reasons[reason]+=1
                if reason not in ("max_parallel_exchanges_reached","max_scheduled_workers_reached"):
                    continue
            k=locate(t,e["node"],e.get("peer"))
            if k is None:
                unmatched[name]+=1
                continue
            offered[k]+=1
            if name=="phase1_attempt_admitted":
                admitted[k]+=1
            else:
                matched_refusals[reason]+=1
    rows={}
    for k,dt in sorted(exposure.items()):
        if dt<=0:
            continue
        rows[str(k)]=dict(pair_seconds=dt,offered=offered[k],admitted=admitted[k],
            novel_received=novel[k],offered_rate=offered[k]/dt,
            admitted_rate=admitted[k]/dt,novel_rate=novel[k]/dt)
    if not sum(offered.values()):
        raise ValueError("no matched offered attempts")
    return dict(bins=rows,unmatched=dict(unmatched),refusal_reasons=dict(refusal_reasons),
        matched_refusals=dict(matched_refusals),
        scope="Directed pair exposure includes all sampled geometric pairs, not only discovered peers. Offered intensity is a proxy including explicit outbound slot and scheduled-worker refusals; excludes suppressed/unscheduled demand and may count repeated attempts. Unknown refusal reasons are reported but not included. Novel admission distance at receipt differs from attempt-start distance; previous hop inferred from bundle path. Novel goodput includes all bundle classes and both exchange directions; not a per-attempt batch distribution.")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    timing=json.loads((args.run/"benchmark.json").read_text())["timing"]
    paths=sorted((args.run/"traces").glob("router-*.jsonl*"))
    if len(paths)!=24:
        raise ValueError("expected 24 router traces")
    result=calibrate(list(records(args.run/"phase1_positions.jsonl")),
        (e for p in paths for e in records(p)),timing["started_at"],timing["ended_at"])
    result["run"]=str(args.run)
    with args.output.open("x") as stream:
        json.dump(result,stream,indent=2,allow_nan=False)
        stream.write("\n")
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
