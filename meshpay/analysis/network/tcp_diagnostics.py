"""Conservative handshake joins from optional kernel headers and native radio trace.

Separate kernel TCP SYN frame observations from MAC retries. Absence of a
matched observation is not proof of absent traffic. Failed socket tuples are
only inferred when the kernel capture has exactly one candidate.
"""
from __future__ import annotations

from collections import defaultdict
import gzip
import json
import re

IP = r"(?:\d{1,3}\.){3}\d{1,3}"
TCP = re.compile(rf"({IP})\.(\d+) > ({IP})\.(\d+): Flags \[([^\]]+)\]")
ARP_REQUEST = re.compile(rf"ARP, Request who-has ({IP}) tell ({IP})")
ARP_REPLY = re.compile(rf"ARP, Reply ({IP}) is-at")


def read_headers(directory):
    status_path = directory / "status.json"
    if not status_path.is_file():
        return {}, {}, {}
    status = json.loads(status_path.read_text())
    syn, arp = defaultdict(list), defaultdict(list)
    for node, metadata in status.items():
        path = directory / (node+".txt")
        err = directory / (node+".stderr")
        drop = re.search(r"(\d+) packets dropped by kernel", err.read_text(errors="replace")) if err.is_file() else None
        metadata["kernel_drops"] = int(drop.group(1)) if drop else None
        metadata["usable"] = (path.is_file() and metadata.get("exit_code")==0
                              and not metadata.get("forced_stop") and metadata["kernel_drops"]==0)
        if not path.is_file():
            continue
        with path.open(errors="replace") as stream:
            for line in stream:
                try:
                    ts = float(line.split()[0])
                except (IndexError, ValueError):
                    continue
                m = TCP.search(line)
                if m:
                    src,sport,dst,dport,flags = m.groups()
                    if "S" in flags and "." not in flags:
                        syn[(node,dst,int(dport))].append((ts,(src,int(sport),dst,int(dport))))
                m = ARP_REQUEST.search(line)
                if m:
                    arp[(node,m.group(1))].append((ts,"request",m.group(2)))
                m = ARP_REPLY.search(line)
                if m:
                    arp[(node,m.group(1))].append((ts,"reply",None))
    return status,syn,arp


def native_syn_frames(path):
    if not path.is_file():
        return None
    flows=defaultdict(dict)
    with gzip.open(path,"rt",encoding="utf-8") as stream:
        for line in stream:
            if '"event":"attempt"' not in line or '"tcp":' not in line:
                continue
            row=json.loads(line)
            tcp=row.get("tcp",{})
            flags=tcp.get("flags",0)
            if not flags & 2:
                continue
            flow=(tcp["src"],tcp["sport"],tcp["dst"],tcp["dport"])
            f=flows[flow].setdefault(row["frame_id"],
                dict(enqueue_ns=row["enqueue_ns"], seq=tcp["seq"], ack=bool(flags&16), attempts={}))
            f["attempts"][(row["stage"],row["start_ns"])]=bool(row["success"])
    return flows


def correlate(connects, flows, status, kernel_syn, arp):
    for c in connects:
        node,peer,port=c.get("node"),c.get("peer_ip"),c.get("peer_port")
        wall0,wall1=c.get("begin_wall"),c.get("end_wall")
        kernel_usable=status.get(node,{}).get("usable",False)
        endpoints=c.get("endpoints")
        flow=tuple(endpoints[0]+endpoints[1]) if endpoints else None
        basis="socket_endpoints" if flow else None
        c["kernel_capture_usable"]=kernel_usable
        if kernel_usable and wall0 is not None and wall1 is not None:
            candidates={f for t,f in kernel_syn.get((node,peer,port),[]) if wall0<=t<=wall1}
            c["kernel_syn_tuple_candidates"]=len(candidates)
            if flow is None and len(candidates)==1:
                flow=next(iter(candidates)); basis="unique_kernel_syn_tuple_candidate"
            if flow:
                kernel_times=sorted(t for t,f in kernel_syn.get((node,peer,port),[])
                                    if f==flow and wall0<=t<=wall1)
                c["kernel_syn_observations"]=len(kernel_times)
                c["kernel_first_syn_after_connect_ms"]=(kernel_times[0]-wall0)*1000 if kernel_times else None
            candidates=sorted((t,kind) for t,kind,source in arp.get((node,peer),[])
                       if wall0<=t<=wall1 and (kind=="reply" or not flow or source==flow[0]))
            c["arp_peer_request_observations"]=sum(k=="request" for _,k in candidates)
            c["arp_peer_reply_observations"]=sum(k=="reply" for _,k in candidates)
            request=next((t for t,k in candidates if k=="request"),None)
            reply=next((t for t,k in candidates if k=="reply" and request is not None and t>=request),None)
            c["arp_candidate_request_reply_ms"]=(reply-request)*1000 if reply is not None else None
        c["native_tuple_basis"]=basis
        if flow is None or flows is None:
            c["native_syn"]=None
            continue
        begin,end=c["begin_ns"],c["end_ns"]
        reverse=flow[2:]+flow[:2]
        syn=[f for f in flows.get(flow,{}).values()
             if not f["ack"] and begin<=f["enqueue_ns"]<=end]
        synack=[f for f in flows.get(reverse,{}).values()
                if f["ack"] and begin<=f["enqueue_ns"]<=end]
        def describe(frames):
            attempts=[(stage,ok) for f in frames for (stage,ts),ok in f["attempts"].items() if ts<=end]
            return dict(frame_ids=len(frames), repeated_sequence_frame_ids=len(frames)-len({f["seq"] for f in frames}),
                        mac_attempts=len(attempts), mac_retry_attempts=sum(stage>0 for stage,_ in attempts),
                        mac_failed_attempts=sum(not ok for _,ok in attempts))
        c["native_syn"]={"syn":describe(syn),"synack":describe(synack),
                         "first_syn_enqueue_after_connect_ms":(min(f["enqueue_ns"] for f in syn)-begin)/1e6 if syn else None}
    return connects
