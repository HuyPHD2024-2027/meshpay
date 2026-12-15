"""Routing-agnostic temporal reachability diagnostic.

A sampled geometric graph is an optimistic opportunity model, not an actual
radio graph. Each slot permits one hop, no contention or capacity limits.
Forward and return paths must respect time order. Never use target payment
delivery outcomes to construct the geometric graph.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path

from meshpay.analysis.contact_intervals import records
from meshpay.analysis.payment_delivery import summarize


def graph_slots(samples, radius):
    slots=[]
    for a,b in zip(samples,samples[1:]):
        t,u=a["time"],b["time"]
        if u<=t:
            raise ValueError("non-increasing position timestamps")
        p=a["positions"]
        if u-t>2.5 or len(p)!=24 or a.get("missing"):
            continue
        neighbors={n:set() for n in p}
        names=sorted(p)
        for i,n in enumerate(names):
            for m in names[i+1:]:
                if math.dist(p[n],p[m])<=radius:
                    neighbors[n].add(m)
                    neighbors[m].add(n)
        slots.append((t,u,neighbors))
    return slots


def roundtrips(slots, source, start, deadline, authorities):
    """One hop per full observed slot; return may begin next slot after arrival."""
    reached={source}
    returning={}
    finished={}
    for t,u,neighbors in slots:
        if t<start or u>start+deadline:
            continue
        # Snapshot states: no same-slot multi-hop or instantaneous return.
        for a,holders in returning.items():
            holders.update({m for n in holders for m in neighbors.get(n,())})
            if source in holders:
                finished.setdefault(a,u-start)
        reached.update({m for n in reached for m in neighbors.get(n,())})
        for a in authorities:
            if a in reached and a not in returning:
                returning[a]={a}
    return reached,finished


def diagnose(payments,legs,weights,slots,deadline=60.):
    threshold=2*sum(weights.values())//3+1
    grouped={}
    for leg in legs:
        grouped.setdefault(leg["order_id"],[]).append(leg)
    counts=Counter()
    hist=Counter()
    pairs=Counter()
    for p in payments:
        if p["followup_s"]<deadline:
            continue
        counts["eligible"]+=1
        rows=grouped[p["order_id"]]
        forward={r["authority"] for r in rows if r["order_delivery_s"] is not None and r["order_delivery_s"]<=deadline}
        returned={r["authority"] for r in rows if r["valid_roundtrip_s"] is not None and r["valid_roundtrip_s"]<=deadline}
        reached,roundtrip=roundtrips(slots,p["collector"],p["created_at"],deadline,weights)
        fw=sum(weights[a] for a in forward)
        rw=sum(weights[a] for a in returned)
        gw=sum(weights[a] for a in weights if a in roundtrip)
        counts["actual_forward_legs"]+=len(forward)
        counts["actual_returned_legs"]+=len(returned)
        counts["geometric_forward_legs"]+=sum(a in reached for a in weights)
        counts["geometric_roundtrip_legs"]+=len(roundtrip)
        counts["actual_forward_quorum"]+=fw>=threshold
        counts["actual_return_quorum"]+=rw>=threshold
        counts["geometric_roundtrip_quorum"]+=gw>=threshold
        counts["actual_quorum_without_geometric_quorum"]+=rw>=threshold and gw<threshold
        counts["geometric_quorum_without_actual_quorum"]+=gw>=threshold and rw<threshold
        hist[str(len(returned))]+=1
        pairs[f"{len(forward)}_forward_{len(returned)}_returned"]+=1
    if not counts["eligible"]:
        raise ValueError("no eligible payments")
    return dict(counts=dict(counts),returned_authority_histogram=dict(sorted(hist.items())),
                forward_return_joint_histogram=dict(sorted(pairs.items())))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs",nargs="+",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--deadline",type=float,default=60.)
    args=parser.parse_args()
    if not math.isfinite(args.deadline) or args.deadline<=0:
        parser.error("deadline must be positive")
    result=[]
    for run in args.runs:
        b=json.loads((run/"benchmark.json").read_text())
        timing=b["timing"]
        q=b["weighted_quorum"]
        if q["epoch"]!=0:
            raise ValueError("only epoch zero supported")
        weights=q["weights"]
        report,payments,legs=summarize(records(run/"traces/payments.jsonl"),
            timing["started_at"],timing["ended_at"],weights,2*sum(weights.values())//3+1)
        expected=b["payment_metrics"]["summary"]
        if report["created"]!=expected["payments_created"] or report["confirmed"]!=expected["payments_confirmed"]:
            raise ValueError("canonical counts differ")
        samples=list(records(run/"phase1_positions.jsonl"))
        names=set().union(*(set(s["positions"]) for s in samples))
        if not set(weights).issubset(names) or any(p["collector"] not in names for p in payments):
            raise ValueError("position/protocol node names differ")
        radii={}
        for radius in (30,40,50):
            slots=graph_slots(samples,radius)
            radii[str(radius)]=diagnose(payments,legs,weights,slots,args.deadline)
        result.append(dict(run=str(run),deadline_s=args.deadline,
            position_samples=len(samples),full_window_confirmations=report["confirmed"],radii=radii))
    report=dict(runs=result,scope="Retrospective geometric opportunity diagnostic using future mobility samples; not a forecast or strict upper bound. One hop per sampled slot, unlimited parallel transfers, no radio/transport losses or queueing. Gaps skipped, partial first/last slots excluded. Actual delivery histogram is observational, not a model input. Threshold sensitivity is not radio calibration.")
    with args.output.open("x") as stream:
        json.dump(report,stream,indent=2,allow_nan=False)
        stream.write("\n")
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
