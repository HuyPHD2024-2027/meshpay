"""Finite-capacity scenario-conditioned network service.

Generic FIFO replication of distinct destination-addressed logical messages.
A shared trial includes all payments, not independent per-payment schedules.
Admission and batch budgets constrain service; no specific router is emulated.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import heapq
import itertools
import json
import math
from pathlib import Path
import random
from statistics import mean

from meshpay.analysis.contact_intervals import records
from meshpay.analysis.network_service import load_service
from meshpay.analysis.payment_delivery import summarize


def candidates(samples,bins,rng,wait):
    next_start={}
    for a,b in zip(samples,samples[1:]):
        t,u=a["time"],b["time"]
        if u<=t:
            raise ValueError("non-increasing samples")
        pos=a["positions"]
        if u-t>2.5 or len(pos)!=24 or a.get("missing"):
            continue
        for n in sorted(pos):
            for m in sorted(pos):
                if n==m:
                    continue
                pool=bins.get(int(math.dist(pos[n],pos[m])//10))
                if not pool:
                    continue
                key=(n,m)
                s=max(t,next_start.get(key,t))
                while s<u:
                    duration,ok=rng.choice(pool)
                    yield s,duration,n,m,ok
                    s+=duration+wait
                next_start[key]=s


def empirical_candidates(samples,bins,rng,rates):
    """Piecewise Poisson offered starts; admission is handled by simulate."""
    for a,b in zip(samples,samples[1:]):
        t,u=a["time"],b["time"]
        if u<=t:
            raise ValueError("non-increasing samples")
        pos=a["positions"]
        if u-t>2.5 or len(pos)!=24 or a.get("missing"):
            continue
        for n in sorted(pos):
            for m in sorted(pos):
                if n==m:
                    continue
                k=int(math.dist(pos[n],pos[m])//10)
                pool=bins.get(k)
                rate=rates.get(k,0.)
                if not pool or rate<=0:
                    continue
                s=t+rng.expovariate(rate)
                while s<u:
                    duration,ok=rng.choice(pool)
                    yield s,duration,n,m,ok
                    s+=rng.expovariate(rate)


def simulate(payments,weights,attempts,end,out_limit,in_limit,batch,gap):
    """All payments share node inventories and communication slots.

    An order is a separate message for each authority. A response is
    generated only when that order reaches its authority. Both directions
    can carry up to batch distinct messages per successful exchange.
    A reserved in-flight copy cannot be selected again for that receiver.
    """
    heap=[]
    serial=itertools.count()
    def push(t,kind,data):
        heapq.heappush(heap,(t,kind,next(serial),data))
    by_id={p["order_id"]:p for p in payments}
    if len(by_id)!=len(payments):
        raise ValueError("duplicate payment")
    for p in payments:
        push(p["created_at"],1,p)
    for s,d,n,m,ok in attempts:
        if s<end:
            push(s,2,(d,n,m,ok))
    inventory=defaultdict(dict)
    reserved=defaultdict(set)
    out=Counter()
    inc=Counter()
    votes=defaultdict(set)
    weight=Counter()
    confirmed={}
    counts=Counter()
    threshold=2*sum(weights.values())//3+1

    def add(node,msg,t):
        if msg in inventory[node]:
            return
        inventory[node][msg]=t
        order,a,kind=msg
        p=by_id[order]
        if kind==0 and node==a:
            add(a,(order,a,1),t)
        elif kind==1 and node==p["collector"] and a not in votes[order]:
            votes[order].add(a)
            weight[order]+=weights[a]
            if weight[order]>=threshold and order not in confirmed:
                confirmed[order]=t+gap-p["created_at"]

    def choose(n,m):
        # Dict preserves local admission order, a generic FIFO assumption.
        return tuple(itertools.islice((msg for msg in inventory[n]
            if msg not in inventory[m] and msg not in reserved[m]),batch))

    while heap:
        t,kind,_,data=heapq.heappop(heap)
        if t>end:
            break
        if kind==1:
            for a in weights:
                add(data["collector"],(data["order_id"],a,0),t)
        elif kind==0:
            n,m,ok,forward,back=data
            out[n]-=1
            inc[m]-=1
            if ok:
                counts["completed_success"]+=1
                for target,msgs in ((m,forward),(n,back)):
                    for msg in msgs:
                        reserved[target].discard(msg)
                        if msg not in inventory[target]:
                            counts["new_replicas"]+=1
                            add(target,msg,t)
            counts["completed"]+=1
        else:
            d,n,m,ok=data
            counts["offered"]+=1
            if out[n]>=out_limit or inc[m]>=in_limit:
                counts["capacity_refused"]+=1
                continue
            out[n]+=1
            inc[m]+=1
            counts["admitted"]+=1
            forward=choose(n,m) if ok else ()
            back=choose(m,n) if ok else ()
            reserved[m].update(forward)
            reserved[n].update(back)
            push(t+d,0,(n,m,ok,forward,back))
    return confirmed,dict(counts)


def evaluate(run,bins,deadline,trials,wait,batch,gap,rates=None):
    b=json.loads((run/"benchmark.json").read_text())
    timing=b["timing"]
    q=b["weighted_quorum"]
    if q["epoch"]!=0:
        raise ValueError("only fixed epoch zero supported")
    weights=q["weights"]
    report,payments,_=summarize(records(run/"traces/payments.jsonl"),
        timing["started_at"],timing["ended_at"],weights,2*sum(weights.values())//3+1)
    expected=b["payment_metrics"]["summary"]
    if report["created"]!=expected["payments_created"] or report["confirmed"]!=expected["payments_confirmed"]:
        raise ValueError("canonical counts differ")
    cfg=json.loads((run/"manifest.json").read_text())["resolved_legacy_transport"]
    if batch>cfg["max_bundles_per_exchange"]:
        raise ValueError("batch exceeds configured limit")
    cohort=[p for p in payments if p["followup_s"]>=deadline]
    if not cohort:
        raise ValueError("no eligible payments")
    samples=list(records(run/"phase1_positions.jsonl"))
    predictions=[]
    totals=Counter()
    for i in range(trials):
        predicted,counts=simulate(payments,weights,
            (candidates(samples,bins,random.Random(10000+i),wait) if rates is None
             else empirical_candidates(samples,bins,random.Random(10000+i),rates)),
            timing["ended_at"],cfg["max_parallel_exchanges"],cfg["max_inbound_exchanges"],batch,gap)
        predictions.extend(predicted.get(p["order_id"]) for p in cohort)
        totals.update(counts)
    actual=[p["confirmation_s"] for p in cohort if p["confirmation_s"] is not None and p["confirmation_s"]<=deadline]
    good=[t for t in predictions if t is not None and t<=deadline]
    duration=timing["ended_at"]-timing["started_at"]
    curve=[]
    for d in sorted(set([v for v in (1,2,5,10,20,30,60) if v<=deadline]+[deadline])):
        pred=sum(t<=d for t in good)/len(predictions)
        obs=sum(t<=d for t in actual)/len(cohort)
        curve.append(dict(deadline_s=d,predicted_fraction=pred,observed_fraction=obs,error_pp=100*(pred-obs)))
    return dict(run=str(run),eligible=len(cohort),
        predicted_confirmations=len(good)/trials,observed_confirmations=len(actual),
        predicted_deadline_tps=len(good)/(trials*duration),observed_deadline_tps=len(actual)/duration,
        predicted_mean_latency_s=mean(good) if good else None,
        observed_mean_latency_s=mean(actual) if actual else None,
        mean_service_counts={k:v/trials for k,v in totals.items()},
        predicted_replicas_per_s=totals["new_replicas"]/(trials*duration),curve=curve)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("calibration",type=Path)
    parser.add_argument("runs",nargs="+",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--deadline",type=float,default=60.)
    parser.add_argument("--trials",type=int,default=10)
    parser.add_argument("--wait",type=float,default=2.)
    parser.add_argument("--service-calibration",type=Path,help="Use measured offered intensities instead of fixed wait")
    parser.add_argument("--batch",type=int,default=32)
    parser.add_argument("--certificate-gap",type=float,default=.001261549)
    args=parser.parse_args()
    if args.trials<1 or args.batch<1 or args.deadline<=0 or args.wait<0 or args.certificate_gap<0 or not all(map(math.isfinite,(args.deadline,args.wait,args.certificate_gap))):
        parser.error("invalid model parameters")
    bins=load_service(args.calibration)
    rates=None
    calibration_hash=None
    if args.service_calibration:
        raw=args.service_calibration.read_bytes()
        calibration_hash=hashlib.sha256(raw).hexdigest()
        rates={int(k):float(v["offered_rate"]) for k,v in json.loads(raw)["bins"].items()}
        if any(not math.isfinite(v) or v<0 for v in rates.values()):
            raise ValueError("invalid offered intensity")
    report=dict(service_calibration_sha256=calibration_hash,
        offered_rates=rates,unsupported_offered_rate_bins=sorted(k for k,v in (rates or {}).items() if v>0 and k not in bins),
        calibration_sha256=hashlib.sha256(args.calibration.read_bytes()).hexdigest(),
        deadline_s=args.deadline,trials=args.trials,wait_s=args.wait if rates is None else None,batch=args.batch,
        certificate_gap_s=args.certificate_gap,
        runs=[evaluate(r,bins,args.deadline,args.trials,args.wait,args.batch,args.certificate_gap,rates) for r in args.runs],
        scope="Development-only scenario-conditioned model. Generic FIFO replication, shared workload, outbound/inbound attempt slots (not persistent session occupancy), count cap per direction, no byte cap or certificate/background traffic, no expiry or pruning, zero signing delay. Independent candidate schedules and empirical admitted exchange samples are proxies. With service calibration, offered starts follow piecewise Poisson intensities, not a measured renewal law; unsupported bins are skipped. Novel admission rates are diagnostic only, not inferred batch capacities. Rejected candidates retry only at next scheduled opportunity. No fitted confirmation-count parameters. Not an independent validation.")
    with args.output.open("x") as stream:
        json.dump(report,stream,indent=2,allow_nan=False)
        stream.write("\n")
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
