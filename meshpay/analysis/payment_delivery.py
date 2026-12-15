"""Routing-independent payment delivery timing from canonical protocol events.

Benign single-epoch campaigns only. Stage boundaries are application
observations, not exact network injection/receipt times. Missing deliveries
are right-censored at the observation end, not assigned zero latency.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import mean

from meshpay.analysis.contact_intervals import records


def summarize(events, start, end, weights, threshold):
    if not end > start or not weights or not 0 < threshold <= sum(weights.values()):
        raise ValueError("invalid observation window or quorum")
    groups = defaultdict(list)
    for e in events:
        if e.get("order_id") and e.get("epoch") == 0 and start <= e["time"] <= end:
            groups[str(e["order_id"])].append(e)
    payments, legs = [], []
    for order, group in groups.items():
        created = [e for e in group if e["event"] == "payment_created"]
        if not created:
            continue
        if len(created) != 1:
            raise ValueError("duplicate payment creation")
        t0 = created[0]["time"]
        collector = created[0]["node"]
        arrivals = {}
        signed = {}
        returned = {}
        certificates = []
        for e in sorted(group, key=lambda e:e["time"]):
            t = e["time"]
            name = e["event"]
            if t < t0:
                continue
            if name == "transfer_order_delivered_to_authority" and e.get("node") in weights and e.get("matches_created_order") is True:
                arrivals.setdefault(e["node"],t)
            elif name == "authority_signed_transfer" and e.get("authority") in weights and e.get("matches_created_order") is True:
                signed.setdefault(e["authority"],t)
            elif name == "signed_transfer_order_delivered_to_collector" and e.get("authority") in weights and e.get("node") == collector and e.get("collector") == collector:
                if all(e.get(k) is True for k in ("signature_valid","payer_signature_valid","matches_created_order","accepted_by_collector")):
                    if e.get("authority_weight_units") != weights[e["authority"]]:
                        raise ValueError("vote weight differs from fixed descriptor")
                    returned.setdefault(e["authority"],t)
            elif name == "confirmation_created" and e.get("node")==collector and e.get("matches_created_order") is True:
                certificates.append(t)
        votes = 0
        qtime = None
        for a,t in sorted(returned.items(),key=lambda x:x[1]):
            votes += weights[a]
            if votes >= threshold:
                qtime = t
                break
        cert = min(certificates,default=None)
        follow = end-t0
        payments.append(dict(order_id=order,collector=collector,created_at=t0,
            followup_s=follow,quorum_s=qtime-t0 if qtime is not None else None,
            confirmation_s=cert-t0 if cert is not None else None,
            certificate_gap_s=cert-qtime if cert is not None and qtime is not None else None))
        for a in weights:
            ar,si,re = arrivals.get(a),signed.get(a),returned.get(a)
            if (ar is not None and si is not None and si<ar) or (si is not None and re is not None and re<si):
                raise ValueError("noncausal leg timestamps")
            legs.append(dict(order_id=order,authority=a,followup_s=follow,
                order_delivery_s=ar-t0 if ar is not None else None,
                signing_s=si-ar if ar is not None and si is not None else None,
                response_delivery_s=re-si if si is not None and re is not None else None,
                valid_roundtrip_s=re-t0 if re is not None else None))
    if not payments:
        raise ValueError("no canonical payment creation events")
    observed = [r for r in payments if r["confirmation_s"] is not None]
    gaps = [r["certificate_gap_s"] for r in observed if r["certificate_gap_s"] is not None]
    deadlines = []
    for d in (1,2,5,10,20,30,60):
        cohort = [r for r in payments if r["followup_s"]>=d]
        n=len(cohort)
        q=sum(r["quorum_s"] is not None and r["quorum_s"]<=d for r in cohort)
        c=sum(r["confirmation_s"] is not None and r["confirmation_s"]<=d for r in cohort)
        deadlines.append(dict(deadline_s=d,eligible=n,quorum=q,confirmed=c,
            quorum_fraction=q/n if n else None,confirmation_fraction=c/n if n else None))
    report=dict(created=len(payments),confirmed=len(observed),
        reconstructed_quorums=sum(r["quorum_s"] is not None for r in payments),
        confirmed_without_reconstructed_quorum=sum(r["quorum_s"] is None for r in observed),
        quorum_without_confirmation=sum(r["quorum_s"] is not None and r["confirmation_s"] is None for r in payments),
        negative_certificate_gaps=sum(g<0 for g in gaps),
        mean_certificate_gap_s=mean(gaps) if gaps else None,
        confirmed_tps=len(observed)/(end-start),
        mean_confirmed_latency_s=mean(r["confirmation_s"] for r in observed) if observed else None,
        authority_legs=len(legs),order_delivered=sum(r["order_delivery_s"] is not None for r in legs),
        valid_responses=sum(r["valid_roundtrip_s"] is not None for r in legs),
        missing_response_stage_boundaries=sum(r["valid_roundtrip_s"] is not None and (r["signing_s"] is None or r["response_delivery_s"] is None) for r in legs),
        mean_observed_order_delivery_s=mean([r["order_delivery_s"] for r in legs if r["order_delivery_s"] is not None]) if any(r["order_delivery_s"] is not None for r in legs) else None,
        mean_observed_response_delivery_s=mean([r["response_delivery_s"] for r in legs if r["response_delivery_s"] is not None]) if any(r["response_delivery_s"] is not None for r in legs) else None,
        deadlines=deadlines,
        scope="Observed application stage boundaries include injection scheduling and processing; successful-only means exclude censored deliveries. Quorum uses first valid accepted response per authority, fixed epoch zero. Reconstruction is not independent prediction. Deadline cohorts require full follow-up.")
    return report,payments,legs


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    benchmark=json.loads((args.run/"benchmark.json").read_text())
    timing=benchmark["timing"]
    q=benchmark["weighted_quorum"]
    if q["epoch"]!=0:
        raise ValueError("only fixed epoch zero supported")
    weights=q["weights"]
    report,payments,legs=summarize(records(args.run/"traces/payments.jsonl"),
        timing["started_at"],timing["ended_at"],weights,2*sum(weights.values())//3+1)
    expected=benchmark["payment_metrics"]["summary"]
    if report["created"]!=expected["payments_created"] or report["confirmed"]!=expected["payments_confirmed"]:
        raise ValueError("canonical event counts differ from benchmark")
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    for filename,rows in (("payments.csv",payments),("authority_legs.csv",legs)):
        with (args.output/filename).open("w",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
