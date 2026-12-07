"""Scenario-conditioned generic forwarding service, not a routing simulator.

Each directed pair has an independent renewal opportunity process while its
sampled distance is in a calibrated bin. Empirical attempt durations and
outcomes are sampled jointly. A successful service transfers an eligible
logical message present at the start; arrival is at completion. Unlimited
replication and service capacity are simplifying hypotheses, not MeshPay
routing semantics. Target outcomes are used only for scoring.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
import random
from statistics import mean

from meshpay.analysis.contact_intervals import records
from meshpay.analysis.payment_delivery import summarize
from meshpay.analysis.payment_prediction import quorum


def load_service(path):
    bins=defaultdict(list)
    with path.open(newline="") as stream:
        for r in csv.DictReader(stream):
            d=float(r["distance_m"])
            duration=float(r["duration_ms"])/1000
            if not math.isfinite(d) or d<0 or not math.isfinite(duration) or duration<=0:
                raise ValueError("invalid calibration sample")
            if r["success"] not in ("True","False"):
                raise ValueError("invalid success")
            bins[int(d//10)].append((duration,r["success"]=="True"))
    if not bins:
        raise ValueError("empty calibration")
    return dict(bins)


def opportunities(samples,bins,rng,wait_s):
    """Generate directed services shared across all payments in a trial.

    Start at sample boundary or after previous completion plus wait.
    Distance is sampled at start; services may finish after movement.
    Gaps are not used to start service. No endpoint capacity constraint.
    """
    next_start={}
    events=[]
    for a,b in zip(samples,samples[1:]):
        t,u=a["time"],b["time"]
        if u<=t:
            raise ValueError("non-increasing samples")
        p=a["positions"]
        if u-t>2.5 or len(p)!=24 or a.get("missing"):
            continue
        for n in sorted(p):
            for m in sorted(p):
                if n==m:
                    continue
                pool=bins.get(int(math.dist(p[n],p[m])//10))
                if not pool:
                    continue
                key=(n,m)
                s=max(t,next_start.get(key,t))
                while s<u:
                    duration,ok=rng.choice(pool)
                    finish=s+duration
                    if ok:
                        events.append((s,finish,n,m))
                    s=finish+wait_s
                next_start[key]=s
    return sorted(events)


def arrival(events,starts,source,t0,end):
    """Earliest arrivals in a fixed time-respecting service schedule."""
    reached={source:t0}
    for s,f,n,m in events[bisect_right(starts,t0)-1 if False else bisect_right(starts,t0):]:
        if s>end:
            break
        if f<=end and reached.get(n,math.inf)<=s and f<reached.get(m,math.inf):
            reached[m]=f
    return reached


def simulate_payment(events,starts,p,weights,deadline,gap):
    t0=p["created_at"]
    end=t0+deadline
    source=p["collector"]
    forward=arrival(events,starts,source,t0,end)
    vector={}
    for a in weights:
        if a not in forward:
            vector[a]=None
            continue
        back=arrival(events,starts,a,forward[a],end)
        vector[a]=back[source]-t0 if source in back else None
    q=quorum(vector,weights,2*sum(weights.values())//3+1)
    return q+gap if q is not None and q+gap<=deadline else None


def evaluate(run,bins,deadline,trials,wait_s,gap):
    b=json.loads((run/"benchmark.json").read_text())
    timing=b["timing"]
    q=b["weighted_quorum"]
    if q["epoch"]!=0:
        raise ValueError("only epoch zero supported")
    weights=q["weights"]
    report,payments,_=summarize(records(run/"traces/payments.jsonl"),
        timing["started_at"],timing["ended_at"],weights,2*sum(weights.values())//3+1)
    expected=b["payment_metrics"]["summary"]
    if report["created"]!=expected["payments_created"] or report["confirmed"]!=expected["payments_confirmed"]:
        raise ValueError("canonical counts differ")
    cohort=[p for p in payments if p["followup_s"]>=deadline]
    if not cohort:
        raise ValueError("no eligible payments")
    samples=list(records(run/"phase1_positions.jsonl"))
    predictions=[]
    for i in range(trials):
        events=opportunities(samples,bins,random.Random(10000+i),wait_s)
        starts=[e[0] for e in events]
        predictions.extend(simulate_payment(events,starts,p,weights,deadline,gap) for p in cohort)
    actual=[p["confirmation_s"] for p in cohort]
    actual=[t for t in actual if t is not None and t<=deadline]
    good=[t for t in predictions if t is not None]
    count=len(good)/trials
    duration=timing["ended_at"]-timing["started_at"]
    curve=[]
    for d in sorted(set([v for v in (1,2,5,10,20,30,60) if v<=deadline]+[deadline])):
        pred=sum(t<=d for t in good)/len(predictions)
        obs=sum(t<=d for t in actual)/len(cohort)
        curve.append(dict(deadline_s=d,predicted_fraction=pred,observed_fraction=obs,error_pp=100*(pred-obs)))
    return dict(run=str(run),eligible=len(cohort),predicted_confirmations=count,
        observed_confirmations=len(actual),predicted_deadline_tps=count/duration,
        observed_deadline_tps=len(actual)/duration,
        predicted_mean_latency_s=mean(good) if good else None,
        observed_mean_latency_s=mean(actual) if actual else None,curve=curve)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("calibration",type=Path,help="contact_distance attempts.csv")
    parser.add_argument("runs",nargs="+",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--deadline",type=float,default=60.)
    parser.add_argument("--trials",type=int,default=10)
    parser.add_argument("--wait",type=float,default=2.,help="Hypothesized per-pair inter-attempt idle seconds")
    parser.add_argument("--certificate-gap",type=float,default=.001261549)
    args=parser.parse_args()
    if args.trials<1 or args.deadline<=0 or args.wait<0 or args.certificate_gap<0 or not all(map(math.isfinite,(args.deadline,args.wait,args.certificate_gap))):
        parser.error("invalid model parameters")
    bins=load_service(args.calibration)
    result=dict(calibration_sha256=hashlib.sha256(args.calibration.read_bytes()).hexdigest(),
        samples_per_bin={str(k):len(v) for k,v in sorted(bins.items())},
        deadline_s=args.deadline,trials=args.trials,wait_s=args.wait,certificate_gap_s=args.certificate_gap,
        runs=[evaluate(r,bins,args.deadline,args.trials,args.wait,args.certificate_gap) for r in args.runs],
        scope="Development-only scenario-conditioned prediction with known mobility. Empirical admitted exchange outcomes are proxies for logical message delivery, not measured forwarding probabilities. Independent directed pair renewal service, unlimited replication and capacity, assumed idle gap, zero signing delay. Unsupported distance bins have no service by assumption. Not a forecast, strict bound, or independent validation.")
    with args.output.open("x") as stream:
        json.dump(result,stream,indent=2,allow_nan=False)
        stream.write("\n")
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
