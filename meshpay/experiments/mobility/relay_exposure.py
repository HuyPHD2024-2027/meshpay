"""Audit original six-signer paths under hypothetical station transit omissions.

Run from the repository root with python3 -m meshpay.experiments.mobility.relay_exposure.
No rerouting, alternate signers or changes in timing are simulated.
"""
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean

ROOT = Path("results/pr2_tcpcl_20261207_232100")
OUTPUT = Path("results/relay_sensitivity_20_24")
STATIONS = {f"sta{i+1}": 1 << i for i in range(16)}


def certificate_masks(folder, seed):
    meta = json.loads((folder / "byzantine_metadata.json").read_text())
    weights = meta["authorities"]["weights"]
    if (meta["seed"] != seed or meta["authorities"]["byzantine"] or meta["users"]["byzantine"]
            or len(weights) != 8 or len(set(weights.values())) != 1):
        raise ValueError(f"Unexpected baseline in {folder}")
    start = json.loads((folder / "benchmark.json").read_text())["timing"]["started_at"]
    created, certs, deliveries = {}, {}, {}
    with (folder / "payment.log").open() as stream:
        for event in map(json.loads, stream):
            oid = event.get("order_id")
            if event["event"] == "payment_created":
                created[oid] = event["time"]
            elif event["event"] == "confirmation_created" and event["time"] <= start + 180:
                certs.setdefault(oid, event)
            elif event["event"] == "payment_payload_delivered" and event["payload_type"] in (
                    "transfer_order", "signed_transfer_order"):
                hops = event["hops"]
                key = oid, hops[0], hops[-1]
                if key in deliveries or hops[-1] != event["node"]:
                    raise ValueError(f"Ambiguous path {key}")
                deliveries[key] = event
    if len(created) != 240:
        raise ValueError(f"Incomplete cohort in {folder}")
    for oid, cert in certs.items():
        sender = cert["sender_host"]
        if len(set(cert["signers"])) != 6 or cert["quorum_epoch"] != 0:
            raise ValueError(f"Unexpected quorum for {oid}")
        mask = 0
        for signer in cert["signers"]:
            for src, dst in ((sender, signer), (signer, sender)):
                event = deliveries[oid, src, dst]
                if event["time"] > cert["time"] or signer not in weights:
                    raise ValueError(f"Invalid certificate evidence for {oid}")
                for node in event["hops"][1:-1]:
                    if node not in weights and node not in (src, dst):
                        mask |= STATIONS[node]
        yield mask, cert["time"] - created[oid] <= 60


def exposure(rows):
    # Subset sums count masks contained entirely in each honest station set.
    n = len(STATIONS)
    counts = Counter(rows)
    intact = [counts[m] for m in range(1 << n)]
    for bit in STATIONS.values():
        for m in range(1 << n):
            if m & bit:
                intact[m] += intact[m ^ bit]
    groups = [[] for _ in range(n+1)]
    for honest, remaining in enumerate(intact):
        groups[n - honest.bit_count()].append(100 * (len(rows) - remaining) / len(rows))
    for k, values in enumerate(groups):
        yield k, 100*k/n, len(values), len(rows), min(values), mean(values), max(values)


def main():
    OUTPUT.mkdir(exist_ok=True, parents=True)
    by_seed = {s: list(certificate_masks(ROOT / ("mobile2" if s == 20 else f"mobile2_seed{s}"), s))
               for s in range(20, 25)}
    with (OUTPUT / "exposure.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow("seed cohort k station_pct placements certificates min_pct mean_pct max_pct".split())
        for seed, pairs in [*by_seed.items(), ("pooled", sum(by_seed.values(), []))]:
            for cohort in ("run_end", "within_60s"):
                masks = [m for m, early in pairs if early or cohort == "run_end"]
                for row in exposure(masks):
                    writer.writerow([seed, cohort, *row])


if __name__ == "__main__":
    main()
