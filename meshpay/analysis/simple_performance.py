"""Offline comparison of simplified communication and quorum formulas.

Communication fit uses successful completed outbound exchange rounds, not
isolated bundles. DTN fit uses right-censored forward application delivery.
Joint quorum CDF is reconstructed from recorded valid responses; its
calibration-cohort empirical forecast is evaluated separately.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from statistics import mean

from meshpay.analysis.contact_intervals import records


DEADLINES=(1,2,5,10,20,30,60)


def fit_service(rows):
    """Least squares T = T0 + beta B, constrained T0,beta >= 0."""
    if len(rows)<2 or len({b for b,t in rows})<2:
        raise ValueError("need variable exchange sizes")
    x,y=zip(*rows)
    mx,my=mean(x),mean(y)
    beta=sum((b-mx)*(t-my) for b,t in rows)/sum((b-mx)**2 for b in x)
    intercept=my-beta*mx
    candidates=[(my,0.),(0.,max(0.,sum(b*t for b,t in rows)/sum(b*b for b in x)))]
    if intercept>=0 and beta>=0:
        candidates.append((intercept,beta))
    t0,beta=min(candidates,key=lambda p:sum((t-p[0]-p[1]*b)**2 for b,t in rows))
    return dict(t0_s=t0,beta_s_per_byte=beta,effective_bytes_per_s=1/beta if beta>0 else None)


def score_service(rows,model):
    pred=[model["t0_s"]+model["beta_s_per_byte"]*b for b,t in rows]
    actual=[t for b,t in rows]
    return dict(n=len(rows),min_bytes=min(b for b,t in rows),max_bytes=max(b for b,t in rows),
        predicted_mean_s=mean(pred),observed_mean_s=mean(actual),
        mean_error_pct=100*(mean(pred)/mean(actual)-1),
        mae_s=mean(abs(x-y) for x,y in zip(pred,actual)),
        rmse_s=math.sqrt(mean((x-y)**2 for x,y in zip(pred,actual))))


def exchanges(run):
    timing=json.loads((run/"benchmark.json").read_text())["timing"]
    start,end=timing["started_at"],timing["ended_at"]
    rows=[]
    for path in sorted((run/"traces").glob("router-*.jsonl*")):
        for e in records(path):
            if e.get("event")!="exchange" or not start<=e["time"]<=end:
                continue
            # First round only: connect_ms is separate from round service.
            if e.get("contact_round")!=1:
                continue
            b=e["sent_bytes"]+e["received_bytes"]
            t=(e["exchange_duration_ms"]+e["phase_timings_ms"]["connect_ms"])/1000
            if b>0 and t>0 and math.isfinite(t):
                rows.append((b,t))
    if not rows:
        raise ValueError(f"no completed first exchange rounds in {run}")
    return rows


def delivery(path):
    with (path/"payments.csv").open(newline="") as stream:
        payments=list(csv.DictReader(stream))
    eligible={p["order_id"] for p in payments if float(p["followup_s"])>=60}
    if not eligible:
        raise ValueError("no complete 60 s follow-up")
    with (path/"authority_legs.csv").open(newline="") as stream:
        legs=[r for r in csv.DictReader(stream) if r["order_id"] in eligible]
    p=[r for r in payments if r["order_id"] in eligible]
    if len(legs)!=8*len(p) or len({(r["order_id"],r["authority"]) for r in legs})!=len(legs):
        raise ValueError("expected eight unique authority legs per task")
    def value(r,k):
        if not r[k]:
            return None
        t=float(r[k])
        if not math.isfinite(t) or t<0:
            raise ValueError("invalid delivery time")
        return t if t<=60 else None
    return dict(forward=[value(r,"order_delivery_s") for r in legs],
        accepted_roundtrip=[value(r,"valid_roundtrip_s") for r in legs],
        quorum=[value(r,"quorum_s") for r in p],
        certificate=[value(r,"confirmation_s") for r in p])


def fit_exponential(times,shift=0.,deadline=60.):
    """MLE for fixed-shift exponential with administrative censoring."""
    observed=[t for t in times if t is not None and t<=deadline]
    if any(t<shift for t in observed):
        raise ValueError("observations precede fixed shift; model incompatible")
    exposure=sum(t-shift for t in observed)+(len(times)-len(observed))*(deadline-shift)
    if exposure<=0:
        raise ValueError("nonpositive exposure")
    return len(observed)/exposure


def cdf(times,d):
    return sum(t is not None and t<=d for t in times)/len(times)


def model_cdf(rate,d,shift):
    return -math.expm1(-rate*max(0.,d-shift))


def compare(data,calibration,rate,shift,duration):
    rows=[]
    for d in DEADLINES:
        pred=model_cdf(rate,d,shift)
        observed=cdf(data["forward"],d)
        # Exact within-run quorum/certificate CDF; empirical cross-run
        # joint forecast, no independent responder approximation.
        rows.append(dict(deadline_s=d,forward_predicted=pred,forward_observed=observed,
            forward_error_pp=100*(pred-observed),
            accepted_roundtrip_observed=cdf(data["accepted_roundtrip"],d),
            quorum_observed=cdf(data["quorum"],d),
            certificate_observed=cdf(data["certificate"],d),
            certificate_joint_calibration_forecast=cdf(calibration["certificate"],d)))
    n=len(data["certificate"])
    return dict(eligible_tasks=n,eligible_legs=len(data["forward"]),curve=rows,
        max_forward_cdf_error_pp=max(abs(r["forward_error_pp"]) for r in rows),
        predicted_deadline_tps=n*cdf(calibration["certificate"],60)/duration,
        observed_deadline_tps=n*cdf(data["certificate"],60)/duration)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign",type=Path)
    parser.add_argument("calibration_run",type=Path)
    parser.add_argument("development_run",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--shift-s",type=float,default=0.,
        help="Fixed independently justified end-to-end delay floor; default 0 because no isolated bundle floor has been measured.")
    args=parser.parse_args()
    if not math.isfinite(args.shift_s) or not 0<=args.shift_s<60:
        parser.error("invalid shift")
    keys=["mobile2","mobile2_seed21","mobile2_seed22","mobile2_seed23","mobile2_seed24"]
    runs=[args.calibration_run,args.development_run]+[args.campaign/"emulation"/k for k in keys[2:]]
    data=[delivery(args.campaign/f"payment_delivery_{k}") for k in keys]
    cal_rows=exchanges(runs[0])
    service=fit_service(cal_rows)
    rate=fit_exponential(data[0]["forward"],args.shift_s)
    output=dict(communication=service,forward_exponential_rate_per_s=rate,
        shift_s=args.shift_s,runs=[],
        scope="First completed outbound TCP round wire bytes (both directions, all protocol messages) and round duration plus connection setup: successful-only affine service fit, not isolated bundle latency or saturated throughput. Seed20 fits all parameters; seed21 development, 22-24 evaluation. Forward leg includes application injection/processing boundaries. Censor at 60 s; forward shifted exponential is a hypothesis, not a hop model. Accepted response observations are quorum-policy censored and not fitted as independent delivery times. Empirical joint certificate forecast transfers seed20 distribution and does not derive quorum probability from marginal forward CDF. Zero shift is a diagnostic simplification; no identified Wi-Fi-to-end-to-end shift or universal prediction claim.")
    for i,(k,run,d) in enumerate(zip(keys,runs,data)):
        t=json.loads((run/"benchmark.json").read_text())["timing"]
        result=compare(d,data[0],rate,args.shift_s,t["ended_at"]-t["started_at"])
        result.update(case=k,role="calibration" if i==0 else "development" if i==1 else "evaluation",
            communication=score_service(cal_rows if i==0 else exchanges(run),service))
        output["runs"].append(result)
    with args.output.open("x") as stream:
        json.dump(output,stream,indent=2,allow_nan=False)
        stream.write("\n")
    print(json.dumps(output,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
