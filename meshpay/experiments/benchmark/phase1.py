"""Small, sequential Phase 1 campaign; reuse Phase 0 configuration, not its pinned revision gate."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import gzip
import json
import math
import os
from pathlib import Path
import statistics
import shutil
import subprocess
import time

from meshpay.analysis.network.tcp_diagnostics import read_headers, native_syn_frames, correlate
from meshpay.experiments.benchmark import phase0
from meshpay.experiments.benchmark.run_artifacts import reserve_run, write_new_json
from meshpay.paths import ROOT

CASES = {"static2": ("static", 2.0, 20),
         "mobile2": ("mobile", 2.0, 20),
         "mobile_low": ("mobile", 0.1, 23)}
CORE = ("static2", "mobile2")


def percentile(values, p):
    if not values:
        return None
    values = sorted(values)
    index = (len(values)-1)*p
    low = int(index)
    high = min(low+1, len(values)-1)
    return values[low]+(values[high]-values[low])*(index-low)


def distribution(values):
    return dict(n=len(values), mean=statistics.mean(values) if values else None,
                p50=percentile(values, .5), p95=percentile(values, .95))


def ratio(a, b):
    return a/b if b else None


def analyze_events(events, start, end):
    counts, failures, errors = Counter(), Counter(), Counter()
    connects, connect_ok, connect_fail, workers, success_ms, fail_ms = [], [], [], [], [], []
    phase_ms = defaultdict(list)
    tcp_state = defaultdict(list)
    ready = {}
    retrans_deltas = []
    connect_samples = []
    pair_events = defaultdict(Counter)
    attempt_pairs = {}
    persistent_waiting = set()
    persistent_at_refusal = []
    inbound, idle = {}, {}
    lifetimes, idle_windows = [], []
    admission_refusals, idle_at_refusal, occupied_at_refusal = 0, [], []
    probes, matched = {}, set()
    probe_rtts = []
    attempts, receipts, acknowledgements = set(), set(), set()
    # Full trace warm-up is necessary to reconstruct slot occupancy.
    for e in events:
        name, node = e.get("event"), e.get("node")
        t = e.get("time")
        if not isinstance(t, (int, float)) or t > end:
            continue
        inside = t >= start
        ns = e.get("observed_ns", e.get("monotonic_ns"))
        key = (node, e.get("socket_id"))
        if name == "phase1_inbound_admitted":
            inbound[key] = t
        elif name == "phase1_inbound_wait":
            idle[key] = t
            if e.get("completed_rounds",0)>0:
                persistent_waiting.add(key)
        elif name in {"phase1_inbound_read", "phase1_inbound_released"}:
            begin = idle.pop(key, None)
            persistent_waiting.discard(key)
            if begin is not None and t >= start:
                idle_windows.append(max(0, t-max(start, begin))*1000)
            if name == "phase1_inbound_released":
                begin = inbound.pop(key, None)
                if begin is not None and t >= start:
                    lifetimes.append(max(0,t-max(start,begin))*1000)
        if not inside:
            continue
        counts[name] += 1
        if e.get("peer") and name in {"beacon_received","unicast_probe_sent","peer_reply_received",
                "phase1_connect_end","phase1_attempt_finished","phase1_session_reused"}:
            pair_events[(node,e["peer"])][name]+=1
        info=e.get("tcp_info")
        if isinstance(info,dict):
            for field in ("rtt_us","rttvar_us","snd_cwnd_segments","unacked","lost","total_retrans"):
                if isinstance(info.get(field),int):
                    tcp_state[(name,field)].append(info[field])
        attempt_key=(node,e.get("attempt_id"))
        if name=="phase1_attempt_session_ready":
            ready[attempt_key]=(e.get("socket_id"),info)
        if name=="phase1_attempt_finished":
            before=ready.pop(attempt_key,None)
            if before and before[0]==e.get("socket_id") and isinstance(before[1],dict) and isinstance(info,dict):
                a,b=before[1].get("total_retrans"),info.get("total_retrans")
                if isinstance(a,int) and isinstance(b,int) and b>=a:
                    retrans_deltas.append(b-a)
        if name == "incoming_exchange_deferred":
            admission_refusals += 1
            occupied_at_refusal.append(sum(k[0] == node for k in inbound))
            idle_at_refusal.append(sum(k[0] == node for k in idle))
            persistent_at_refusal.append(sum(k[0]==node for k in persistent_waiting))
        if name == "phase1_connect_end":
            duration = (e["end_ns"]-e["begin_ns"])/1e6
            connects.append(duration)
            connect_samples.append({k:e.get(k) for k in ("node","peer","peer_ip","peer_port","begin_ns","end_ns",
                "begin_wall","end_wall","success","error","endpoints","tcp_info")}|{"duration_ms":duration})
            (connect_ok if e.get("success") else connect_fail).append(duration)
            if not e.get("success"):
                errors["connect:"+str(e.get("error"))] += 1
        elif name == "phase1_worker_started":
            workers.append((e["started_ns"]-e["scheduled_ns"])/1e6)
        elif name == "phase1_attempt_finished" and e.get("admitted"):
            duration = (e["end_ns"]-e["begin_ns"])/1e6
            (success_ms if e.get("success") else fail_ms).append(duration)
            if not e.get("success"):
                failures[str(e.get("phase"))] += 1
        elif name == "exchange":
            for k, v in e.get("phase_timings_ms", {}).items():
                phase_ms[k].append(v)
        elif name == "phase1_inbound_error":
            errors["inbound:"+str(e.get("phase"))+":"+str(e.get("error"))] += 1
        elif name == "unicast_probe_sent" and e.get("nonce"):
            probes[(node, e.get("peer"), e["nonce"])] = ns
        elif name == "peer_reply_received":
            k = (node, e.get("peer"), e.get("nonce"))
            if k in probes and k not in matched:
                matched.add(k)
                if isinstance(ns,int) and isinstance(probes[k],int) and ns >= probes[k]:
                    probe_rtts.append((ns-probes[k])/1e6)
        elif name == "bundle_forward_attempted" and e.get("exchange_id"):
            batch_key=(e["exchange_id"],e.get("bundle_id"))
            attempts.add(batch_key)
            attempt_pairs[batch_key]=(node,e.get("peer"))
        elif name == "phase1_batch_receipt" and e.get("exchange_id"):
            receipts.update((e["exchange_id"], b) for b in e.get("retained_ids", []))
        elif name == "bundle_forward_succeeded" and e.get("exchange_id"):
            acknowledgements.add((e["exchange_id"],e.get("bundle_id")))
    for batch_key,pair in attempt_pairs.items():
        pair_events[pair]["bundle_attempts"]+=1
        if batch_key in receipts:
            pair_events[pair]["receiver_retained_matches"]+=1
        if batch_key in acknowledgements:
            pair_events[pair]["sender_ack_matches"]+=1
    return dict(events=dict(counts), connect_all_ms=distribution(connects),
                connect_samples=connect_samples,
                tcp_info_distributions={name+":"+field:distribution(v) for (name,field),v in tcp_state.items()},
                attempt_tcp_total_retrans_delta=distribution(retrans_deltas),
                per_directed_peer=[dict(node=n,peer=p,**dict(c)) for (n,p),c in pair_events.items()],
                connect_success_ms=distribution(connect_ok), connect_failed_ms=distribution(connect_fail),
                fresh_connect_success_fraction=ratio(len(connect_ok),len(connects)),
                worker_dispatch_ms=distribution(workers), successful_attempt_ms=distribution(success_ms),
                failed_attempt_ms=distribution(fail_ms), failure_phases=dict(failures), errors=dict(errors),
                outbound_abort_fraction=ratio(len(fail_ms),len(fail_ms)+len(success_ms)),
                successful_phase_timings_ms={k:distribution(v) for k,v in phase_ms.items()},
                inbound_completed_lifetime_ms=distribution(lifetimes),
                inbound_completed_wait_ms=distribution(idle_windows),
                inbound_unclosed_at_end=len(inbound), inbound_waiting_at_end=len(idle),
                inbound_admission_refusals=admission_refusals,
                inbound_observed_occupancy_at_refusal=distribution(occupied_at_refusal),
                inbound_waiting_at_refusal=distribution(idle_at_refusal),
                inbound_persistent_waiting_at_refusal=distribution(persistent_at_refusal),
                probes_sent=len(probes), matched_probe_replies=len(matched),
                observed_probe_reply_fraction=ratio(len(matched),len(probes)),
                probe_reply_ms=distribution(probe_rtts),
                bundle_attempts=len(attempts), receiver_retained_matches=len(attempts & receipts),
                sender_ack_matches=len(attempts & acknowledgements),
                retained_without_sender_ack=len((attempts & receipts)-acknowledgements),
                unmatched_attempts=len(attempts-receipts-acknowledgements),
                note="Receipts prove possession at receipt snapshot, not new admission. Unmatched attempts have unknown delivery; waiting includes next-summary reception, not necessarily idle CPU.")


def router_events(run_dir):
    # Read each router in trace order rather than loading all payloads.
    # Per-router lifecycle and probe events need only per-router order. Receiver
    # receipts are joined by global batch UUID independently of file order.
    for path in sorted((run_dir/"traces").glob("router-*.jsonl*")):
        yield from phase0._iter_jsonl(path)


def quorum_summary(path, start, end):
    orders = {}
    if not path.is_file():
        return None
    for e in phase0._iter_jsonl(path):
        t = e.get("time")
        if not isinstance(t,(int,float)) or not start <= t <= end:
            continue
        name, order = e.get("event"), e.get("order_id")
        if not order or name not in {"payment_created","transfer_order_delivered_to_authority",
                "authority_signed_transfer","signed_transfer_order_delivered_to_collector","confirmation_created"}:
            continue
        epoch = e.get("epoch")
        key = (str(order),epoch)
        row = orders.setdefault(key,dict(created=False,reached=set(),signed=set(),delivered=set(),valid=set(),confirmed=False))
        if name == "payment_created":
            row["created"] = True
        elif name == "transfer_order_delivered_to_authority" and e.get("node_role") == "authority":
            row["reached"].add(e.get("node"))
        elif name == "authority_signed_transfer" and e.get("authority"):
            row["signed"].add(e["authority"])
        elif name == "signed_transfer_order_delivered_to_collector" and e.get("authority") and e.get("node") == e.get("collector"):
            row["delivered"].add(e["authority"])
            if all(e.get(k) is True for k in ("signature_valid","payer_signature_valid","matches_created_order","accepted_by_collector")):
                row["valid"].add(e["authority"])
        elif name == "confirmation_created":
            row["confirmed"] = True
    result = []
    for (order,epoch), row in orders.items():
        if row["created"]:
            result.append(dict(order_id=order,epoch=epoch,confirmed=row["confirmed"],
                               **{k:sorted(row[k]) for k in ("reached","signed","delivered","valid")}))
    return result


def geometry_summary(path, start, end, radius=30):
    if not path.is_file():
        return None
    previous = None
    seconds, pair_seconds, samples, incomplete = 0.,0.,0,0
    for row in phase0._iter_jsonl(path):
        t = row["time"]
        if start<=t<=end:
            samples += 1
            incomplete += len(row["positions"]) != 24
        if previous is not None:
            duration = max(0,min(t,end)-max(start,previous["time"]))
            if 0 < t-previous["time"] <= 2.5 and duration and len(previous["positions"]) == 24:
                p=list(previous["positions"].values())
                pair_seconds += duration*sum(math.dist(a,b)<=radius for i,a in enumerate(p) for b in p[i+1:])
                seconds += duration
        if t>end:
            break
        previous = row
    return dict(samples=samples,incomplete_samples=incomplete,covered_seconds=seconds,
                nominal_pair_contact_seconds=pair_seconds,
                mean_pairs_within_nominal_range=ratio(pair_seconds,seconds),
                note="Left-endpoint 1 s geometry approximation; not PHY or transport reachability.")


def analyze(run_dir):
    report=json.loads((run_dir/"benchmark.json").read_text())
    timing=report["timing"]
    start,end=timing["started_at"],timing["ended_at"]
    out=analyze_events(router_events(run_dir),start,end)
    capture_status,kernel_syn,arp=read_headers(run_dir/"phase1_handshakes")
    flows=native_syn_frames(run_dir/"radio_v2.jsonl.gz")
    correlate(out["connect_samples"],flows,capture_status,kernel_syn,arp)
    samples=out["connect_samples"]
    out["handshake_summary"]={
        "kernel_capture_usable_nodes":sum(v.get("usable",False) for v in capture_status.values()),
        "native_tuple_attributed":sum(c.get("native_syn") is not None for c in samples),
        "native_syn_observed":sum(bool((c.get("native_syn") or {}).get("syn",{}).get("frame_ids")) for c in samples),
        "native_repeated_syn_frame_ids":sum((c.get("native_syn") or {}).get("syn",{}).get("repeated_sequence_frame_ids",0) for c in samples),
        "native_syn_mac_retry_attempts":sum((c.get("native_syn") or {}).get("syn",{}).get("mac_retry_attempts",0) for c in samples),
        "arp_candidate_request_reply_ms":distribution([c["arp_candidate_request_reply_ms"] for c in samples
                            if c.get("arp_candidate_request_reply_ms") is not None]),
        "native_first_syn_enqueue_after_connect_ms":distribution([c["native_syn"]["first_syn_enqueue_after_connect_ms"]
                            for c in samples if c.get("native_syn") and c["native_syn"]["first_syn_enqueue_after_connect_ms"] is not None]),
        "capture_status":capture_status}
    out.update(run_id=run_dir.name, timing=timing,
               payment_summary=report["payment_metrics"]["summary"],
               quorum=quorum_summary(run_dir/"traces/payments.jsonl",start,end),
               geometry=geometry_summary(run_dir/"phase1_positions.jsonl",start,end),
               limitations=["Native SYN matching uses socket tuples or unique kernel SYN candidates and a monotonic window; unmatched is not proof of no traffic.",
                            "ARP request/reply timing is a candidate observation, not a causal decomposition of connect time.",
                            "TCP_INFO is a socket snapshot; total_retrans deltas are available only for matched attempts.",
                            "No effective per-station TX power observation.",
                            "No matched diagnostic-off run; compare Phase 0 descriptively, not as causal proof."])
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("plan","run","report"))
    parser.add_argument("--cases",nargs="+",choices=tuple(CASES),default=list(CORE))
    parser.add_argument("--output-root",type=Path,required=True)
    parser.add_argument("--report-dir",type=Path)
    parser.add_argument("--capture-handshakes",action="store_true",help="Optional filtered tcpdump ARP/SYN/RST headers in station namespaces")
    args=parser.parse_args()
    root=args.output_root.resolve()
    spec=phase0.load_spec()
    if args.action=="run":
        if os.geteuid()!=0 or not os.environ.get("WMEDIUMD_DIR"):
            raise SystemExit("Use sudo env WMEDIUMD_DIR=/absolute/path/to/wmediumd ...")
        if args.capture_handshakes and not shutil.which("tcpdump"):
            raise SystemExit("Install tcpdump or omit --capture-handshakes before running")
        if subprocess.check_output(["git","status","--porcelain"],cwd=ROOT,text=True).strip():
            raise SystemExit("Use a clean committed checkout for experiments")
    if args.action in {"run","plan"}:
        for case in args.cases:
            topology,rate,seed=CASES[case]
            target=root/case
            command=phase0.benchmark_command(spec,target,topology,rate,seed)
            if args.action=="plan":
                import shlex
                print(shlex.join(command))
                continue
            env=dict(os.environ,**phase0.ENV,MESHPAY_PHASE1_DIAGNOSTICS="1",
                     MESHPAY_PHASE1_CAPTURE="1" if args.capture_handshakes else "0")
            reserve_run(target,phase0.resolved_config(command),root=ROOT,
                        baseline_id=spec["baseline_id"],command=command,purpose="phase1_tcp_diagnostics",
                        instrumentation={"phase1":True,"effective_relevant_environment":{
                            k:v for k,v in env.items() if k.startswith(("MESHPAY_","WMEDIUMD_"))},
                            "kernel_tcp_settings":phase0.kernel_tcp_settings()})
            with (target/"console.log").open("w") as stream:
                result=subprocess.run(command,cwd=ROOT,env=env,stdout=stream,stderr=subprocess.STDOUT)
            write_new_json(target/"phase1_status.json",{"exit_code":result.returncode})
            print(case,result.returncode,flush=True)
            if result.returncode:
                raise SystemExit("Benchmark failed; inspect console.log; preserve run and use fresh output root.")
        if args.action=="plan":
            return
    destination=args.report_dir or root/"analysis"
    destination.mkdir(parents=True,exist_ok=True)
    results=[]
    for case in args.cases:
        path=root/case
        if not (path/"phase1_status.json").is_file() or json.loads((path/"phase1_status.json").read_text()).get("exit_code")!=0:
            results.append(dict(run_id=case,status="missing_or_failed"))
            continue
        try:
            row=analyze(path)
            row["status"]="observed"
            results.append(row)
        except (OSError,ValueError,KeyError,EOFError) as exc:
            results.append(dict(run_id=case,status="analysis_failed",error=str(exc)))
    (destination/"phase1_report.json").write_text(json.dumps(results,indent=2,allow_nan=False)+"\n")
    with (destination/"phase1_summary.csv").open("w",newline="") as stream:
        fields=["run_id","status","connect_success_fraction","connect_success_p95_ms","connect_failed_p95_ms",
                "outbound_abort_fraction","inbound_admission_refusals","receiver_retained_matches","sender_ack_matches"]
        writer=csv.DictWriter(stream,fieldnames=fields)
        writer.writeheader()
        for row in results:
            writer.writerow(dict(run_id=row["run_id"],status=row["status"],
                connect_success_fraction=row.get("fresh_connect_success_fraction"),
                connect_success_p95_ms=row.get("connect_success_ms",{}).get("p95"),
                connect_failed_p95_ms=row.get("connect_failed_ms",{}).get("p95"),
                **{k:row.get(k) for k in fields[5:]}))
    print(destination/"phase1_report.json")


if __name__=="__main__":
    main()
