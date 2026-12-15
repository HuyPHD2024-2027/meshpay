"""Generate final figures from the frozen campaign's measured artifacts.

The native timing audit values are fixed, previously reported observations.
All network/payment figures are read from the campaign output. The curves
connect sampled deadline CDF points, not reconstructed continuous CDFs.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def read(path):
    return json.loads(path.read_text())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign",type=Path)
    args=parser.parse_args()
    root=args.campaign
    out=root/"figures"
    out.mkdir(exist_ok=False)
    dev=read(root/"development_results.json")["runs"]
    ev=read(root/"evaluation_results.json")["runs"]
    runs=dev+ev
    labels=["20","21","22","23","24"]
    if len(dev)!=2 or len(ev)!=3:
        raise ValueError("unexpected campaign size")
    keys=["mobile2","mobile2_seed21","mobile2_seed22","mobile2_seed23","mobile2_seed24"]
    if [Path(r["run"]).name for r in runs]!=keys:
        raise ValueError("unexpected campaign order")

    def save(fig,name):
        for suffix in ("pdf","png"):
            fig.savefig(out/f"{name}.{suffix}",bbox_inches="tight",dpi=200)
        plt.close(fig)

    # Previously reported native Phase 4 timing audit (unique HE attempts).
    # See docs/experiments/phase4_timing_results.md, not the new mobile runs.
    fig,ax=plt.subplots(figsize=(5.4,3.3),layout="constrained")
    labels_phy=["Low load","Concurrent","Pooled"]
    ax.bar([i-.18 for i in range(3)],[261.317755,263.266,262.169983],.36,label="Mean-backoff formula")
    ax.bar([i+.18 for i in range(3)],[262.730318,265.172524,263.798869],.36,label="Native trace")
    ax.set_xticks(range(3),labels_phy)
    ax.set_ylabel("MAC service (microseconds)")
    ax.legend(fontsize=8)
    ax.grid(axis="y",alpha=.2)
    save(fig,"01_mac_timing")

    distance=read(root/"distance/summary.json")["distance_bins"]
    distance=[r for r in distance if r["attempts"]]
    fig,ax=plt.subplots(figsize=(5.4,3.3),layout="constrained")
    bars=ax.bar(range(len(distance)),[100*r["success_fraction"] for r in distance])
    ax.set_xticks(range(len(distance)),[f'{r["min_m"]}–{r["max_m"]}' for r in distance],rotation=25)
    ax.set_xlabel("Distance at attempt start (m)")
    ax.set_ylabel("Successful admitted attempts (%)")
    ax.set_ylim(0,100)
    for bar,r in zip(bars,distance):
        ax.annotate(f'n={r["attempts"]}',(bar.get_x()+bar.get_width()/2,bar.get_height()),xytext=(0,4),textcoords="offset points",ha="center",fontsize=7)
    ax.grid(axis="y",alpha=.2)
    save(fig,"02_exchange_distance")

    fig,ax=plt.subplots(figsize=(4.5,4.0),layout="constrained")
    table=[]
    maximum=0.
    for seed,key,r in zip(labels,keys,runs):
        delivery=root/f"payment_delivery_{key}"
        summary=read(delivery/"summary.json")
        with (delivery/"payments.csv").open(newline="") as stream:
            matched=[(float(p["quorum_s"]),float(p["confirmation_s"])) for p in csv.DictReader(stream)
                if p["quorum_s"] and p["confirmation_s"]]
        if matched:
            x,y=zip(*matched)
            maximum=max(maximum,max(x),max(y))
            ax.scatter(x,y,s=10,alpha=.65,label=f"Seed {seed} (n={len(x)})")
        table.append(dict(seed=seed,role="development" if seed in ("20","21") else "evaluation",
            created=summary["created"],full_window_confirmations=summary["confirmed"],
            reconstructed_quorums=summary["reconstructed_quorums"],
            confirmed_without_quorum=summary["confirmed_without_reconstructed_quorum"],
            quorum_without_confirmation=summary["quorum_without_confirmation"],
            negative_certificate_gaps=summary["negative_certificate_gaps"],
            mean_certificate_gap_s=summary["mean_certificate_gap_s"],
            full_window_observed_tps=summary["confirmed_tps"],
            predicted_deadline_confirmations=r["predicted_confirmations"],
            observed_deadline_confirmations=r["observed_confirmations"],
            predicted_deadline_tps=r["predicted_deadline_tps"],
            observed_deadline_tps=r["observed_deadline_tps"],
            predicted_conditional_latency_s=r["predicted_mean_latency_s"],
            observed_conditional_latency_s=r["observed_mean_latency_s"],
            max_sampled_cdf_error_pp=max(abs(c["error_pp"]) for c in r["curve"])))
    if maximum:
        ax.plot([0,maximum],[0,maximum],"--",label="Identity")
        ax.legend(fontsize=7)
    ax.set_xlabel("Reconstructed quorum latency (s)")
    ax.set_ylabel("Observed confirmation latency (s)")
    ax.grid(alpha=.2)
    save(fig,"03_quorum_reconstruction")

    fig,axes=plt.subplots(2,3,figsize=(9,5.3),sharex=True,sharey=True,layout="constrained")
    for ax,seed,r in zip(axes.flat,labels,runs):
        d=[0]+[v["deadline_s"] for v in r["curve"]]
        ax.plot(d,[0]+[100*v["observed_fraction"] for v in r["curve"]],"o-",label="Observed")
        ax.plot(d,[0]+[100*v["predicted_fraction"] for v in r["curve"]],"s--",label="Predicted")
        ax.set_title(f'Seed {seed} ({"development" if seed in ("20","21") else "evaluation"})',fontsize=9)
        ax.set_xlim(0,60)
        ax.set_ylim(0,100)
        ax.grid(alpha=.2)
    axes.flat[-1].axis("off")
    handles,legend=axes.flat[0].get_legend_handles_labels()
    axes.flat[-1].legend(handles,legend,loc="center")
    fig.supxlabel("Deadline (s)")
    fig.supylabel("Confirmed payments (%)")
    save(fig,"04_payment_cdf")

    fig,ax=plt.subplots(figsize=(5.7,3.5),layout="constrained")
    ax.bar([i-.18 for i in range(5)],[r["observed_deadline_tps"] for r in runs],.36,label="Observed")
    ax.bar([i+.18 for i in range(5)],[r["predicted_deadline_tps"] for r in runs],.36,label="Predicted")
    ax.set_xticks(range(5),[f'{s}\n{"Dev" if i<2 else "Eval"}' for i,s in enumerate(labels)])
    ax.set_ylabel("60 s deadline-qualified throughput (TPS)")
    ax.set_xlabel("Mobility seed")
    ax.legend()
    ax.grid(axis="y",alpha=.2)
    save(fig,"05_payment_throughput")

    with (root/"final_comparison.csv").open("x",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(table[0]))
        writer.writeheader()
        writer.writerows(table)
    print(root/"final_comparison.csv")
    print(out)


if __name__=="__main__":
    main()
