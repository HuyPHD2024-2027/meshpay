"""Native v2 TCP-workload MAC diagnostics; no transport or radio changes."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
from statistics import mean

from meshpay.analysis.radio.pure_airtime import union_ns


def occupancy(intervals, begin, end):
    """Time-weighted outstanding frames, including in-flight frames."""
    changes = Counter()
    for a, b in intervals:
        a, b = max(a, begin), min(b, end)
        if a < b:
            changes[a] += 1
            changes[b] -= 1
    depth = area = busy = peak = 0
    last = begin
    for t, delta in sorted(changes.items()):
        area += depth * (t-last)
        busy += (t-last) if depth else 0
        depth += delta
        peak = max(peak, depth)
        last = t
    return dict(mean_outstanding=area/(end-begin),
                nonempty_fraction=busy/(end-begin), peak_outstanding=peak)


def summarize(records, frequency=5180):
    enqueues, terminal, delivery, attempts = {}, {}, {}, {}
    members = defaultdict(set)
    tcp = {}
    drain = None
    header = None
    for row in records:
        event = row.get("event")
        if event == "header":
            if header is not None or row.get("schema_version") != 2:
                raise ValueError("one native schema v2 trace required")
            header = row
        elif event == "shutdown_drain":
            drain = row
        elif event == "enqueue":
            fid = row["frame_id"]
            if fid in enqueues:
                raise ValueError("duplicate enqueue")
            enqueues[fid] = row
        elif event == "delivery":
            fid = row["frame_id"]
            if fid in delivery:
                raise ValueError("duplicate delivery")
            delivery[fid] = row
        elif event == "attempt":
            fid = row["frame_id"]
            key = (row["aggregate_id"], row["stage"], row["start_ns"])
            # Aggregate members share physical timing; do not sum it per member.
            physical = {k: row[k] for k in ("src_idx", "frequency_mhz", "he_su",
                "start_ns", "rf_end_ns", "completion_ns", "response_rf_ns",
                "service_ns", "psdu_bytes", "success", "stage")}
            if key in attempts and attempts[key] != physical:
                raise ValueError("inconsistent aggregate attempt")
            attempts[key] = physical
            members[key].add(fid)
            if "tcp" in row:
                if fid in tcp and tcp[fid] != row["tcp"]:
                    raise ValueError("inconsistent TCP metadata")
                tcp[fid] = row["tcp"]
            if row["terminal"]:
                if fid in terminal:
                    raise ValueError("multiple terminal attempts")
                terminal[fid] = row
    if header is None or not drain or drain.get("pending") is not False:
        raise ValueError("complete drained native trace required")
    if set(enqueues) != set(terminal) or set(enqueues) != set(delivery):
        raise ValueError("incomplete frame lifecycle")
    selected = {fid for fid, row in terminal.items()
                if row["frequency_mhz"] == frequency}
    if not selected:
        raise ValueError("no frames at requested frequency")
    begin = min(enqueues[f]["enqueue_ns"] for f in selected)
    end = max(terminal[f]["completion_ns"] for f in selected)
    if end <= begin:
        raise ValueError("empty observation interval")
    seconds = (end-begin)/1e9
    groups = defaultdict(list)
    for f in selected:
        e, t = enqueues[f], terminal[f]
        if t["completion_ns"] < e["enqueue_ns"]:
            raise ValueError("negative frame lifetime")
        groups[e["src_idx"]].append(f)
    rows = []
    for src, ids in sorted(groups.items()):
        he = [f for f in ids if terminal[f]["he_su"]]
        payload = [f for f in ids if tcp.get(f, {}).get("payload_bytes", 0)>0]
        ack = [f for f in ids if f in tcp and tcp[f]["payload_bytes"] == 0
               and tcp[f]["flags"] == 16]
        delivered = [f for f in payload if delivery[f]["delivered"]]
        life = [(enqueues[f]["enqueue_ns"], terminal[f]["completion_ns"]) for f in he]
        row = dict(station=src, frames=len(ids), he_frames=len(he),
                   frame_arrivals_per_s=len(ids)/seconds,
                   he_arrivals_per_s=len(he)/seconds,
                   tcp_payload_frames=len(payload), standalone_tcp_ack_frames=len(ack),
                   delivered_tcp_payload_bytes=sum(tcp[f]["payload_bytes"] for f in delivered),
                   mean_he_frame_lifetime_us=mean((b-a)/1000 for a,b in life) if life else None)
        row.update(occupancy(life, begin, end))
        rows.append(row)
    physical = [(k,a) for k,a in attempts.items() if a["frequency_mhz"]==frequency]
    he = [(k,a) for k,a in physical if a["he_su"]]
    intervals = [(a["start_ns"],a["rf_end_ns"]) for _,a in physical]
    intervals += [(a["completion_ns"]-a["response_rf_ns"],a["completion_ns"])
                  for _,a in physical if a["response_rf_ns"]]
    busy = union_ns((max(a,begin),min(b,end)) for a,b in intervals
                    if max(a,begin)<min(b,end))
    return dict(revision=header.get("revision"), frequency_mhz=frequency,
        observation_kind="full selected-channel frame lifecycle; includes setup and teardown",
        observation_seconds=seconds, frames=len(selected), physical_attempts=len(physical),
        he_attempts=len(he), he_failed_attempts=sum(not a["success"] for _,a in he),
        he_retry_attempts=sum(a["stage"]>0 for _,a in he),
        he_aggregate_member_histogram=dict(sorted(Counter(len(members[k]) for k,_ in he).items())),
        rf_busy_fraction=busy/(end-begin), stations=rows,
        limitations=["Outstanding HE frames include in-flight frames, not only ready queue.",
        "Delivered TCP payload counts MAC-delivered bytes, including possible TCP retransmissions.",
        "Full trace interval is not a steady-state measurement window.",
        "Application backlog and outstanding frames do not prove MAC saturation.",
        "Failed attempts are not necessarily collisions; no direct freeze decomposition."])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--frequency", type=int, default=5180)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    opener = gzip.open if args.trace.suffix == ".gz" else open
    with opener(args.trace, "rt", encoding="utf-8") as stream:
        report = summarize((json.loads(line) for line in stream if line.strip()), args.frequency)
    with args.output.open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
