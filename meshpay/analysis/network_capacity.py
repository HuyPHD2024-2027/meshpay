"""Offline capacity diagnostics; no routing or transport changes.

Slot intervals are observed admission-to-finish/release proxies, clipped
to the benchmark window. First observed nonlocal received events count
distinct receiver/bundle pairs, not acknowledgements or local injection.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from meshpay.analysis.contact_intervals import records


def occupancy(intervals, start, end, limit):
    edges=Counter({start:0,end:0})
    for a,b in intervals:
        if b<a:
            raise ValueError("negative interval")
        a,b=max(a,start),min(b,end)
        if b>a:
            edges[a]+=1
            edges[b]-=1
    hist=defaultdict(float)
    active=0
    prev=start
    for t,delta in sorted(edges.items()):
        hist[active]+=t-prev
        active+=delta
        prev=t
    if active:
        raise ValueError("unbalanced occupancy")
    area=sum(k*v for k,v in hist.items())
    return dict(slot_seconds=area,mean_active=area/(end-start),
        utilization=area/(limit*(end-start)),
        peak=max(k for k,v in hist.items() if v>0),
        saturated_fraction=sum(v for k,v in hist.items() if k>=limit)/(end-start),
        above_limit_seconds=sum(v for k,v in hist.items() if k>limit),
        occupancy_seconds={str(k):v for k,v in sorted(hist.items()) if v>0})


def summarize(events,start,end,out_limit,in_limit):
    if not end>start or min(out_limit,in_limit)<1:
        raise ValueError("invalid limits or window")
    nodes={}
    for e in events:
        n=e["node"]
        s=nodes.setdefault(n,dict(out={},inbound={},out_intervals=[],in_intervals=[],
            counts=Counter(),seen=set(),bytes=0,pairs=Counter()))
        name=e["event"]
        t=e["time"]
        if t>end:
            continue
        inside=t>=start
        c=s["counts"]
        if name=="phase1_attempt_admitted":
            k=e["attempt_id"]
            if k in s["out"]:
                c["duplicate_out_admission"]+=1
            else:
                s["out"][k]=t
            if inside:
                c["out_admitted"]+=1
        elif name=="phase1_attempt_finished" and e.get("admitted"):
            a=s["out"].pop(e["attempt_id"],None)
            if a is None:
                c["unmatched_out_finish"]+=1
            else:
                s["out_intervals"].append((a,t))
            if inside:
                c["out_completed"]+=1
                c["out_successful"]+=bool(e["success"])
        elif name=="phase1_inbound_admitted":
            k=e["socket_id"]
            if k in s["inbound"]:
                c["duplicate_in_admission"]+=1
            else:
                s["inbound"][k]=t
            if inside:
                c["in_admitted"]+=1
        elif name=="phase1_inbound_released":
            a=s["inbound"].pop(e["socket_id"],None)
            if a is None:
                c["unmatched_in_release"]+=1
            else:
                s["in_intervals"].append((a,t))
        elif name=="exchange_deferred" and inside:
            c["out_refused"]+=1
        elif name=="incoming_exchange_deferred" and inside:
            c["in_refused"]+=1
        elif name=="received":
            bid=e["bundle_id"]
            first=bid not in s["seen"]
            s["seen"].add(bid)
            if inside and e["src"]!=n:
                c["nonlocal_received_events"]+=1
                if first:
                    c["distinct_nonlocal_admissions"]+=1
                    s["bytes"]+=e["size_bytes"]
                    if e["dst"]==n:
                        c["distinct_destination_admissions"]+=1
                    hops=e.get("hops") or []
                    if len(hops)>=2 and hops[-1]==n:
                        s["pairs"][hops[-2]]+=1
        elif name=="bundle_forward_attempted" and inside:
            c["bundle_offer_events"]+=1
    if not nodes:
        raise ValueError("no router events")
    rows=[]
    for n,s in sorted(nodes.items()):
        c=s["counts"]
        c["out_open_at_end"]=len(s["out"])
        c["in_open_at_end"]=len(s["inbound"])
        out=occupancy(s["out_intervals"]+[(t,end) for t in s["out"].values()],start,end,out_limit)
        inc=occupancy(s["in_intervals"]+[(t,end) for t in s["inbound"].values()],start,end,in_limit)
        rows.append(dict(node=n,counts=dict(c),outbound=out,inbound=inc,
            distinct_nonlocal_payload_bytes=s["bytes"],
            inferred_previous_hop_admissions=dict(s["pairs"])))
    total=Counter()
    for row in rows:
        total.update(row["counts"])
    elapsed=end-start
    n=len(rows)
    def aggregate(key,limit):
        area=sum(r[key]["slot_seconds"] for r in rows)
        return dict(slot_seconds=area,mean_active_per_node=area/(n*elapsed),
            utilization=area/(n*limit*elapsed),
            peak_per_node=max(r[key]["peak"] for r in rows),
            saturated_node_time_fraction=sum(r[key]["saturated_fraction"] for r in rows)/n,
            above_limit_node_seconds=sum(r[key]["above_limit_seconds"] for r in rows))
    return dict(nodes=n,observation_s=elapsed,outbound_limit=out_limit,inbound_limit=in_limit,
        counts=dict(total),outbound=aggregate("outbound",out_limit),
        inbound=aggregate("inbound",in_limit),
        distinct_nonlocal_admissions_per_s=total["distinct_nonlocal_admissions"]/elapsed,
        distinct_nonlocal_admissions_per_node_s=total["distinct_nonlocal_admissions"]/(elapsed*n),
        distinct_destination_admissions_per_s=total["distinct_destination_admissions"]/elapsed,
        distinct_nonlocal_payload_bytes_per_s=sum(r["distinct_nonlocal_payload_bytes"] for r in rows)/elapsed,
        per_node=rows)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs",nargs="+",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    reports=[]
    for run in args.runs:
        b=json.loads((run/"benchmark.json").read_text())
        timing=b["timing"]
        manifest=json.loads((run/"manifest.json").read_text())
        cfg=manifest["resolved_legacy_transport"]
        paths=sorted((run/"traces").glob("router-*.jsonl*"))
        if len(paths)!=24:
            raise ValueError("expected 24 router traces")
        result=summarize((e for p in paths for e in records(p)),
            timing["started_at"],timing["ended_at"],
            cfg["max_parallel_exchanges"],cfg["max_inbound_exchanges"])
        if result["nodes"]!=24 or not result["counts"].get("out_admitted"):
            raise ValueError("missing router diagnostics")
        result["run"]=str(run)
        reports.append(result)
    report=dict(runs=reports,scope="Observed admission-to-finish/release intervals use wall-clock event timestamps; diagnostic timestamps are proxies for semaphore lifetimes. Open intervals are clipped at end; missing lifecycle events and above-limit overlap are reported, not silently corrected. Inbound includes persistent idle sessions. Distinct nonlocal admissions exclude local source injections and deduplicate receiver/bundle over entire trace, including warmup; not exact atomic store insertion or saturated service capacity. Rates are realized workload-dependent goodput, not independent queue service parameters. Previous hop is inferred from bundle hops only.")
    with args.output.open("x") as stream:
        json.dump(report,stream,indent=2,allow_nan=False)
        stream.write("\n")
    print(json.dumps({**report,"runs":[{k:v for k,v in r.items() if k!="per_node"} for r in reports]},indent=2))


if __name__=="__main__":
    main()
