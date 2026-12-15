"""Extract per-seed training samples without using confirmation outcomes."""
import gzip
import json
from concurrent.futures import ProcessPoolExecutor
from itertools import islice
from pathlib import Path

import numpy as np

from .forecast import SEEDS, run

OUT = Path("results/layer_model")
NAMES = [f"sta{i+1}" for i in range(16)] + [f"auth{i+1}" for i in range(8)]
SIDES = np.array([200, 160])
A, B = np.triu_indices(24, 1)


def positions(seed, n=186):
    with (run(seed)/"phase1_positions.jsonl").open() as f:
        samples = list(map(json.loads, islice(f, n)))
    times = np.array([s["time"] for s in samples])
    if len(times) != n or max(abs(times-times[0]-np.arange(n))) > .5:
        raise ValueError("Incomplete trajectory")
    x = np.array([[s["positions"][k][:2] for k in NAMES] for s in samples])
    return times[5], x[5:], (x[5]-x[0])/5


def reflect(x, v):
    return SIDES-abs((x+v*np.arange(181)[:, None, None]) % (2*SIDES)-SIDES)


def extract(seed):
    start, x, v = positions(seed)
    heard, exchanged = set(), set()
    service, connect, proc, sizes = [], [], [], {}
    for path in (run(seed)/"traces").glob("router-*.jsonl.gz"):
        with gzip.open(path) as f:
            for line in f:
                if not any(token in line for token in (b'"event":"exchange"', b'"event":"beacon_received"', b'"event":"phase1_connect_end"')):
                    continue
                e = json.loads(line)
                t = int(e["time"]-start)
                if not 0 <= t < 180 or e["time"] < start:
                    continue
                if e["event"] == "exchange":
                    service.append([e["sent_bytes"]+e["received_bytes"], e["exchange_duration_ms"]/1000])
                    if e.get("node") in NAMES and e.get("peer") in NAMES:
                        exchanged.add((t, *sorted([NAMES.index(e["node"]), NAMES.index(e["peer"])])))
                elif e["event"] == "phase1_connect_end":
                    connect.append([e["success"], e["end_wall"]-e["begin_wall"]])
                else:
                    heard.add((t, *sorted([NAMES.index(e["node"]), NAMES.index(e["peer"])])))
    requests = {}
    with (run(seed)/"payment.log").open() as f:
        for e in map(json.loads, f):
            if e["event"] == "payment_payload_delivered" and e["payload_type"] == "transfer_order":
                requests[e["order_id"], e["node"]] = e["time"]
            elif e["event"] == "authority_signed_transfer":
                proc.append(e["time"]-requests[e["order_id"], e["authority"]])
            elif e["event"] == "payload_injected":
                sizes.setdefault(e["payload_type"], []).append(e["payload_size_bytes"])
    d = np.linalg.norm(x[:-1,A]-x[:-1,B], axis=2)
    bins = np.minimum((d/5).astype(int), 16)
    hits = np.zeros_like(bins)
    link_h = np.zeros_like(bins)
    index = dict(zip(zip(A,B), range(len(A))))
    for t,i,j in heard:
        hits[t,index[i,j]] = 1
    for t,i,j in exchanged:
        link_h[t,index[i,j]] = 1
    # Short-term velocity errors, excluding wall reflections.
    err = np.diff(x[:11], axis=0)-v
    err = err[np.all((x[:10]>2)&(x[:10]<SIDES-2), axis=-1)]
    np.savez(OUT/f"train{seed}.npz", hits=np.bincount(bins.ravel(), weights=hits.ravel(), minlength=17),
             link_hits=np.bincount(bins.ravel(), weights=link_h.ravel(), minlength=17),
             exposure=np.bincount(bins.ravel(), minlength=17), service=service, connect=connect,
             proc=proc, error=err, **sizes)
    print(seed, len(service), len(connect), len(proc), {k:np.median(s) for k,s in sizes.items()}, flush=True)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    with ProcessPoolExecutor(4) as pool:
        list(pool.map(extract, SEEDS))
