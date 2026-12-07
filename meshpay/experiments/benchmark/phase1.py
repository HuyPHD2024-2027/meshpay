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
         "mobile2_seed21": ("mobile", 2.0, 21),
         "mobile2_seed22": ("mobile", 2.0, 22),
         "mobile2_seed23": ("mobile", 2.0, 23),
         "mobile2_seed24": ("mobile", 2.0, 24),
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


def validate_run(run_dir, case, report):
    errors=[]
    for name in ("manifest.json","requested_config.json","benchmark_config.json","radio_provenance.json",
                 "radio_v2.jsonl.gz","payment.log","network_raw.jsonl","phase1_positions.jsonl","traces/payments.jsonl"):
        if not (run_dir/name).is_file():
            errors.append("missing:"+name)
    if errors:
        return errors
    topology,rate,seed=CASES[case]
    baseline_index=json.loads((ROOT/"docs/experiments/phase0_artifacts/phase0_provenance.json").read_text())
    baseline=next(row for row in baseline_index["selected_runs"]
                  if row["run_id"]==phase0.run_id(topology,rate,seed))
    manifest=json.loads((run_dir/"manifest.json").read_text())
    requested=json.loads((run_dir/"requested_config.json").read_text())
    effective=json.loads((run_dir/"benchmark_config.json").read_text())
    radio=json.loads((run_dir/"radio_provenance.json").read_text())
    if not manifest.get("source_commit") or not manifest.get("source_hashes"):
        errors.append("source_provenance")
    if manifest.get("configuration_sha256")!=phase0._canonical_sha256(requested):
        errors.append("configuration_hash")
    if any(requested.get(k)!=v for k,v in baseline["routing_configuration"].items() if k!="log_dir"):
        errors.append("baseline_configuration")
    if any(effective.get(k)!=v for k,v in requested.items()):
        errors.append("requested_vs_effective_config")
    if manifest.get("resolved_legacy_transport")!=baseline["resolved_transport"]:
        errors.append("baseline_transport")
    if manifest.get("instrumentation",{}).get("kernel_tcp_settings")!=baseline["tcp_settings"]["sysctls"]:
        errors.append("baseline_kernel_tcp_settings")
    if radio.get("radio_parameters")!=requested:
        errors.append("radio_parameters")
    if radio.get("executable_sha256")!=baseline["radio_binary_sha256"] or radio.get("source_fingerprint")!=baseline["radio_source_fingerprint"]:
        errors.append("radio_fingerprint")
    env=radio.get("environment",{})
    for k in ("WMEDIUMD_WIFI6_MCS","WMEDIUMD_WIFI6_BW_MHZ","WMEDIUMD_CONTENTION_VERSION","WMEDIUMD_CONTENTION_SEED"):
        if env.get(k)!=baseline["radio_environment"].get(k):
            errors.append("radio_environment:"+k)
    timing=report.get("timing",{})
    duration=timing.get("traffic_duration_s")
    p=report.get("payment_metrics",{}).get("summary",{})
    if not isinstance(duration,(int,float)) or abs(duration-120)>1.2:
        errors.append("traffic_duration")
    if p.get("payments_created")!=math.ceil(rate*120) or p.get("payments_failed_to_submit")!=0 or p.get("payments_skipped")!=0:
        errors.append("payment_generation")
    q=report.get("weighted_quorum",{})
    if q.get("epoch")!=0 or q.get("weights")!={f"auth{i}":125000 for i in range(1,9)}:
        errors.append("quorum_weights")
    if len(list((run_dir/"traces").glob("router-*.jsonl*")))!=24:
        errors.append("router_trace_count")
    errors.extend(phase0.trace_integrity_errors(run_dir))
    return errors


def analyze(run_dir):
    report=json.loads((run_dir/"benchmark.json").read_text())
    validity_errors=validate_run(run_dir,run_dir.name,report)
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
    out.update(run_id=run_dir.name, timing=timing, validity_errors=validity_errors,
               baseline_comparable=not validity_errors,
               payment_summary=report["payment_metrics"]["summary"],
               quorum=quorum_summary(run_dir/"traces/payments.jsonl",start,end),
               geometry=geometry_summary(run_dir/"phase1_positions.jsonl",start,end),
               limitations=["Native SYN matching uses socket tuples or unique kernel SYN candidates and a monotonic window; unmatched is not proof of no traffic.",
                            "ARP request/reply timing is a candidate observation, not a causal decomposition of connect time.",
                            "TCP_INFO is a socket snapshot; total_retrans deltas are available only for matched attempts.",
                            "No effective per-station TX power observation.",
                            "No matched diagnostic-off run; compare Phase 0 descriptively, not as causal proof."])
    return out


