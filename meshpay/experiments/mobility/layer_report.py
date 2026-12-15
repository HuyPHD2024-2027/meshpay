"""Score frozen forecasts on PR2. Produce vector graphics and source tables."""
import csv
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from .layer_data import OUT, SEEDS, A, B, positions, run
from .predict import COUNTS, fit
from .quorum_replay import read_run, main as replay
from .usable_contacts import crossing_counts
from .layer_data import SIDES

plt.rcParams.update({"font.family":"serif","font.size":10,"axes.spines.top":False,
                     "axes.spines.right":False,"axes.linewidth":.6,"legend.fontsize":9})
blue, orange = "#1959a0", "#ce5700"


def save(name, labels, rows):
    with (OUT/(name+".csv")).open("w",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(labels.split())
        writer.writerows(rows)


def plot(name,x,y,p,xlabel,ylabel,tag="Forecast",obs="Emulation",band=None,live=None,live_label="Live emulation"):
    fig,ax=plt.subplots(figsize=(5.3,3.2),layout="constrained")
    ax.plot(x,y,"o-",color=blue,label=obs,markersize=4)
    ax.plot(x,p,"s--",color=orange,label=tag,markersize=4)
    if live is not None:
        ax.plot(x,live,"^-",color="#15785c",label=live_label,markersize=4)
    if band is not None:
        ax.fill_between(x,*band,color=orange,alpha=.16,label="95% blind range")
    ax.set(xlabel=xlabel,ylabel=ylabel,ylim=(0,None))
    if name=="radio":
        ax.set_xscale("log")
        ax.set_xticks(x,labels=[str(int(v)) for v in x])
        ax.minorticks_off()
    elif len(x)<=6:
        ax.set_xticks(x)
    ax.legend(frameon=False)
    ax.grid(axis="y",alpha=.22)
    for ext in (".pdf",".png"):
        fig.savefig(OUT/(name+ext),dpi=300)
    plt.close(fig)


def median(values):
    completed=values[(values>=0)&np.isfinite(values)]
    return np.median(completed) if len(completed) else np.nan


def main():
    simulations={k:np.load(OUT/f"frozen{k}.npz")["latency"] for k in COUNTS}
    draws=simulations[0]
    rec=np.load(OUT/"frozen0_recorded.npz")["latency"]
    campaign=OUT/"campaign"
    has_controls=all((campaign/f"p0_k0_seed{s}"/"payment.log").exists() for s in SEEDS)
    obs_runs=[campaign/f"p0_k0_seed{s}" if has_controls else run(s) for s in SEEDS]
    obs_tag="Emulation (controls)" if has_controls else "Emulation (PR2)"
    actual=np.array([[c-s for s,q,c,a in read_run(r)] for r in obs_runs])
    deadline=np.arange(0,61,5)
    obs=np.array([(actual<=t).mean() for t in deadline])
    mod=np.array([((rec>=0)&(rec<=t)).mean() for t in deadline])
    pred=np.array([((draws>=0)&(draws<=t)).mean() for t in deadline])
    plot("confirmation",deadline,obs*100,pred*100,"Seconds since submission","Confirmed (%)",
         tag="Blind forecast (5 s init)",obs=obs_tag,live=mod*100,live_label="Model (given mobility)")
    save("confirmation","deadline measured model forecast",zip(deadline,obs,mod,pred))
    rates=(draws>=0).sum(axis=2)/180
    rec_rates=(rec>=0).sum(axis=2)/180
    interval=np.quantile(rates,[.025,.975],axis=1)
    measured=np.isfinite(actual).sum(axis=1)/180
    med=np.array(list(map(median,draws)))
    med_rec=np.array(list(map(median,rec)))
    real=np.array(list(map(median,actual)))
    plot("throughput",SEEDS,measured,rates.mean(1),"Seed","Confirmed TPS",
         tag="Blind forecast (5 s init)",obs=obs_tag,band=interval,live=rec_rates.mean(1),live_label="Model (given mobility)")
    plot("latency",SEEDS,real,med,"Seed","Completed median (s)",
         tag="Blind forecast (5 s init)",obs=obs_tag,live=med_rec,live_label="Model (given mobility)")
    save("accuracy","seed tps_obs tps_model tps_pred p025 p975 error error_blind median_obs median_model median_pred error_s success60_obs success60_model success60_pred",
         zip(SEEDS,measured,rec_rates.mean(1),rates.mean(1),*interval,rec_rates.mean(1)-measured,rates.mean(1)-measured,
             real,med_rec,med,med_rec-real,(actual<=60).mean(1),((rec>=0)&(rec<=60)).mean((1,2)),((draws>=0)&(draws<=60)).mean((1,2))))
    replay(OUT)
    windows=[]
    meet=[]
    service=[]
    rounds=[]
    for seed in SEEDS:
        _,x,v=positions(seed)
        for t in range(0,180,30):
            if t:
                v=(x[t]-x[t-5])/5
            z=x[t]+np.arange(31)[:,None,None]*v
            y=SIDES-abs(z%(2*SIDES)-SIDES)
            windows.append([seed,t,*crossing_counts(y,A,B,30),*crossing_counts(x[t:t+31],A,B,30)])
        inside=np.linalg.norm(x[:,A]-x[:,B],axis=2)<=30
        meet.extend(np.maximum.accumulate(inside[:,~inside[0]],axis=0).T)
        data=np.load(OUT/f"train{seed}.npz")["service"]
        beta,setup,*_=fit(seed)
        expected=setup+beta*data[:,0]
        service.append([seed,len(data),setup,beta,expected.mean(),data[:,1].mean(),100*(expected.mean()/data[:,1].mean()-1)])
        rounds.extend(np.column_stack((data,expected)))
    save("service_seed","seed n setup beta predicted measured error_pct",service)
    data=np.array(rounds)
    bins=np.array([group.mean(0) for group in np.array_split(data[data[:,0].argsort()],12)])
    save("service","bytes measured forecast",bins)
    plot("service",bins[:,0]/1000,*bins[:,1:].T,"Mean wire size (kB)","Round time (s)","Held-out affine fit")
    save("windows","seed t predicted exposure observed outside",windows)
    windows=np.array(windows)
    counts=np.array([windows[windows[:,0]==s,2:].sum(0) for s in SEEDS])
    pe,po,oe,oo=counts.T
    rate=pe.sum()/po.sum()
    save("encounter","seed predicted observed gap_pct",zip(SEEDS,pe/po,oe/oo,100*(oe/oo/(pe/po)-1)))
    plot("encounter",SEEDS,1e4*oe/oo,1e4*pe/po,"Seed",r"Entries per $10^4$ outside pair-seconds","Rolling forecast")
    t=np.arange(0,181,10)
    m=np.mean(meet,axis=0)[t]
    model=-np.expm1(-rate*t)
    save("meeting","seconds n observed exponential",zip(t,[len(meet)]*len(t),m,model))
    plot("meeting",t,100*m,100*model,"Seconds since start","First meeting (%)","Constant hazard")
    radio=np.loadtxt(Path(__file__).with_name("radio_calibration.csv"),delimiter=",",skiprows=1)
    formula=201.5+13.6*np.ceil((22+8*radio[:,0])/1170)
    plot("radio",radio[:,0],radio[:,2],formula,"PSDU bytes","MAC service (μs)","Formula","Calibration trace")
    paths=np.loadtxt(OUT/"fixed_paths.csv",delimiter=",",skiprows=1)
    rows=[]
    for k,d in simulations.items():
        rows.append([k,100*k/16,d.shape[1],paths[k,-1],(d>=0).mean()*240/180,
                     paths[k,3]/1200,((d>=0)&(d<=60)).mean(),median(d)])
    save("sensitivity","k percent reps fixed_tps simulated_tps fixed60 simulated60 simulated_median",rows)
    _,pct,_,fx,sx,fd,sd,_=np.array(rows).T
    live = {}
    campaign = OUT/"campaign"
    if (campaign/"boundary.json").exists():
        bdata = json.loads((campaign/"boundary.json").read_text())
        records = json.loads((campaign/"live.json").read_text())
        base_group = [r for r in records if r["k"]==0 and r["placement"]==0]
        base_comp = sum(r["completed"] for r in base_group)
        base_early = sum(r["early"] for r in base_group)
        groups = []
        for k in COUNTS:
            group = [r for r in records if r["k"]==k and r["placement"]==0]
            if sorted(r["seed"] for r in group)!=list(SEEDS):
                raise ValueError("Unmatched campaign")
            delays = np.array([d for r in group for d in r["delays"]])
            comp = sum(r["completed"] for r in group)
            early = sum(r["early"] for r in group)
            groups.append([k,comp,1200-comp,comp/900,comp/base_comp,early/1200,early/base_early,median(delays)])
        save("live","k completed censored tps rx timely rd median",groups)
        fail_k = bdata.get("first_failure")
        if fail_k:
            placements = []
            for p in sorted({r["placement"] for r in records if r["k"]==fail_k}):
                pg = [r for r in records if r["k"]==fail_k and r["placement"]==p]
                if sorted(r["seed"] for r in pg)!=list(SEEDS):
                    continue
                p_delays = np.array([d for r in pg for d in r["delays"]])
                comp = sum(r["completed"] for r in pg)
                early = sum(r["early"] for r in pg)
                placements.append([p,fail_k,comp,1200-comp,comp/900,comp/base_comp,early/1200,early/base_early,median(p_delays)])
            save("live_placements","placement k completed censored tps rx timely rd median",placements)
        live = {"refusal":np.array(groups)[:,3],"deadline":100*np.array(groups)[:,5]}
    for name,y,p,label in [("refusal",fx,sx,"Quorums per second"),("deadline",100*fd,100*sd,"Quorum by 60 s (%)")]:
        plot(name,pct,y,p,"Refusing clients (%)",label,"Simulation","Fixed paths",live=live.get(name))


if __name__=="__main__":
    main()
