"""Generate the five Campaign T networking figures from verified runs."""
from __future__ import annotations

import argparse
import ast
import gzip
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from experiments.paths import ROOT, FIGURES_ROOT
DATA = ROOT / "results/btvn_ax5_density_epidemic"
OUT = FIGURES_ROOT / "paper_2026/networking"
AUTH = (8, 16, 24)
RATES = (0.5, 1, 2, 5)
COLORS = ("#0072B2", "#D55E00", "#009E73", "#882255")
MARKS = ("o", "s", "^", "D")
DENSITY = "Density (nodes per 10,000 m²)"


def delivery_pairs(run):
    forward, returned = set(), set()
    with gzip.open(run / "traces/payments.jsonl.gz", "rb") as stream:
        for line in stream:
            if (b'"event":"transfer_order_delivered_to_authority"' not in line and
                    b'"event":"signed_transfer_order_delivered_to_collector"' not in line):
                continue
            event = json.loads(line)
            if not event["matches_created_order"]:
                continue
            oid = event["order_id"]
            if event["event"] == "transfer_order_delivered_to_authority":
                forward.add((oid, event["node"]))
            elif event["signature_valid"]:
                returned.add((oid, event["authority"]))
    return len(forward), len(returned)


def load():
    frame = pd.read_csv(DATA / "campaign_t_per_seed.csv")
    expected = {(a, n, r, s) for a in AUTH for n in range(a+8, 65, 8)
                for r in RATES for s in (20, 21, 22)}
    keys = list(frame[["authorities","network_nodes","payment_rate","seed"]].itertuples(index=False,name=None))
    if len(keys) != len(expected) or set(keys) != expected or not frame.status.eq("verified").all():
        raise ValueError("Incomplete, unverified, or duplicate Campaign T runs")
    denominator = frame.n_certified_60s.replace(0, np.nan)
    frame["mb_per_cert"] = frame.net_bytes_total / 1e6 / denominator
    frame["frames_per_cert"] = frame.mac_unicast_tx_frames / denominator
    frame["timely_tps"] = frame.n_certified_60s / 60
    phases = frame.transport_failure_phases.map(ast.literal_eval)
    names = sorted({key.split(":")[-1] for counts in phases for key in counts})
    for name in names:
        frame[name] = phases.map(lambda counts: sum(v for k,v in counts.items() if k.split(":")[-1] == name))
    for row in frame[frame.network_nodes >= 32].itertuples():
        to, sto = delivery_pairs(DATA / "t" / f"{row.case_id}_seed{row.seed}")
        frame.loc[row.Index, ["to_pct","sto_pct"]] = np.array([to,sto])*100 / row.possible_pairs
    return frame, names


def save(fig, name, title, caption, legend):
    fig.suptitle(title, fontsize=15, fontweight="bold", y=.995)
    handles, labels = legend
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(.5,.95),
               ncol=len(labels), frameon=False, fontsize=9)
    fig.text(.5,.015,caption,ha="center",fontsize=9)
    fig.tight_layout(rect=(0,.055,1,.90), h_pad=1.3, w_pad=1.4)
    fig.savefig(OUT / (name+".png"), dpi=190, bbox_inches="tight")
    plt.close(fig)


def density_panels(frame, specs, name, title, caption):
    fig, grid = plt.subplots(len(specs),3,figsize=(13,6.6),sharex=True,sharey="row",squeeze=False)
    for col,a in enumerate(AUTH):
        for row,(metric,label) in enumerate(specs):
            ax=grid[row,col]
            for rate, color, marker in zip(RATES,COLORS,MARKS):
                group=frame[(frame.authorities==a)&(frame.payment_rate==rate)].groupby("density_per_ha")[metric]
                points=group.mean().where(group.count()==3)
                ax.plot(points.index,points,color=color,marker=marker,label=f"{rate:g}/s")
                for missing in points.index[points.isna()]:
                    ax.plot(missing,.025,marker="x",color=color,transform=ax.get_xaxis_transform())
            if not row: ax.set_title(f"{a} authorities")
            if not col: ax.set_ylabel(label)
            if row==len(specs)-1: ax.set_xlabel(DENSITY)
            ax.grid(axis="y", alpha=.22)
            ax.set_yscale("log")
    save(fig,name,title,caption,grid[0,0].get_legend_handles_labels())


