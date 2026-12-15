"""Compare predictions with the five mobile2 emulations on matched horizons."""
import csv
import gzip
import json
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path

import numpy as np

from .encounter_analysis import finite_rectangle_rate, write_csv

BASE = Path("results/pr2_tcpcl_20261207_232100")
OUT = Path("results/meshpay_encounter_20_24")
SEEDS = range(20, 25)


def run(seed):
    return BASE / ("mobile2" if seed == 20 else f"mobile2_seed{seed}")


def history():
    # Use only the sender's exchange completions strictly before bundle creation.
    events = defaultdict(list)
    created = {}
    for seed in SEEDS:
        for path in (run(seed) / "traces").glob("router-sta*.jsonl.gz"):
            with gzip.open(path) as stream:
                for line in stream:
                    if not any(key in line for key in (b'"created"', b'"exchange"', b'"incoming_exchange"')):
                        continue
                    e = json.loads(line)
                    if e["event"] == "created":
                        created[seed, e["bundle_id"]] = e["monotonic_ns"]
                    elif e["event"] in ("exchange", "incoming_exchange"):
                        events[seed, e["node"], e["peer"]].append(e["monotonic_ns"])
    for times in events.values():
        times.sort()
    rows = []
    for r in csv.DictReader((OUT/"trials.csv").read_text().splitlines()):
        s = int(r["seed"])
        t = created[s, r["bundle"]]
        times = events[s, r["src"], r["dst"]]
        j = bisect_left(times, t)
        r["recent"] = int(j > 0 and t-times[j-1] <= 5e9)
        rows.append(r)
    write_csv(OUT/"history.csv", rows)


def geometry():
    records = []
    for seed in SEEDS:
        samples = list(map(json.loads, (run(seed)/"phase1_positions.jsonl").read_text().splitlines()))
        x = np.array([[s["positions"][k][:2] for k in sorted(s["positions"])] for s in samples])
        assert len(x) >= 186 and x.shape[1] == 24
        assert np.allclose([(s["monotonic_ns"]-samples[0]["monotonic_ns"])/1e9
                            for s in samples[:186]], np.arange(186), atol=.5)
        v = (x[5]-x[0])/5
        sides = np.array([200, 160])
        z = x[5]+v*np.arange(181)[:, None, None]
        forecast = sides-abs(z % (2*sides)-sides)
        a,b = np.triu_indices(24, 1)
        speed = np.linalg.norm(v[a]-v[b], axis=1).mean()
        baseline = finite_rectangle_rate(*sides, 30, speed)[0]
        row = dict(seed=seed, rectangle=baseline, rectangle_cdf=-np.expm1(-180*baseline))
        for name, pos in [("pred",forecast), ("obs",x[5:186])]:
            inside = np.linalg.norm(pos[:,a]-pos[:,b], axis=2) <= 30
            entries = (~inside[:-1] & inside[1:]).sum()
            outside = (~inside[:-1]).sum()
            first = (inside.any(0) & ~inside[0]).sum()
            row.update({name+"_entries":entries, name+"_outside":outside,
                        name+"_rate":entries/outside, name+"_first":first,
                        name+"_cdf":first/(~inside[0]).sum(), "eligible":(~inside[0]).sum()})
        records.append(row)
    write_csv(OUT/"motion.csv", records)


def direct():
    trials = [r for r in csv.DictReader((OUT/"history.csv").read_text().splitlines())
              if float(r["initial_m"]) > 30]
    seeds = np.array([int(r["seed"]) for r in trials])
    distance = np.array([float(r["initial_m"]) for r in trials])
    recent = np.array([int(r["recent"]) for r in trials])
    delay = np.array([float(r["delay_s"]) if r["direct"]=="True" else np.inf for r in trials])
    rows = []
    for h in (1,5,10,30,60):
        success = delay <= h
        for s in SEEDS:
            test = seeds == s
            train = ~test
            row = dict(seed=s, deadline=h, n=test.sum(), observed=success[test].mean())
            # Equal-width distance bands. Pool the sparse tail beyond 60 m.
            band = np.minimum((distance-30)//5, 6).astype(int)
            for name, group in [("constant",0*band), ("distance",band), ("link",2*band+recent)]:
                n = np.bincount(group[train], minlength=14)
                hits = np.bincount(group[train], success[train], minlength=14)
                freq = hits/np.maximum(n,1)
                if name == "link":
                    freq = np.where(n>0, freq, np.repeat(distance_freq,2))
                elif name == "distance":
                    distance_freq = freq[:7]
                estimate = freq[group[test]]
                row[name] = estimate.mean()
                row[name+"_brier"] = np.mean((estimate-success[test])**2)
            rows.append(row)
    write_csv(OUT/"direct_forecast.csv",rows)


if __name__ == "__main__":
    history()
    geometry()
    direct()

