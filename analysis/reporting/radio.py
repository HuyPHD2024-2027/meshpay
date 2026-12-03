#!/usr/bin/env python3
"""Six evidence-only visuals and CSV/JSON tables for the approved mobile run.

--pending exports clearly unavailable panels when root execution is outstanding.
No historical campaign observations are substituted for the approved run.
"""
from __future__ import annotations
import argparse
from collections import Counter,defaultdict
import csv
import gzip
import json
from pathlib import Path
import statistics
import sys
from experiments.paths import ROOT
from analysis.radio.attribution import records
from analysis.radio.audit import audit

NAMES=['01_timing','02_contention','03_phase_failures','04_payment_mac','05_counter_definitions','06_frame_attempts']
TITLES=['RF airtime, medium service, and application duration','Contention, retries, and terminal drops',
        'Exchange failures by protocol phase','Payment and MAC summary','Collision and interference accounting','Frames, attempts, retries, and terminal drops']

def export_table(out,name,rows):
    (out/f'{name}.json').write_text(json.dumps(rows,indent=2)+'\n')
    keys=list(dict.fromkeys(k for row in rows for k in row))
    with (out/f'{name}.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=keys);writer.writeheader();writer.writerows(rows)

def phases(run):
    side=list(records(sorted((run/'radio_sidecars').glob('*.gz'))))
    initiating={r['session_id'] for r in side if r['event']=='session_open' and r.get('initiator')}
    grouped=defaultdict(list);connections=[]
    for r in side:
        if r['event']=='connect_timing':connections.append(dict(session_id=r['session_id'],connect_us=(r['end_ns']-r['begin_ns'])/1000))
        if r['session_id'] in initiating and r['event']=='message' and r.get('exchange_id'):grouped[r['exchange_id']].append(r)
    rows=[]
    for eid,messages in grouped.items():
        messages.sort(key=lambda r:r['monotonic_ns']);last=messages[0]['monotonic_ns']
        for r in messages:
            now=r['monotonic_ns']
            rows.append(dict(exchange_id=eid,phase=r['message_type'],direction=r['direction'],bytes=r['end']-r['begin'],
                monotonic_ns=now,inter_message_us=(now-last)/1000,
                completed=any(m['message_type']=='exchange_ack' and m['direction']=='receive' for m in messages)))
            last=now
    return rows,connections

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path)
    parser.add_argument('--preflight',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--pending',action='store_true')
    args=parser.parse_args()
    if not args.pending and (not args.run or not args.preflight):parser.error('--run and --preflight required for measured export')
    args.output.mkdir(parents=True,exist_ok=False)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    if args.pending:
        for name,title in zip(NAMES,TITLES):
            export_table(args.output,name,[dict(status='PENDING_ROOT_EXECUTION',scope='20 clients + 8 authorities, audit-r3, seed 101',measurement=None)])
            fig,ax=plt.subplots(figsize=(11,4));ax.axis('off');ax.set_title(title,fontsize=15)
            ax.text(.5,.53,'New measurements unavailable',ha='center',fontsize=20)
            ax.text(.5,.32,'Awaiting authenticated root: calibration, then the 600-second mobile run.\nHistorical runs remain separate; no values have been substituted.',ha='center',fontsize=12)
            fig.tight_layout()
            for ext in ('png','pdf'):fig.savefig(args.output/f'{name}.{ext}',dpi=180)
            plt.close(fig)
        (args.output/'status.json').write_text(json.dumps(dict(status='PENDING_ROOT_EXECUTION',run_valid=None),indent=2)+'\n')
        return
    run=args.run
    provenance=json.loads((run/'radio_provenance.json').read_text())
    cfg=json.loads((run/'requested_config.json').read_text())
    if (cfg['clients'],cfg['authorities'],cfg['seed'],cfg['duration'],cfg['settle_time'])!=(20,8,101,540.,60.):raise ValueError('not the approved base configuration')
    if provenance['revision']!='ax5-audit-r3':raise ValueError('wrong radio revision')
    validity=json.loads((run/'radio_run_validity.json').read_text())
    if not validity['run_valid']:raise ValueError('invalid mobile run; retain diagnostics and do not publish measured replacements')
    benchmark=json.loads((run/'benchmark.json').read_text());timing=benchmark['timing']
    metrics=json.loads((run/'btvn_metrics.json').read_text())
    origin=(timing['traffic_started_at']*1e9-provenance['clock_anchor']['wall_ns']+provenance['clock_anchor']['monotonic_ns'])
    settle=(timing['settle_started_at']-timing['traffic_started_at'])
    native=list(records([run/'radio_v2.jsonl.gz']))
    attempts=[r for r in native if r['event']=='attempt'];deliveries=[r for r in native if r['event']=='delivery']
    unique={(r['aggregate_id'],r['stage']):r for r in attempts}
    summary_rows=[];audit_rows=[]
    paths=[('mobile',run)]
    preflight=json.loads((args.preflight/'preflight_summary.json').read_text())
    for phase in ('two-node','three-node-low'):
        paths += [(phase,Path(r['run'])) for r in preflight['cases'] if r['phase']==phase]
    for label,path in paths:
        rows,summary=audit(path)
        export_table(args.output,'timing_'+path.name,rows)
        summary_rows.append(dict(condition=label,run=str(path),exact=summary['sample_count'],coverage=summary['coverage'],
            mean_formula_service_us=summary['mean_formula_us'],mean_service_us=summary['mean_radio_service_us'],
            mean_rf_us=statistics.mean(r['rf_us'] for r in rows),mean_formula_rf_us=statistics.mean(r['formula_rf_us'] for r in rows),relative_mean_error=summary['relative_mean_error'],
            reconstruction_error_us=summary['max_realized_reconstruction_error_us'],
            independent_prediction=json.dumps(summary.get('independent_prediction'))))
        audit_rows.extend(dict(r,condition=label) for r in rows)
    export_table(args.output,NAMES[0],summary_rows)
    phase_rows,connects=phases(run);export_table(args.output,'application_phases',phase_rows)
    export_table(args.output,'connection_timings',connects)
    by_exchange=defaultdict(list)
    for r in phase_rows:by_exchange[r['exchange_id']].append(r)
    app=[(max(r['monotonic_ns'] for r in rows)-min(r['monotonic_ns'] for r in rows))/1e6 for rows in by_exchange.values() if rows[0]['completed']]
    fig,axes=plt.subplots(1,2,figsize=(11,4))
    labels=['two-node','three-node-low','mobile']
    for i,label in enumerate(labels):
        samples=[r for r in audit_rows if r['condition']==label]
        for offset,key,title in ((-.3,'formula_rf_us','Formula RF'),(-.1,'rf_us','Native RF'),(.1,'formula_mean_backoff_us','Formula service'),(.3,'service_us','Native service')):
            axes[0].bar(i+offset,statistics.mean(r[key] for r in samples)/1000,width=.2,label=title if i==0 else None)
    axes[0].set_xticks(range(3),['2 nodes','3 nodes','Mobile']);axes[0].set_ylabel('Mean sum per exact exchange (ms)');axes[0].legend(fontsize=7)
    axes[1].bar(['Connect','Post-connect'],[statistics.mean(r['connect_us'] for r in connects)/1000 if connects else float('nan'),statistics.mean(app) if app else float('nan')])
    axes[1].set_ylabel('Application elapsed duration (ms)');axes[1].set_title('Completed exchanges; separate sample coverage',fontsize=9)
    save(plt,fig,args.output,NAMES[0])
    bins=[]
    enqueued=[r for r in native if r['event']=='enqueue']
    for start in range(0,600,10):
        group=[r for r in unique.values() if start<=(r['start_ns']-origin)/1e9<start+10]
        frame_group=[r for r in attempts if start<=(r['start_ns']-origin)/1e9<start+10]
        drops=[r for r in deliveries if not r['success'] and start<=(r['completion_ns']-origin)/1e9<start+10]
        queued=[r for r in enqueued if start<=(r['enqueue_ns']-origin)/1e9<start+10]
        bins.append(dict(start_s=start,aggregate_attempts=len(group),overlap_exposed=sum(r['interference_noise_ratio']>0 for r in group),
            overlap_fraction=sum(r['interference_noise_ratio']>0 for r in group)/len(group) if group else None,
            frame_attempts=len(frame_group),retry_frame_attempts=sum(r['stage']>0 for r in frame_group),
            retry_attempt_fraction=sum(r['stage']>0 for r in frame_group)/len(frame_group) if frame_group else None,
            terminal_drops=len(drops),enqueued_frames=len(queued)))
    export_table(args.output,NAMES[1],bins)
    fig,axes=plt.subplots(3,1,figsize=(11,6),sharex=True)
    for ax,key,title in zip(axes,['overlap_fraction','retry_attempt_fraction','terminal_drops'],['Overlap-exposed aggregate attempts / aggregate attempts','Retry frame attempts / all frame attempts','Terminal frame drops per 10 s']):
        ax.plot([r['start_s']+5 for r in bins],[float('nan') if r[key] is None else r[key] for r in bins]);ax.set_ylabel(title,fontsize=8);ax.axvspan(settle,600,color='gold',alpha=.2)
    axes[-1].set_xlabel('Seconds since generation began; shaded = settlement');save(plt,fig,args.output,NAMES[1])
    events=[]
    for path in sorted((run/'traces').glob('router-*.jsonl*')):
        opener=gzip.open if path.suffix=='.gz' else open
        with opener(path,'rt') as stream:events.extend(json.loads(line) for line in stream)
    if not any(r['event']=='radio_exchange_started' for r in events):raise ValueError('missing exchange lifecycle instrumentation')
    starts={r['attempt_id']:r for r in events if r['event']=='radio_exchange_started'}
    finishes={r['attempt_id']:r for r in events if r['event']=='radio_exchange_finished'}
    phases_rows=[]
    for start in range(0,600,10):
        cohort=[r for r in starts.values() if start<=(r['started_ns']-origin)/1e9<start+10]
        counts=Counter(finishes[r['attempt_id']]['phase'] for r in cohort if r['attempt_id'] in finishes and not finishes[r['attempt_id']]['success'])
        for phase in ('connect','sv_send','sv_recv','batch_recv','batch_send','ack_recv'):
            phases_rows.append(dict(start_s=start,phase=phase,aborts=counts[phase],attempts_started=len(cohort),
                abort_rate=counts[phase]/len(cohort) if cohort else None,
                censored=sum(r['attempt_id'] not in finishes for r in cohort)))
    export_table(args.output,NAMES[2],phases_rows)
    fig,ax=plt.subplots(figsize=(11,4))
    for phase in dict.fromkeys(r['phase'] for r in phases_rows):
        rows=[r for r in phases_rows if r['phase']==phase];ax.plot([r['start_s']+5 for r in rows],[r['abort_rate'] if r['abort_rate'] is not None else float('nan') for r in rows],label=phase)
    ax.axvspan(settle,600,color='gold',alpha=.2);ax.set_xlabel('Attempt-start cohort (s)');ax.set_ylabel('Aborts in phase / initiated attempts');ax.legend(fontsize=8);save(plt,fig,args.output,NAMES[2])
    data=[dict(metric=k,value=metrics.get(k),scope=scope) for k,scope in [
        ('n_created','payments created'),('n_to_deliveries','authority transfer deliveries'),('n_certified_60s','payments confirmed within 60 s'),
        ('n_accepted','payments accepted by run end'),('mac_unicast_tx_frames','native queued unicast data MPDUs')]]
    data.append(dict(metric='exact_radio_coverage',value=summary_rows[0]['coverage'],scope='exact attributed exchanges / observed starts'))
    export_table(args.output,NAMES[3],data);table_figure(plt,args.output,NAMES[3],TITLES[3],data)
    counters=[dict(metric='Overlap-exposed aggregate attempts',value=sum(r['interference_noise_ratio']>0 for r in unique.values()),scope='unique (aggregate ID, retry stage); not collision-caused failures'),
        dict(metric='Failed aggregate attempts',value=sum(not r['success'] for r in unique.values()),scope='PER draws with summed overlap SINR; overlaps and channel errors not addable'),
        dict(metric='Bianchi collision probability',value='analytical only',scope='0.105 (2 active) / 0.178 (3 active); not extra retries/frame'),
        dict(metric='Response RF',value='ideal modeled BA/ACK',scope='no independent response PER; SIFS excluded from RF'),
        dict(metric='Legacy hidden heuristic counters',value='bypassed',scope='do not use v1 hidden-collision counters for v2')]
    export_table(args.output,NAMES[4],counters);table_figure(plt,args.output,NAMES[4],TITLES[4],counters)
    frameids={r['frame_id'] for r in attempts};extra=sum(r['stage']>0 for r in attempts)
    frame_table=[dict(metric=k,value=v,scope=s) for k,v,s in [
        ('Enqueued frames',len(enqueued),'all native traffic; includes management/broadcast'),
        ('Attempted frames',len(frameids),'unique frame IDs'),('Physical aggregate attempts',len(unique),'unique (aggregate ID, retry stage)'),
        ('Logical frame attempts',len(attempts),'aggregate members counted separately'),('Extra frame attempts',extra,'stage > 0'),
        ('Extra retries / attempted frame',extra/len(frameids) if frameids else None,'not a probability'),
        ('Terminal drops',sum(not r['success'] for r in deliveries),'unsuccessful terminal frame callbacks'),
        ('Unfinished frames',len(enqueued)-len(deliveries),'enqueue count minus terminal callback count')]]
    export_table(args.output,NAMES[5],frame_table);table_figure(plt,args.output,NAMES[5],TITLES[5],frame_table)
    (args.output/'status.json').write_text(json.dumps(dict(status='MEASURED',run_valid=True,run=str(run),single_seed=True),indent=2)+'\n')

def save(plt,fig,out,name):
    fig.tight_layout()
    for ext in ('png','pdf'):fig.savefig(out/f'{name}.{ext}',dpi=180)
    plt.close(fig)

def table_figure(plt,out,name,title,rows):
    fig,ax=plt.subplots(figsize=(14,4));ax.axis('off');ax.set_title(title,fontsize=14)
    table=ax.table(cellText=[[r['metric'],str(r['value']),r['scope']] for r in rows],colLabels=['Quantity','Value','Measurement scope / denominator'],colWidths=[.26,.17,.57],loc='center',cellLoc='left')
    table.auto_set_font_size(False);table.set_fontsize(8);table.scale(1,1.9);save(plt,fig,out,name)

if __name__=='__main__':main()
