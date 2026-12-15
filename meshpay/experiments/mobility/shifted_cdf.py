"""Measure direct first deliveries under Epidemic routing and payment confirmation."""
import argparse
import bisect
import csv
import gzip
import json
import math
import statistics
from pathlib import Path

from .encounter_analysis import write_csv
from .meshpay_trace_comparison import analyze

# Reference exchange from the service slide. It is not a measured per-order size.
SHIFT = 0.0608 + 48000 * 1.606e-5
DEADLINES = (1, 5, 10, 30, 60)


def measure(path, rate):
    timing = json.loads((path / "benchmark.json").read_text())["timing"]
    start = timing["started_at"]
    end = start + 180
    assert timing["ended_at"] >= end - .01
    positions = list(map(json.loads, (path / "phase1_positions.jsonl").open()))
    times = [p["monotonic_ns"] for p in positions]
    created, delivered = {}, {}
    traces = list((path / "traces").glob("router-*.jsonl.gz"))
    assert len(traces) == 24
    for trace in traces:
        with gzip.open(trace) as stream:
            for line in stream:
                if b'"transfer_order"' not in line or (b'"created"' not in line and b'"delivered"' not in line):
                    continue
                e = json.loads(line)
                if e.get("payload", {}).get("type") != "transfer_order":
                    continue
                if e["event"] == "created":
                    created[e["bundle_id"]] = e
                elif e["event"] == "delivered":
                    key = (e["bundle_id"], e["node"])
                    if key not in delivered or e["monotonic_ns"] < delivered[key]["monotonic_ns"]:
                        delivered[key] = e
    assert len(created) == 240, (path, len(created))
    trials = []
    for bid, e in created.items():
        t = e["monotonic_ns"]
        if e["time"] + 60 > end:
            continue
        idx = bisect.bisect_right(times, t) - 1
        assert idx >= 0 and t-times[idx] < 1.5e9
        src = e["node"]
        targets = e["payload"]["_meshpay_route"]["authority_targets"]
        assert len(set(targets)) == 8
        for dst in targets:
            def distance(p):
                return math.dist(p["positions"][src][:2], p["positions"][dst][:2])
            a = delivered.get((bid, dst))
            delay = (a["monotonic_ns"]-t)/1e9 if a else math.inf
            assert delay >= 0
            direct = bool(a and a["hops"] == [src, dst])
            first = next(((p["monotonic_ns"]-t)/1e9 for p in positions[idx+1:]
                          if distance(p) <= 30), math.inf)
            trials.append(dict(seed=e["seed"], bundle=bid, src=src, dst=dst,
                               initial_m=distance(positions[idx]), first_entry_s=first,
                               direct=direct, delay_s=delay, rate=rate))
    orders, certs = {}, {}
    for e in map(json.loads, (path/"payment.log").open()):
        if e["event"] == "payment_created":
            orders[e["order_id"]] = e["time"]
        if e["event"] == "confirmation_created" and e["time"] <= end:
            certs.setdefault(e["order_id"], e["time"])
    assert len(orders) == 240 and max(orders.values()) <= end-60
    return trials, [certs.get(k, math.inf)-v for k,v in orders.items()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    analyze(args.root, args.output)
    rates = {r["seed"]:float(r["rectangle_rate_s"]) for r in
             csv.DictReader((args.output/"rates.csv").open())}
    assert set(rates) == {"20","21","22","23","24","pooled"}
    trials, delays, cdf, payments = [], [], [], []
    for seed in range(20,25):
        path = args.root/f"mobile2_seed{seed}"
        if seed == 20 and not path.exists():
            path = args.root/"mobile2"
        rows, latencies = measure(path, rates[str(seed)])
        assert {r["seed"] for r in rows} == {seed}
        trials.extend(rows)
        delays.extend(latencies)
    for seed in [20,21,22,23,24,"pooled"]:
        cohort = [r for r in trials if seed == "pooled" or r["seed"] == seed]
        outside = [r for r in cohort if r["initial_m"] > 30]
        for t in DEADLINES:
            hits = [r for r in outside if r["direct"] and r["delay_s"] <= t]
            cdf.append(dict(seed=seed, deadline_s=t, eligible=len(outside),
                            predicted=statistics.mean(-math.expm1(-r["rate"]*max(t-SHIFT,0)) for r in outside),
                            zero_shift=statistics.mean(-math.expm1(-r["rate"]*t) for r in outside),
                            observed=len(hits)/len(outside), direct=len(hits),
                            no_entry=sum(r["first_entry_s"]>t for r in hits),
                            any_route=sum(r["delay_s"]<=t for r in cohort)/len(cohort)))
        sample = delays if seed=="pooled" else delays[(seed-20)*240:(seed-19)*240]
        completed = sorted(x for x in sample if math.isfinite(x))
        payments.append(dict(seed=seed, submitted=len(sample), confirmed=len(completed),
                             confirmed_60=sum(x<=60 for x in sample)/len(sample),
                             tps=len(completed)/(180*len(sample)/240),
                             median_s=statistics.median(completed) if completed else None))
    for name, rows in [("trials",trials),("shifted",cdf),("payments",payments)]:
        write_csv(args.output/f"{name}.csv", rows)
    plot(args.output)


def plot(root):
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter

    for name in ['shifted','deadline_cdf']:
        rows=[r for r in csv.DictReader((root/(name+'.csv')).read_text().splitlines()) if r['seed']=='pooled']
        hop=name=='shifted'
        fig,ax=plt.subplots(figsize=(5.4,3.35),layout='constrained')
        xs=[float(r['deadline_s']) for r in rows]
        if hop:
            ax.plot([0,SHIFT]+xs,[0,0]+[float(r['predicted']) for r in rows],label='Shifted model',color='#b75b10',lw=2)
        else:
        
            rate=json.load(open(root/'comparison.json'))['rectangle_rate_s']
            ax.plot(range(181),[1-math.exp(-rate*t) for t in range(181)],label='Rectangle model',color='#b75b10',lw=2)
        ax.plot(xs,[float(r['observed' if hop else 'empirical_cdf']) for r in rows],'o',label='MeshPay',color='#17365d',ms=7)
        ax.spines[['right','top']].set_visible(False)
        ax.yaxis.set_major_formatter(PercentFormatter(1,0))
        ax.set(xlabel='Deadline (seconds)',ylabel='Direct first delivery' if hop else 'First encounter',ylim=(0,.08 if hop else .11),xticks=range(0,int(xs[-1])+1,10 if hop else 30))
        ax.grid(axis='y',alpha=.25)
        ax.legend(loc='lower right' if hop else 'upper left',frameon=False)
        fig.savefig(root/('shifted.pdf' if hop else 'formula_vs_meshpay.pdf'),dpi=300)
        plt.close(fig)



if __name__ == "__main__":
    main()