def write_figures(destination,results):
    observed=[r for r in results if r.get("status")=="observed"]
    if not observed:
        return
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    def save(fig,name):
        for suffix in ("pdf","png"):
            fig.savefig(destination/(name+"."+suffix),bbox_inches="tight")
        plt.close(fig)
    fig,ax=plt.subplots(figsize=(6,4),layout="constrained")
    for row in observed:
        for success,style in ((True,"-"),(False,"--")):
            values=sorted(c["duration_ms"] for c in row["connect_samples"] if c.get("success") is success)
            if values:
                ax.step(values,[(i+1)/len(values) for i in range(len(values))],where="post",linestyle=style,
                        label=row["run_id"]+(" success" if success else " failure"))
    ax.set_xlabel("Fresh TCP connect duration (ms)")
    ax.set_ylabel("Empirical cumulative fraction")
    ax.grid(alpha=.2)
    if ax.get_legend_handles_labels()[0]:
        ax.legend(fontsize=8)
    save(fig,"phase1_connect_cdf")
    phases=sorted({p for r in observed for p in r["failure_phases"]})
    if phases:
        fig,ax=plt.subplots(figsize=(6,4),layout="constrained")
        width=.8/len(observed)
        for i,row in enumerate(observed):
            ax.bar([j-.4+width*(i+.5) for j in range(len(phases))],
                   [row["failure_phases"].get(p,0) for p in phases],width,label=row["run_id"])
        ax.set_xticks(range(len(phases)),phases,rotation=25)
        ax.set_ylabel("Failed admitted outbound attempts")
        ax.legend()
        save(fig,"phase1_failure_phases")
    if any(r.get("quorum") for r in observed):
        fig,axes=plt.subplots(1,len(observed),figsize=(4*len(observed),3.4),sharey=True,layout="constrained")
        if len(observed)==1:
            axes=[axes]
        for ax,row in zip(axes,observed):
            q=row.get("quorum") or []
            for field in ("reached","signed","delivered","valid"):
                hist=Counter(len(o[field]) for o in q)
                ax.plot(range(9),[hist.get(i,0) for i in range(9)],marker="o",label=field)
            ax.axvline(6,linestyle=":",color="gray")
            ax.set_title(row["run_id"])
            ax.set_xlabel("Distinct authorities")
        axes[0].set_ylabel("Created orders")
        axes[-1].legend(fontsize=8)
        save(fig,"phase1_quorum_funnel")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("plan","run","report"))
    parser.add_argument("--cases",nargs="+",choices=tuple(CASES),default=list(CORE))
    parser.add_argument("--output-root",type=Path,required=True)
    parser.add_argument("--report-dir",type=Path)
    parser.add_argument("--full-archive",action="store_true",help="Archive all raw traces instead of summary reports only")
    parser.add_argument("--keep-raw",action="store_true",help="Keep successful campaign as a directory instead of a verified archive")
    parser.add_argument("--capture-handshakes",action="store_true",help="Optional filtered tcpdump ARP/SYN/RST headers in station namespaces")
    parser.add_argument("--continuous-contact",action="store_true",help="Enable TCPCLv4 multi-round continuous contact draining (overrides phase0 --no-continuous-contact).")
    parser.add_argument("--max-bundles-per-exchange",type=int,default=None,help="Override phase0 max bundles per exchange.")
    parser.add_argument("--bundle-ttl",type=float,default=None,help="Override application-chosen BPv7 bundle lifetime in seconds.")
    parser.add_argument("--payment-rate",type=float,default=None,help="Override offered payment rate (tx/s) for capacity testing.")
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
            if args.continuous_contact:
                command=["--continuous-contact" if tok=="--no-continuous-contact" else tok for tok in command]
            if args.max_bundles_per_exchange is not None:
                idx=command.index("--max-bundles-per-exchange")
                command[idx+1]=str(args.max_bundles_per_exchange)
            if args.bundle_ttl is not None:
                command.extend(["--bundle-ttl",f"{args.bundle_ttl:g}"])
            if args.payment_rate is not None:
                idx=command.index("--payment-rate")
                command[idx+1]=f"{args.payment_rate:g}"
            if args.action=="plan":
                import shlex
                print(shlex.join(command))
                continue
            env=dict(os.environ,**phase0.ENV,MESHPAY_PHASE1_DIAGNOSTICS="1",
                     MESHPAY_PHASE1_CAPTURE="1" if args.capture_handshakes else "0")
            if args.continuous_contact:
                env["MESHPAY_DTN_CONTINUOUS_CONTACT"]="1"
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
            row["status"]="observed" if row["baseline_comparable"] else "not_baseline_comparable"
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
    write_figures(destination,results)
    print(destination/"phase1_report.json")
    if args.action=="run" and not args.keep_raw and destination.resolve()==(root/"analysis").resolve():
        from meshpay.experiments.benchmark.result_archive import archive, summary_archive, completed_campaign
        if completed_campaign(root):
            print("Final result:", (archive if args.full_archive else summary_archive)(root, remove=True))
        else:
            print("Raw results preserved: campaign is incomplete or not baseline-comparable.")


if __name__=="__main__":
    main()
