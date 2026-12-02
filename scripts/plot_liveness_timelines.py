"""Reconstruct liveness timelines using first payment creation and certification events."""
from pathlib import Path
import gzip,json,csv
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'figures/btvn_load_stress/timelines'
SERIES={
'mobility':[('low','Low speed'),('medium','Medium speed'),('mixed','Mixed speeds'),('high','High speed')],
'capacity':[('medium','Baseline'),('exchange2','2 bundles/exchange'),('store16','16-bundle store'),('tight','Both limits')]}
COLORS=['#0072B2','#D55E00','#009E73','#882255']


def extract(path):
    created,certified={},{}
    origin=stop=None
    with gzip.open(path/'traces/payments.jsonl.gz','rb') as stream:
        for line in stream:
            if not any(k in line for k in (b'"payment_created"',b'"confirmation_created"',b'"traffic_window_configured"',b'"runtime_stopped"')):
                continue
            e=json.loads(line)
            if e['event']=='traffic_window_configured': origin=e['started_at']
            elif e['event']=='runtime_stopped':stop=e['time']
            elif e['event']=='payment_created':created[e['order_id']]=e['time']
            elif e['event']=='confirmation_created':
                oid=e['order_id'];certified[oid]=min(certified.get(oid,e['time']),e['time'])
    assert origin is not None and stop is not None
    status=json.loads((path/'btvn_run_status.json').read_text())
    assert status['status']=='PASS'
    metrics=json.loads((path/'btvn_metrics.json').read_text())
    assert len(created)==metrics['n_created'] and len(certified)==metrics['n_confirmed']
    rows=[]
    for start in range(0,480,10):
        end=start+10
        if origin+end>stop:break
        ids=[oid for oid,t in certified.items() if origin+start<=t<origin+end]
        latency=[certified[oid]-created[oid] for oid in ids]
        outstanding=sum(t<origin+end and certified.get(oid,float('inf'))>=origin+end for oid,t in created.items())
        rows.append(dict(start_s=start,end_s=end,certified=len(ids),throughput=len(ids)/10,
                         p50=np.median(latency) if latency else np.nan,
                         p95=np.percentile(latency,95) if latency else np.nan,outstanding=outstanding))
    return rows


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    records=[]
    for family,series in SERIES.items():
        for tag,rate in [('r0p5',.5),('r1',1),('r2',2),('r5',5)]:
            fig,axes=plt.subplots(3,1,figsize=(10,6.6),sharex=True)
            for (prefix,label),color in zip(series,COLORS):
                runs=[]
                for seed in (20,21,22):
                    rows=extract(ROOT/'results/btvn_load_stress/stress'/f'{prefix}_{tag}_seed{seed}')
                    runs.append(rows)
                    if family=='mobility' or prefix!='medium':
                        records.extend(dict(case=prefix,rate=rate,seed=seed,**r) for r in rows)
                bins=min(map(len,runs))
                x=np.array([r['start_s']+5 for r in runs[0][:bins]])
                for ax,key in zip(axes,['throughput','p95','outstanding']):
                    vals=np.array([[r[key] for r in rows[:bins]] for rows in runs])
                    # Require an observed quantile in every seed for a three-seed latency mean.
                    mean=np.mean(vals,axis=0)
                    ax.plot(x,mean,color=color,lw=1.5,label=label)
                    if key=='throughput':
                        ax.fill_between(x,np.min(vals,axis=0),np.max(vals,axis=0),color=color,alpha=.09)
            axes[0].set_ylabel('Certified payments/s')
            axes[1].set_ylabel('Completion latency p95 (s)')
            axes[2].set_ylabel('Outstanding payments')
            for ax in axes:
                ax.axvspan(360,480,color='.85',alpha=.5)
                ax.set_xlim(0,480);ax.grid(alpha=.25)
            axes[2].set_xlabel('Time from traffic start (s)')
            axes[0].legend(ncol=4,fontsize=8,loc='upper center',bbox_to_anchor=(.5,1.27))
            fig.suptitle(f'{family.capitalize()} over time · {rate:g} offered payments/s',y=.99)
            fig.text(.5,.015,'10 s bins; three-seed means. Throughput shading spans seeds. Grey = drain after traffic stops.\nLatency gaps indicate a seed with zero completions. Outstanding includes all uncertified created payments.',ha='center',fontsize=8)
            fig.tight_layout(rect=(0,.06,1,.95))
            fig.savefig(OUT/f'{family}_{tag}.png',dpi=180)
            plt.close(fig)
    with (OUT/'timeline_bins.csv').open('w') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)


if __name__=='__main__':main()
