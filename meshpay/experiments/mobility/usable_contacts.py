"""Evaluate short motion forecasts and the capacity-limited contact model."""
import csv
import json
import math

import numpy as np

from .encounter_analysis import write_csv
from .forecast import OUT, SEEDS, run
from .shifted_cdf import SHIFT, DEADLINES


def crossing_counts(x, a, b, radius):
    inside = np.linalg.norm(x[:, a]-x[:, b], axis=2) <= radius
    return int((~inside[:-1] & inside[1:]).sum()), int((~inside[:-1]).sum())


def shifted(rate, q, service, deadline, refusal=0):
    return -math.expm1(-rate*q*(1-refusal)*max(deadline-service, 0))


def main():
    forecasts, results = [], []
    observed = list(csv.DictReader((OUT/"shifted.csv").read_text().splitlines()))
    for seed in SEEDS:
        path = run(seed)
        cfg = json.loads((path/"benchmark_config.json").read_text())
        actors = json.loads((path/"byzantine_metadata.json").read_text())
        if cfg["attack"] != "none" or any(v.get("byzantine") for v in actors.values()
                                          if isinstance(v, dict)):
            raise ValueError("This evaluation requires honest runs")
        samples = list(map(json.loads, (path/"phase1_positions.jsonl").read_text().splitlines()))
        names = sorted(samples[0]["positions"])
        x = np.array([[s["positions"][k][:2] for k in names] for s in samples])
        t = np.array([s["monotonic_ns"] for s in samples])/1e9
        assert np.allclose(t[:186]-t[0], np.arange(186), atol=.5)
        sides = np.array([cfg["area_width"], cfg["area_height"]])
        r = cfg["node_range"]
        a, b = np.triu_indices(len(names), 1)
        windows, speeds = [], []
        for start in range(5, 185, 30):
            velocity = (x[start]-x[start-5])/5
            z = x[start]+np.arange(31)[:, None, None]*velocity
            y = sides-abs(z % (2*sides)-sides)
            pred, exposure = crossing_counts(y, a, b, r)
            actual, outside = crossing_counts(x[start:start+31], a, b, r)
            speeds.append(np.linalg.norm(velocity[a]-velocity[b], axis=1))
            windows.append(dict(seed=seed, start=start, predicted=pred, exposure=exposure,
                                  observed=actual, outside=outside))
        # Under independent directions, entry speeds are weighted by speed.
        # Uniform impact parameter gives P(chord >= v*S | v) below.
        forecasts.extend(windows)
        speed = np.concatenate(speeds)
        q = np.average(np.sqrt(np.maximum(0, 1-(speed*SHIFT/(2*r))**2)), weights=speed)
        rate = sum(w["predicted"] for w in windows)/sum(w["exposure"] for w in windows)
        for h in DEADLINES:
            row = next(i for i in observed if int(i["deadline_s"]) == h and i["seed"] == str(seed))
            results.append(dict(seed=seed, deadline=h, n=int(row["eligible"]), rate=rate,
                                duration_probability=q, service_s=SHIFT, refusal=0,
                                model=shifted(rate, q, SHIFT, h), ceiling=shifted(rate, 1, 0, h),
                                direct=int(row["direct"]), measured=float(row["observed"])))
    write_csv(OUT/"window_forecasts.csv", forecasts)
    write_csv(OUT/"usable_contacts.csv", results)
    summary = []
    for seed in [*SEEDS, "pooled"]:
        w = [i for i in forecasts if seed == "pooled" or i["seed"] == seed]
        d = [i for i in results if i["deadline"] == 60 and
             (seed == "pooled" or i["seed"] == seed)]
        total = {k: sum(i[k] for i in w) for k in ("predicted","exposure","observed","outside")}
        p = total["predicted"]/total["exposure"]
        m = total["observed"]/total["outside"]
        n = sum(i["n"] for i in d)
        hits = sum(i["direct"] for i in d)
        model = sum(i["model"]*i["n"] for i in d)/n
        summary.append(dict(seed=seed, **total, prediction=p, measurement=m,
                            gap_pct=100*(m/p-1), trials=n, deliveries=hits,
                            forecast_pct=100*model, measured_pct=100*hits/n,
                            gap_pp=100*(hits/n-model)))
    write_csv(OUT/"slide_summary.csv", summary)
    plot(results, summary[:-1])


def plot(rows, summary):
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter

    fig, ax = plt.subplots(figsize=(5.4, 3.2), layout="constrained")
    idx = np.arange(len(summary))
    for offset, key, color, label in [(-.18, "prediction", "#b75b10", "Motion forecast"),
                                      (.18, "measurement", "#17365d", "MeshPay")]:
        ax.bar(idx+offset, [r[key]*1e4 for r in summary], .34, color=color, label=label)
    ax.set_xticks(idx, [str(r["seed"]) for r in summary])
    ax.set(xlabel="Seed", ylabel=r"Pairwise rate ($10^{-4}$ / s)", ylim=(0,9.5))
    ax.set_axisbelow(True)
    ax.spines[["right","top"]].set_visible(False)
    ax.grid(axis="y", alpha=.2)
    ax.legend(loc="upper center", ncol=2, frameon=False)
    fig.savefig(OUT/"motion_rates.pdf", dpi=300)
    plt.close(fig)

    data = [r for r in rows if r["deadline"] == 60]
    times = np.linspace(0, 60, 301)
    curve = np.average([[shifted(r["rate"], r["duration_probability"], SHIFT, t,
                                r["refusal"]) for t in times] for r in data],
                       axis=0, weights=[r["n"] for r in data])
    points = []
    for h in DEADLINES:
        cohort = [r for r in rows if r["deadline"] == h]
        points.append(sum(r["direct"] for r in cohort)/sum(r["n"] for r in cohort))
    fig, ax = plt.subplots(figsize=(5.4, 3.2), layout="constrained")
    ax.plot(times, curve, color="#b75b10", lw=2, label="Shifted model")
    ax.plot(DEADLINES, points, "o", color="#17365d", ms=7, label="MeshPay")
    ax.set(xlabel="Deadline (seconds)", ylabel="Direct first delivery", ylim=(0,.08))
    ax.yaxis.set_major_formatter(PercentFormatter(1,0))
    ax.spines[["right","top"]].set_visible(False)
    ax.grid(axis="y", alpha=.2)
    ax.legend(loc="lower right", frameon=False)
    fig.savefig(OUT/"usable.pdf", dpi=300)
    plt.close(fig)


if __name__ == "__main__":
    main()
