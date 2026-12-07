"""Offline two-parameter Weibull diagnostic; no routing changes."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import mean

from meshpay.analysis.simple_performance import DEADLINES, delivery, fit_exponential, model_cdf, cdf


def fit_weibull(times, deadline=60.):
    """Profile likelihood with administrative right censoring.

    Independence is a working marginal likelihood, not an assertion
    that authority deliveries are independent for quorum calculations.
    """
    if not math.isfinite(deadline) or deadline<=0:
        raise ValueError("invalid deadline")
    if any(t is not None and (not math.isfinite(t) or t<=0) for t in times):
        raise ValueError("Weibull fit needs strictly positive finite event times")
    events=[t for t in times if t is not None and t<=deadline]
    if not events:
        raise ValueError("no events for Weibull fit")
    logs=[math.log(min(t,deadline)/deadline) if t is not None else 0. for t in times]
    event_mean=mean(math.log(t/deadline) for t in events)
    def score(k):
        weights=[math.exp(k*x) for x in logs]
        return 1/k+event_mean-sum(x*w for x,w in zip(logs,weights))/sum(weights)
    lo,hi=1e-6,1.
    while score(hi)>0 and hi<1024:
        hi*=2
    if score(hi)>=0 or score(lo)<=0:
        raise ValueError("no finite bracketed shape estimate")
    for _ in range(80):
        mid=(lo+hi)/2
        if score(mid)>0:
            lo=mid
        else:
            hi=mid
    k=(lo+hi)/2
    eta=deadline*math.exp(math.log(sum(math.exp(k*x) for x in logs)/len(events))/k)
    return dict(shape=k,scale_s=eta,delivered=len(events),censored=len(times)-len(events))


def weibull_cdf(t,shape,scale_s):
    return -math.expm1(-(max(0.,t)/scale_s)**shape)


def compare(times,calibration,model,rate):
    rows=[]
    for d in DEADLINES:
        obs=cdf(times,d)
        w=weibull_cdf(d,model["shape"],model["scale_s"])
        e=model_cdf(rate,d,0.)
        rows.append(dict(deadline_s=d,observed=obs,weibull=w,exponential=e,
            empirical_calibration=cdf(calibration,d),
            weibull_error_pp=100*(w-obs),exponential_error_pp=100*(e-obs),
            empirical_error_pp=100*(cdf(calibration,d)-obs)))
    metrics={}
    for name in ("weibull","exponential","empirical"):
        errors=[abs(r[name+"_error_pp"]) for r in rows]
        metrics[name]=dict(max_sampled_error_pp=max(errors),mean_absolute_sampled_error_pp=mean(errors),
            deadline_error_pp=rows[-1][name+"_error_pp"])
    return dict(eligible_legs=len(times),curve=rows,metrics=metrics)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign",type=Path)
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    keys=["mobile2"]+[f"mobile2_seed{i}" for i in range(21,25)]
    data=[delivery(args.campaign/f"payment_delivery_{key}")["forward"] for key in keys]
    model=fit_weibull(data[0])
    rate=fit_exponential(data[0])
    runs=[]
    for i,(key,times) in enumerate(zip(keys,data)):
        runs.append(dict(case=key,role="calibration" if i==0 else "development" if i==1 else "evaluation",
            **compare(times,data[0],model,rate)))
    output=dict(weibull=model,exponential_rate_per_s=rate,runs=runs,
        scope="Seed20 calibration only; 60 s administrative censoring; pooled forward authority-leg marginal working likelihood; no hop simulation or independent quorum assumption. Seven sampled deadlines, not continuous KS statistic. Seeds22-24 previously inspected, so this is retrospective evaluation, not blind prospective validation. No quorum TPS prediction follows from a marginal fit.")
    with args.output.open("x") as stream:
        json.dump(output,stream,indent=2,allow_nan=False)
        stream.write("\n")
    print(json.dumps(output,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