def main():
    global DATA, OUT
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=DATA)
    parser.add_argument('--output-dir',type=Path,default=OUT)
    args=parser.parse_args()
    DATA=args.root
    OUT=args.output_dir
    f, phases=load()
    OUT.mkdir(parents=True,exist_ok=True)
    fig,axes=plt.subplots(4,3,figsize=(13,9.5),sharey=True)
    for i,rate in enumerate(RATES):
        for j,a in enumerate(AUTH):
            ax=axes[i,j]
            means=f[(f.payment_rate==rate)&(f.authorities==a)].groupby("density_per_ha")[phases].mean()
            base=np.zeros(len(means))
            for phase in phases:
                ax.bar(means.index,means[phase],bottom=base,width=1.55,label=phase)
                base+=means[phase]
            if not i: ax.set_title(f"{a} authorities")
            if not j: ax.set_ylabel(f"{rate:g}/s\nFailures/run")
            ax.set_xticks(means.index)
            if i==3: ax.set_xlabel(DENSITY)
    save(fig,"T_failure_phases","Recorded peer-exchange failures by transport phase",
         "Mean event count across three seeds. Contact misses and failed exchanges share phase labels. Unknown includes unclassified incoming misses.",
         axes[0,0].get_legend_handles_labels())
    density_panels(f,[("mb_per_cert","Interface RX + TX (MB/certificate)"),
                      ("frames_per_cert","Queued unicast frames/certificate")],
                   "T_certification_cost","Network cost per payment certified within 60 seconds",
                   "Mean of three per-run ratios. × marks an undefined three-seed mean (one seed certified zero). Interface totals sum RX and TX across nodes.")
    density_panels(f,[("exchange_duration_ms_median","Median duration (ms)"),
                      ("exchange_duration_ms_p95","95th percentile (ms)")],
                   "T_exchange_duration","Duration of completed peer exchanges",
                   "Mean of three within-run quantiles. × marks a missing quantile (one seed completed zero exchanges).")
    fig,axes=plt.subplots(4,3,figsize=(13,9.5),sharex=True,sharey=True)
    for i,rate in enumerate(RATES):
        for j,a in enumerate(AUTH):
            ax=axes[i,j]
            means=f[(f.payment_rate==rate)&(f.authorities==a)&(f.network_nodes>=32)].groupby("network_nodes")[["to_pct","sto_pct"]].mean()
            for offset,metric,label,color in [(-1.5,"to_pct","TransferOrder",COLORS[0]),(1.5,"sto_pct","SignedTransferOrder",COLORS[1])]:
                ax.bar(means.index+offset,means[metric],width=3,label=label,color=color)
            ax.set(ylim=(0,105),xticks=[32,40,48,56,64])
            if not i: ax.set_title(f"{a} authorities")
            if not j: ax.set_ylabel(f"{rate:g}/s\nPairs (%)")
            if i==3: ax.set_xlabel("Total nodes")
    save(fig,"T_delivery_asymmetry","Forward deliveries and valid signed returns by run end",
         "Distinct payment–authority pairs / (created payments × authorities), averaged across seeds. Includes valid returns observed after quorum.",
         axes[0,0].get_legend_handles_labels())
    fig,axes=plt.subplots(1,3,figsize=(13,4.6),sharex=True,sharey=True)
    for a,ax in zip(AUTH,axes):
        for n,color,marker in zip((24,32,48,64),COLORS,MARKS):
            group=f[(f.authorities==a)&(f.network_nodes==n)].groupby("payment_rate").timely_tps.mean()
            if len(group): ax.plot(group.index,group,color=color,marker=marker,label=f"{n} nodes")
        ax.set(title=f"{a} authorities",xlabel="Offered payments/s",xticks=RATES,ylim=(0,None))
        ax.grid(axis="y",alpha=.22)
    axes[0].set_ylabel("Timely certified payments/s")
    save(fig,"T_offered_vs_goodput","Offered load and achieved timely certification goodput",
         "Mean timely certificates per 60 s of offered traffic, seeds 20–22. The 24-node topology was measured for 8 and 16 authorities.",
         axes[0].get_legend_handles_labels())
    columns=["case_id","seed","authorities","network_nodes","density_per_ha","payment_rate","n_created",
             "n_certified_60s","net_bytes_total","mac_unicast_tx_frames","mb_per_cert","frames_per_cert",
             "exchange_duration_ms_median","exchange_duration_ms_p95","to_pct","sto_pct","timely_tps",
             "transport_failure_phases",*phases]
    f[columns].to_csv(OUT/"networking_per_seed.csv",index=False)


if __name__=="__main__":
    main()
