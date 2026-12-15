"""Reproduce the direct-only comparison without writing to the archived runs."""
import argparse
import csv
import json
from pathlib import Path
from statistics import mean, median

from .direct_probe import DEADLINES, SIZES, summarize, validate_probes
from .encounter_analysis import write_csv


def read(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def report(root, out):
    rows = []
    for size in SIZES:
        for seed in range(20,25):
            path = root/f"bytes_{size}"/f"seed_{seed}"/f"mobile2_seed{seed}"
            config = json.loads((path/"benchmark_config.json").read_text())
            status = json.loads((path.parent/f"seed_{seed}.launch_status.json").read_text())
            assert status["exit_code"] == 0 and config["seed"] == seed
            assert config["routing"] == "epidemic" and config["payment_rate"] == 2
            assert config["node_range"] == 30 and config["attack"] == "none"
            trials = read(path/"probe_trials.csv")
            assert len(trials) == len({(r["src"],r["dst"]) for r in trials}) == 128
            for r in trials:
                assert int(r["payload_bytes"]) == size and int(r["seed"]) == seed
                r.update(seed=seed, payload_bytes=size, recent_exchange=r["recent_exchange"]=="True")
                for k in ("initial_m","closing_mps","delivery_s","receipt_m","attempt_s"):
                    r[k] = float(r[k]) if r[k] else None
                rows.append(r)
    validation = validate_probes(rows)
    archived = read(root/"probe_validation.csv")
    assert len(archived)==len(validation)==100
    for new, old in zip(validation, archived):
        for k in ("predicted","measured"):
            assert abs(float(old[k])-new[k])<1e-6
    comparison = []
    for cell in summarize(rows):
        group = [v for v in validation if all(v[k]==cell[k] for k in
                 ("initial","payload_bytes","deadline_s")) and cell["seed"] in ("pooled",v["seed"])]
        assert sum(v["n"] for v in group)==cell["n"]
        pred = sum(v["n"]*v["predicted"] for v in group)/cell["n"]
        comparison.append(dict(**cell, prediction=pred, gap_pp=100*(cell["fraction"]-pred)))
    out.mkdir(exist_ok=True, parents=True)
    write_csv(out/"comparison.csv",comparison)
    by_size = []
    for size in SIZES:
        outside = [i for i in rows if i["payload_bytes"]==size and i["initial_m"]>30]
        hits = [i for i in outside if i["delivery_s"] is not None]
        cells = [i for i in comparison if i["payload_bytes"]==size and i["initial"]=="outside"
                 and i["deadline_s"]==60 and i["seed"]!="pooled"]
        by_size.append(dict(payload_bytes=size, trials=len(outside), delivered=len(hits),
            attempts_by_60=sum(i["attempt_s"] is not None and i["attempt_s"]<=60 for i in outside),
            median_delivered_s=median(i["delivery_s"] for i in hits),
            recent_trials=sum(i["recent_exchange"] for i in outside),
            recent_delivered=sum(i["recent_exchange"] for i in hits),
            receipt_outside=sum(i["receipt_m"]>30 for i in hits),
            seed_mae_pp=mean(abs(i["gap_pp"]) for i in cells),
            other_seeds_mean_mae_pp=100*mean(abs(i["fraction"]-
                (len(hits)-i["delivered"])/(len(outside)-i["n"])) for i in cells)))
    write_csv(out/"diagnostics.csv",by_size)
    table = []
    for seed in [20,21,22,23,24,"pooled"]:
        cells = [i for i in comparison if i["seed"]==seed and i["initial"]=="outside"
                 and i["deadline_s"]==60]
        a,b = cells
        assert a["n"]==b["n"]
        line = [str(seed) if seed!="pooled" else r"\midrule Pooled",str(a["n"])]
        for cell in cells:
            line.extend([f"{cell['prediction']:.2%}",f"{cell['fraction']:.2%}",
                         f"{cell['gap_pp']:+.2f}"])
        table.append(" & ".join(line).replace("%",r"\%")+r" \\")
    (out/"table.tex").write_text("\n".join(table)+"\n")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter
    fig,axes=plt.subplots(1,2,figsize=(10,3.2),sharey=True,layout="constrained")
    for size,ax in zip(SIZES,axes):
        cells=[i for i in comparison if i["seed"]=="pooled" and i["payload_bytes"]==size
               and i["initial"]=="outside"]
        ax.plot(DEADLINES,[c["prediction"] for c in cells],"s--",color="#ac520e",
                markerfacecolor="white",label="Held-out prediction",lw=2)
        ax.plot(DEADLINES,[c["fraction"] for c in cells],"o-",color="#17365d",
                label="MeshPay",lw=2)
        ax.set(title=f"{size:,} bytes",xlabel="Deadline (seconds)",ylim=(0,.16),
               xticks=[1,10,30,60],yticks=[0,.04,.08,.12,.16])
        ax.spines[["right","top"]].set_visible(False)
        ax.grid(axis="y",alpha=.22)
        ax.yaxis.set_major_formatter(PercentFormatter(1,0))
        ax.legend(loc="lower right",frameon=False)
    axes[0].set_ylabel("Delivered by deadline")
    fig.savefig(out/"direct_cdf.pdf",dpi=300)
    plt.close(fig)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("out",type=Path)
    args=parser.parse_args()
    report(args.root,args.out)

