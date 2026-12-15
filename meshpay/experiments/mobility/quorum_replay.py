"""Replay honest signed deliveries with fixed timing and station transit omissions.

Run python3 -m meshpay.experiments.mobility.quorum_replay from the repository root.
No new paths, contention changes or simulated votes. Restricted to equal weights.
"""
import csv
import json
from itertools import combinations
from math import comb, inf
from statistics import median, mean

from .relay_exposure import ROOT, OUTPUT, STATIONS


def read_run(folder):
    benchmark = json.loads((folder / "benchmark.json").read_text())
    start = benchmark["timing"]["started_at"]
    metadata = json.loads((folder / "byzantine_metadata.json").read_text())
    weights = metadata["authorities"]["weights"]
    if (len(weights) != 8 or len(set(weights.values())) != 1 or
            metadata["authorities"]["byzantine"] or metadata["users"]["byzantine"]):
        raise ValueError("Expected eight equal honest authorities and honest users")
    created, requests, replies, confirmed = {}, {}, {}, {}
    with (folder / "payment.log").open() as stream:
        for e in map(json.loads, stream):
            oid, t = e.get("order_id"), e["time"] - start
            if t > 180:
                continue
            if e["event"] == "payment_created":
                created[oid] = t
                replies[oid] = {}
            elif e["event"] == "confirmation_created":
                if e["quorum_epoch"] != 0:
                    raise ValueError("Weight changes are unsupported")
                confirmed.setdefault(oid, t)
            elif e["event"] == "payment_payload_delivered":
                hops = e["hops"]
                mask = 0
                for node in hops[1:-1]:
                    if node not in weights and node not in (hops[0], hops[-1]):
                        mask |= STATIONS[node]
                if e["payload_type"] == "transfer_order":
                    requests[oid, hops[-1]] = mask
                if e["payload_type"] == "signed_transfer_order":
                    authority = hops[0]
                    if authority not in weights or authority in replies[oid]:
                        raise ValueError("Unexpected or duplicate reply")
                    replies[oid][authority] = (t, mask | requests[oid, authority])
    if len(created) != 240 or max(created.values()) > 120:
        raise ValueError("Expected 240 submissions with full 60 s follow-up")
    for oid, s in created.items():
        arrivals = sorted(replies[oid].values())
        q = arrivals[5][0] if len(arrivals) >= 6 else inf
        yield s, q, confirmed.get(oid, inf), arrivals


def retained(paths):
    # A payment survives if any six recorded round trips avoid the selected set.
    # For r intact replies, sum_j (-1)^(j-6) C(j-1,5) C(r,j) = 1{r>=6}.
    size = 1 << len(STATIONS)
    count = [0] * size
    for masks in paths:
        for j in range(6, len(masks)+1):
            for subset in combinations(masks, j):
                union = 0
                for mask in subset:
                    union |= mask
                count[union] += (-1)**(j-6) * comb(j-1, 5)
    for bit in STATIONS.values():
        for m in range(size):
            if bit & m:
                count[m] += count[m ^ bit]
    groups = [[] for _ in range(17)]
    for m, n in enumerate(count):
        groups[16-m.bit_count()].append(n)
    return groups


def main(output=OUTPUT):
    output.mkdir(exist_ok=True, parents=True)
    runs = {i: list(read_run(ROOT / ("mobile2" if i == 20 else f"mobile2_seed{i}")))
            for i in range(20,25)}
    pooled = sum(runs.values(), [])
    with (output / "quorum.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow("seed n replies60 iid60_frac q60 cert60 q180 cert180 q_median_s cert_median_s".split())
        for seed, rows in [*runs.items(), ("pooled", pooled)]:
            n60 = sum(t-s <= 60 for s, _, _, arrivals in rows for t, _ in arrivals)
            p = n60 / (8*len(rows))
            iid = sum(comb(8,k)*p**k*(1-p)**(8-k) for k in range(6,9))
            delays = [[r[i]-r[0] for r in rows if r[i] < inf] for i in (1,2)]
            writer.writerow([seed, len(rows), n60, iid, *(sum(t <= 60 for t in d) for d in delays),
                             *map(len, delays), *map(median, delays)])
    with (output / "fixed_paths.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow("k station_pct placements mean_q60 min_q180 mean_q180 max_q180 mean_quorums_per_s".split())
        early = retained([[m for t,m in a if t-s <= 60] for s,_,_,a in pooled])
        full = retained([[m for t,m in a] for _,_,_,a in pooled])
        for k, group in enumerate(full):
            writer.writerow([k, 100*k/16, len(group), mean(early[k]), min(group),
                             mean(group), max(group), mean(group)/900])


if __name__ == "__main__":
    main()
