"""Audit the five matched mobile2 traces. Run after forecast and usable_contacts."""
import bisect
import csv
import gzip
import json
import math

import numpy as np
from scipy.optimize import minimize
from scipy.special import softmax

from .forecast import SEEDS, OUT, run
from .encounter_analysis import write_csv
from .shifted_cdf import DEADLINES, SHIFT


def records(name):
    return list(csv.DictReader((OUT/name).read_text().splitlines()))


def features():
    trials = records("history.csv")
    data = []
    for seed in SEEDS:
        path = run(seed)
        pos = list(map(json.loads, (path/"phase1_positions.jsonl").read_text().splitlines()))
        times = [p["monotonic_ns"] for p in pos]
        created = {}
        for file in (path/"traces").glob("router-sta*.jsonl.gz"):
            with gzip.open(file) as stream:
                for line in stream:
                    if b'"created"' in line and b'"transfer_order"' in line:
                        event = json.loads(line)
                        if event["event"] == "created":
                            created[event["bundle_id"]] = event
        assert len(created) == 240
        for row in trials:
            if int(row["seed"]) != seed or float(row["initial_m"]) <= 30:
                continue
            e = created[row["bundle"]]
            t = e["monotonic_ns"]
            j = bisect.bisect_right(times,t)-1
            def distance(idx):
                xy = pos[idx]["positions"]
                return math.dist(xy[row["src"]][:2],xy[row["dst"]][:2])
            assert j >= 5 and math.isclose(distance(j),float(row["initial_m"]))
            delay = float(row["delay_s"])
            direct = row["direct"] == "True" and delay <= 60
            low = high = None
            if direct:
                k = bisect.bisect_right(times,t+round(delay*1e9))
                low,high = sorted([distance(k-1),distance(k)])
            data.append(dict(seed=seed, initial=distance(j), recent=int(row["recent"]),
                             closing=(distance(j-5)-distance(j))/5, size=e["size_bytes"],
                             delay=delay, direct=int(direct), entry=float(row["first_entry_s"]),
                             min_bracket=low,max_bracket=high))
    write_csv(OUT/"link_trials.csv", data)


def diagnose():
    x = np.genfromtxt(OUT/"link_trials.csv", delimiter=",",names=True)
    stats=[]
    for seed in [*SEEDS,"pooled"]:
        a=x if seed=="pooled" else x[x["seed"]==seed]
        b=a[a["direct"]==1]
        stats.append(dict(seed=seed,n=len(a),entries=sum(a["entry"]<=60),direct=len(b),
                          relayed=sum((a["delay"]<=60)&(a["direct"]==0)),
                          prior_exchange=sum(b["recent"]),before_entry=sum(b["delay"]<b["entry"]),
                          both_above_30=sum(b["min_bracket"]>30),both_above_35=sum(b["min_bracket"]>35),
                          before_shift=sum(b["delay"]<SHIFT)))
    write_csv(OUT/"link_diagnosis.csv", stats)
    print(stats[-1],np.percentile(x["size"],[0,50,100]))
    return x


def hazards(train, test, outcome):
    # Three outcomes per interval. Staying undelivered is the reference class.
    def probabilities(params, design):
        logits = design @ params.reshape(-1,2)
        return softmax(np.column_stack([np.zeros(len(design)), logits]),axis=1)

    def loss(params):
        p = probabilities(params, train)
        value = -np.log(p[np.arange(len(train)),outcome]).sum()
        p[np.arange(len(train)),outcome] -= 1
        grad = train.T @ p[:,1:]
        weights = params.reshape(-1,2).copy()
        weights[0] = 0
        return value + .5*(weights**2).sum(), (grad+weights).ravel()

    fit = minimize(loss, np.zeros(2*train.shape[1]), jac=True, method="L-BFGS-B")
    if not fit.success:
        raise RuntimeError(fit.message)
    return probabilities(fit.x, test)


def evaluate(x):
    # Predict from conditions known at creation. Hold out entire seeds.
    distance = (x["initial"]-30)/10
    design = np.column_stack([np.ones(len(x)), distance, x["recent"], x["closing"]])
    baseline = records("usable_contacts.csv")
    scores=[]
    for seed in SEEDS:
        test = x["seed"]==seed
        survival = np.ones(test.sum())
        direct = np.zeros(test.sum())
        start = 0
        for end in DEADLINES:
            train = (~test) & (x["delay"]>start)
            event = np.where(x["delay"]>end,0,np.where(x["direct"],1,2))
            p = hazards(design[train], design[test], event[train])
            direct += survival*p[:,1]
            survival *= p[:,0]
            actual = event[test]==1
            row = next(r for r in baseline if int(r["seed"])==seed and int(r["deadline"])==end)
            assert actual.sum()==int(row["direct"]) and len(actual)==int(row["n"])
            scores.append(dict(seed=seed,deadline=end,n=len(actual),shifted=float(row["model"]),
                               forecast=direct.mean(),observed=actual.mean(),
                               brier=np.mean((direct-actual)**2),
                               shifted_brier=np.mean((float(row["model"])-actual)**2)))
            start=end
    write_csv(OUT/"link_validation.csv",scores)
    for h in DEADLINES:
        data=[r for r in scores if r["deadline"]==h]
        print(h, [round(100*np.average([r[k] for r in data],weights=[r["n"] for r in data]),3)
                  for k in ("shifted","forecast","observed")],
              [round(100*np.mean([abs(r[k]-r["observed"]) for r in data]),3)
               for k in ("shifted","forecast")])


def render_comparison():
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter

    data = records("link_validation.csv")
    if len(data) != len(SEEDS)*len(DEADLINES):
        raise ValueError("Incomplete validation")
    model, measured, table = [], [], []
    for h in DEADLINES:
        cohort = [r for r in data if int(r["deadline"]) == h]
        n = sum(int(r["n"]) for r in cohort)
        model.append(sum(float(r["forecast"])*int(r["n"]) for r in cohort)/n)
        measured.append(sum(float(r["observed"])*int(r["n"]) for r in cohort)/n)
        if h == 60:
            for r in cohort + [dict(seed=r"\midrule Pooled", n=n, forecast=model[-1],
                                    observed=measured[-1])]:
                count = int(r["n"])
                forecast = float(r["forecast"])*100
                obs = float(r["observed"])*100
                table.append(f"{r['seed']} & {count:,} & {round(count*obs/100)} & "
                             f"{forecast:.2f}\\% & {obs:.2f}\\% & {obs-forecast:+.2f} " + r"\\")
    (OUT/"direct_first.tex").write_text("\n".join(table)+"\n")
    fig,ax = plt.subplots(figsize=(5.4,3.3),layout="constrained")
    ax.plot(DEADLINES,model,"s--",color="#b75b10",label="Held-out prediction",ms=8,
            markerfacecolor="white",markeredgewidth=1.6)
    ax.plot(DEADLINES,measured,"o",color="#17365d",label="MeshPay",ms=5)
    ax.set(xlabel="Deadline (seconds)",ylabel="Direct first delivery",ylim=(0,.08))
    ax.yaxis.set_major_formatter(PercentFormatter(1,0))
    ax.spines[["right","top"]].set_visible(False)
    ax.grid(axis="y",alpha=.2)
    ax.legend(loc="lower right",frameon=False)
    fig.savefig(OUT/"direct_first.pdf",dpi=300)
    plt.close(fig)


if __name__ == "__main__":
    features()
    evaluate(diagnose())
    render_comparison()
