"""Empirical routing-independent payment prediction at a fixed deadline.

Calibrate joint authority response vectors on one run; evaluate on another.
A null response means not observed by the fixed deadline, not permanent loss.
No independent-authority assumption or extrapolation beyond the deadline.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import mean

from meshpay.analysis.payment_delivery import summarize
from meshpay.analysis.contact_intervals import records


def read_csv(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def number(value):
    if value in ("", None):
        return None
    x=float(value)
    if not math.isfinite(x) or x<0:
        raise ValueError("invalid latency")
    return x


def quorum(vector, weights, threshold):
    total=0
    for t,a in sorted((t,a) for a,t in vector.items() if t is not None):
        total+=weights[a]
        if total>=threshold:
            return t
    return None


def calibrate(payments, legs, weights, deadline=60.):
    if not math.isfinite(deadline) or deadline<=0:
        raise ValueError("invalid deadline")
    if not weights or any(w<=0 for w in weights.values()):
        raise ValueError("invalid weights")
    threshold=2*sum(weights.values())//3+1
    vectors=defaultdict(dict)
    for row in legs:
        v=vectors[row["order_id"]]
        a=row["authority"]
        if a in v or a not in weights:
            raise ValueError("duplicate or unknown authority")
        t=number(row["valid_roundtrip_s"])
        v[a]=t if t is not None and t<=deadline else None
    selected=[]
    gaps=[]
    ids=set()
    for row in payments:
        order=row["order_id"]
        if order in ids:
            raise ValueError("duplicate payment")
        ids.add(order)
        if float(row["followup_s"])<deadline:
            continue
        v=vectors[order]
        if set(v)!=set(weights):
            raise ValueError("incomplete authority vector")
        selected.append(v)
        q=quorum(v,weights,threshold)
        c=number(row["confirmation_s"])
        if q is not None and c is not None:
            if c<q:
                raise ValueError("negative certificate gap")
            gaps.append(c-q)
    if not selected or not gaps:
        raise ValueError("no eligible calibration vectors or certificate gaps")
    return dict(deadline_s=deadline,weights=weights,threshold=threshold,
        certificate_gap_s=mean(gaps),vectors=selected,
        scope="Empirical joint vector resampling; same configuration, separate seed; no extrapolation.")


def compare(model,payments,observation_s):
    d=model["deadline_s"]
    if observation_s<=0:
        raise ValueError("invalid observation length")
    cohort=[r for r in payments if float(r["followup_s"])>=d]
    if not cohort:
        raise ValueError("no evaluation payments with full deadline follow-up")
    predicted=[]
    for v in model["vectors"]:
        q=quorum(v,model["weights"],model["threshold"])
        t=q+model["certificate_gap_s"] if q is not None else None
        predicted.append(t if t is not None and t<=d else None)
    actual=[number(r["confirmation_s"]) for r in cohort]
    actual=[t if t is not None and t<=d else None for t in actual]
    curve=[]
    for t in sorted(set([v for v in (1,2,5,10,20,30,60) if v<=d]+[d])):
        p=sum(x is not None and x<=t for x in predicted)/len(predicted)
        a=sum(x is not None and x<=t for x in actual)/len(actual)
        curve.append(dict(deadline_s=t,predicted_fraction=p,observed_fraction=a,error_pp=100*(p-a)))
    p=[t for t in predicted if t is not None]
    a=[t for t in actual if t is not None]
    expected_count=len(actual)*len(p)/len(predicted)
    return dict(calibration_payments=len(predicted),evaluation_payments=len(actual),
        evaluation_total_payments=len(payments),deadline_s=d,
        predicted_confirmations=expected_count,observed_confirmations=len(a),
        predicted_deadline_tps=expected_count/observation_s,
        observed_deadline_tps=len(a)/observation_s,
        predicted_mean_confirmed_latency_s=mean(p) if p else None,
        observed_mean_confirmed_latency_s=mean(a) if a else None,
        max_absolute_cdf_error_pp=max(abs(r["error_pp"]) for r in curve),
        curve=curve,scope="Deadline-qualified confirmations divided by full evaluation observation duration, among eligible cohort only; not full-window TPS. Conditional mean among confirmations by deadline. No statistical independence of payments or confidence interval claimed.")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    fit=sub.add_parser("fit")
    fit.add_argument("run",type=Path)
    fit.add_argument("--output",type=Path,required=True)
    fit.add_argument("--deadline",type=float,default=60.)
    ev=sub.add_parser("evaluate")
    ev.add_argument("model",type=Path)
    ev.add_argument("run",type=Path)
    ev.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    benchmark=json.loads((args.run/"benchmark.json").read_text())
    config=json.loads((args.run/"requested_config.json").read_text())
    if benchmark["weighted_quorum"]["epoch"]!=0:
        raise ValueError("only epoch zero supported")
    weights=benchmark["weighted_quorum"]["weights"]
    timing=benchmark["timing"]
    trace=args.run/"traces/payments.jsonl"
    reconstructed,payments,legs=summarize(records(trace),timing["started_at"],timing["ended_at"],weights,2*sum(weights.values())//3+1)
    if reconstructed["confirmed"]!=benchmark["payment_metrics"]["summary"]["payments_confirmed"]:
        raise ValueError("confirmation count mismatch")
    # Reconstruct directly from source rather than trust detached CSV artifacts.
    if len(payments)!=benchmark["payment_metrics"]["summary"]["payments_created"]:
        raise ValueError("payment count mismatch")
    trace_hash=hashlib.sha256((args.run/"traces/payments.jsonl").read_bytes()).hexdigest()
    config=dict(config)
    seed=config.pop("seed")
    config.pop("log_dir",None)
    if args.action=="fit":
        result=calibrate(payments,legs,weights,args.deadline)
        result.update(seed=seed,config=config,trace_sha256=trace_hash)
    else:
        model=json.loads(args.model.read_text())
        if model["seed"]==seed or model["trace_sha256"]==trace_hash:
            raise ValueError("evaluation must use separate seed and trace")
        if model["config"]!=config or model["weights"]!=weights:
            raise ValueError("evaluation configuration differs")
        timing=benchmark["timing"]
        result=compare(model,payments,timing["ended_at"]-timing["started_at"])
        result.update(calibration_seed=model["seed"],evaluation_seed=seed)
    with args.output.open("x") as stream:
        json.dump(result,stream,indent=2,allow_nan=False)
        stream.write("\n")
    print(json.dumps({k:v for k,v in result.items() if k not in ("vectors","config")},indent=2))


if __name__=="__main__":
    main()
