#!/usr/bin/env python3
"""Held-out two/three-node calibration; historical three-sender test has four nodes."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from meshpay.paths import ROOT


def matrix(seeds,rates,duration,two_node_duration=60.):
    cases=[]
    for seed in seeds:
        cases.append(dict(contenders=1,rate=4.,duration=two_node_duration,seed=seed,phase='two-node',mode='poisson',distance_m=5.))
        cases.append(dict(contenders=2,rate=4.,duration=two_node_duration,seed=seed,phase='three-node-low',mode='poisson',distance_m=5.))
        for rate in rates:
            cases.append(dict(contenders=2,rate=rate,duration=duration,seed=seed,phase='three-node-concurrent',mode='poisson',distance_m=5.))
        cases.append(dict(contenders=2,rate=100.,duration=duration,seed=seed,phase='three-node-backlog',mode='backlog',distance_m=5.))
        cases.append(dict(contenders=2,rate=20.,duration=duration,seed=seed,phase='three-node-hidden',mode='poisson',distance_m=25.))
    return cases


def analyze_case(run):
    from meshpay.analysis.radio.attribution import records,reconstruct,PendingFramesAtShutdown
    native=list(records([run/'radio_v2.jsonl.gz']))
    sidecars=list(records(sorted((run/'radio_sidecars').glob('*.gz'))))
    try:
        report=reconstruct(native,sidecars)
        report['trace_status']='COMPLETE'
        return report
    except PendingFramesAtShutdown as error:
        # The old footer identifies no pending frame IDs. Keep this entire
        # trace out of exact timing samples; transport comes from worker logs.
        expected={r['exchange_id'] for r in sidecars if r['event']=='message' and r.get('direction')=='send' and r.get('exchange_id')}
        complete={r['exchange_id'] for r in sidecars if r['event']=='exchange_complete' and r.get('direction')=='receive'}
        opened={r['session_id'] for r in sidecars if r['event']=='session_open'}
        closed={r['session_id'] for r in sidecars if r['event']=='session_close'}
        return dict(schema_version=2,trace_status='CENSORED_PENDING_AT_SHUTDOWN',trace_error=str(error),
            exchanges=[],exact_exchanges=0,expected_exchanges=len(expected),coverage=0.,
            protocol_completed_exchanges=len(expected & complete),unclosed_sessions=len(opened-closed),
            mac_drop_probability=None,tcp_mac_drop_probability=None,
            exclusions={'native_pending_at_shutdown':1,'exchange_censored_trace':len(expected)})


def close_capture_and_network(process,net):
    try:
        if process is not None:
            if process.poll() is None: process.terminate()
            try:
                code=process.wait(timeout=5)
            except subprocess.TimeoutExpired as error:
                process.kill();process.wait()
                raise RuntimeError('owned wmediumd did not finish its shutdown drain; trace remains invalid') from error
            if code!=0:
                raise RuntimeError(f'owned wmediumd exited with status {code}; inspect its log')
    finally:
        if net is not None: net.stop()


def completed_report(run,manifest):
    previous=json.loads((run/'config.json').read_text())
    if previous!=manifest:
        raise RuntimeError(f"resume configuration mismatch in {run}; choose a new output directory")
    required=[run/'radio_v2.jsonl.gz']
    if any(not path.is_file() for path in required) or not any((run/'radio_sidecars').glob('*.gz')):
        raise RuntimeError(f"incomplete run in {run}; preserved for diagnosis; choose a new output directory")
    if not (run/'attribution.json').is_file():
        recovered=analyze_case(run)
        with (run/'attribution.json').open('x') as stream:
            stream.write(json.dumps(recovered,indent=2)+'\n')
    report=json.loads((run/'attribution.json').read_text())
    if report.get('schema_version')!=2:
        raise RuntimeError(f"unsupported cached attribution schema in {run}")
    return report


def case_result(case,run,report):
    workers=[json.loads(path.read_text()) for path in sorted(run.glob('sta*.json'))]
    if len(workers)!=case['contenders']:
        raise ValueError(f"missing worker results in {run}")
    offered=sum(w['offered'] for w in workers)
    completed=sum(w['completed'] for w in workers)
    failed=sum(w['failed'] for w in workers)
    remaining=sum(w['queue_remaining'] for w in workers)
    calibration={}
    if report['exact_exchanges'] and (run/'radio_provenance.json').exists():
        from meshpay.analysis.radio.audit import audit
        _,calibration=audit(run)
        (run/'timing_audit.json').write_text(json.dumps(calibration,indent=2)+'\n')
    return dict(**case,run=str(run),offered=offered,completed=completed,
        calibration_status=calibration.get('calibration_status','NOT_EVALUATED'),
        formula_mean_us=calibration.get('mean_formula_us'),service_mean_us=calibration.get('mean_radio_service_us'),
        reconstruction_error_us=calibration.get('max_realized_reconstruction_error_us'),
        independent_prediction=calibration.get('independent_prediction'),
        failed=failed,queue_remaining=remaining,exact=report['exact_exchanges'],coverage=report['coverage'],
        transport_status='PASS' if offered>0 and completed==offered and not failed and not remaining else 'INCOMPLETE',
        trace_status=report.get('trace_status','COMPLETE'),
        exact_sample_status='AVAILABLE' if report['exact_exchanges'] else 'UNAVAILABLE',
        exclusions=report.get('exclusions',{}))


def record_case(output,results,case,run,report):
    row=case_result(case,run,report)
    results.append(row)
    (output/'progress.json').write_text(json.dumps(results,indent=2)+'\n')
    if not row['completed']:
        raise RuntimeError(f"no completed exchanges in {run}; inspect worker logs")
    if case['phase']=='two-node' and not row['exact']:
        raise RuntimeError(f"isolated calibration has no exact samples in {run}; inspect attribution.json")
    if not row['exact']:
        print(f"{run.name}: transport {row['completed']}/{row['offered']}; no exact samples; exclusions retained",flush=True)
    return row


def suite_result(results):
    unavailable=[r['run'] for r in results if not r['exact']]
    transport=bool(results) and all(r['transport_status']=='PASS' for r in results)
    return dict(schema_version=2,status='PASS' if transport else 'INCOMPLETE',
        transport_status='PASS' if transport else 'INCOMPLETE',
        prediction_validation_status='PARTIAL' if unavailable else 'SAMPLES_AVAILABLE',
        no_exact_sample_cases=unavailable,censored_trace_cases=[r['run'] for r in results if r.get('trace_status','COMPLETE')!='COMPLETE'],cases=results,
        note='Transport completion and exact-sample availability are separate. PASS does not certify prediction accuracy.')


def extend_if_short(cases,results,case,max_extensions):
    if case['phase'] in ('two-node','three-node-low'):
        total=sum(r['exact'] for r in results if r['phase']==case['phase'] and r['seed']==case['seed'])
        trial=case.get('trial',0)
        if total<100 and trial<max_extensions:
            cases.append(dict(case,trial=trial+1,duration=case['duration']*2))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'results/radio_exchange_v2/ax5-audit-r3/preflight_heldout')
    parser.add_argument('--seeds',type=int,nargs='+',default=[101,102,103,104,105])
    parser.add_argument('--rates',type=float,nargs='+',default=[20])
    parser.add_argument('--duration',type=float,default=10.)
    parser.add_argument('--two-node-duration',type=float,default=60.)
    parser.add_argument('--max-extensions',type=int,default=2,help='Extend only insufficient primary sample counts; never refit an error')
    parser.add_argument('--sample-role',choices=['development','heldout'],default='heldout')
    parser.add_argument('--resume',action='store_true',help='Reuse complete matching cases without overwriting raw evidence')
    parser.add_argument('--phases', nargs='+', choices=['two-node','three-node-low','three-node-concurrent','three-node-backlog','three-node-hidden'], help='Run only selected calibration conditions')
    parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args()
    if any(x<1 for x in args.seeds) or any(x<=0 for x in args.rates) or args.duration<=0 or args.two_node_duration<=0:
        parser.error('seeds, rates and duration must be positive')
    if args.sample_role=='development' and set(args.seeds)&set(range(101,106)):
        parser.error('seeds 101-105 are reserved for held-out comparisons')
    cases=matrix(args.seeds,args.rates,args.duration,args.two_node_duration)
    if args.phases:
        cases=[c for c in cases if c['phase'] in args.phases]
    if args.dry_run:
        print(json.dumps(dict(schema_version=2,cases=cases),indent=2));return
    if os.geteuid()!=0:parser.error('Mininet requires root; run with sudo')
    if '+contention-v2' not in subprocess.check_output(['/usr/bin/wmediumd','-V'],text=True):
        parser.error('install the prepared wmediumd stack first')
    from meshpay.network.wifi6.emulator import WiFi6EmulationConfig,create_wifi6_network
    from mn_wifi.wmediumdConnector import WStarter
    from meshpay.analysis.radio.attribution import records,reconstruct
    args.output=args.output.resolve()
    if args.output.exists() and not args.resume:
        parser.error('output exists; use --resume for matching completed runs or choose a new output directory')
    args.output.mkdir(parents=True,exist_ok=args.resume)
    results=[]
    from meshpay.experiments.common.provenance import fingerprint
    native_fingerprint=fingerprint()
    for number,case in enumerate(cases):
        run=args.output/f"{number:02d}_{case['phase']}_seed{case['seed']}_rate{case['rate']:g}_trial{case.get('trial',0)}"
        config=WiFi6EmulationConfig(n_nodes=case['contenders']+1,seed=case['seed'],
            topology='adhoc_calibrated',apply_tc=False,shadowing_variance=0.,distance_m=case['distance_m'])
        manifest=dict(schema_version=2,native_fingerprint=native_fingerprint,revision='ax5-audit-r3',sample_role=args.sample_role,radio_model_version=2,aggregate_limit=16,traffic=case,network=asdict(config))
        if run.exists():
            report=completed_report(run,manifest)
            record_case(args.output,results,case,run,report)
            extend_if_short(cases,results,case,args.max_extensions)
            print(f"Reused {run.name}",flush=True)
            continue
        run.mkdir()
        (run/'config.json').write_text(json.dumps(manifest,indent=2)+'\n')
        os.environ.update(WMEDIUMD_CONTENTION_VERSION='2',WMEDIUMD_CONTENTION_SEED=str(case['seed']),
            WMEDIUMD_AGGREGATE_LIMIT='16',WMEDIUMD_RADIO_TRACE=str(run/'radio_v2.jsonl.gz'),
            MESHPAY_RADIO_SIDECAR_DIR=str(run/'radio_sidecars'))
        os.environ.pop('WMEDIUMD_CALIBRATION_HIDDEN_RECEIVER',None)
        if case['phase']=='three-node-hidden':os.environ['WMEDIUMD_CALIBRATION_HIDDEN_RECEIVER']='1'
        from meshpay.models.radio.frozen_prediction import specification
        (run/'frozen_prediction.json').write_text(json.dumps(specification(),indent=2)+'\n')
        from meshpay.experiments.common.provenance import capture
        capture(run,manifest)
        net=None;capture_process=None;processes=[];streams=[]
        try:
            net,nodes=create_wifi6_network(config,stats_file=run/'wmediumd_stats.json')
            # sta2 is the geometric center; exactly two initiating peers surround it.
            if len(nodes)==3:
                nodes=sorted(nodes,key=lambda node:node.name!='sta2')
            receiver_mac=nodes[0].MAC()
            capture_process=WStarter.active_process
            if capture_process is None: raise RuntimeError('missing owned wmediumd process handle')
            worker=ROOT/'meshpay/experiments/radio/worker.py'
            log=(run/'receiver.log').open('w');streams.append(log)
            server=nodes[0].popen([sys.executable,str(worker),'server','--output',str(run/'ready')],stdout=log,stderr=subprocess.STDOUT)
            processes.append(server)
            deadline=time.monotonic()+5
            while not (run/'ready').exists():
                if server.poll() is not None or time.monotonic()>deadline:raise RuntimeError('receiver failed to start')
                time.sleep(.05)
            senders=[]
            start_at=time.monotonic()+2.
            for i,node in enumerate(nodes[1:]):
                log=(run/f'{node.name}.log').open('w');streams.append(log)
                process=node.popen([sys.executable,str(worker),'client','--host',nodes[0].IP(),
                    '--mode',case['mode'],'--start-at',str(start_at),'--rate',str(case['rate']),'--duration',str(case['duration']),
                    '--seed',str(case['seed']*1009+i),'--name',node.name,'--output',str(run/f'{node.name}.json')],
                    stdout=log,stderr=subprocess.STDOUT)
                senders.append(process);processes.append(process)
            for process in senders:
                if process.wait(timeout=case['duration']+40):raise RuntimeError('sender failed')
            time.sleep(1)  # let final TCP ACKs and sidecar closes drain
        finally:
            for process in processes:
                if process.poll() is None:process.terminate()
            for process in processes:
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:process.kill();process.wait()
            try:
                close_capture_and_network(capture_process,net)
            finally:
                for stream in streams:stream.close()
        if case['phase']=='three-node-hidden':
            station_rows=[r for r in records([run/'radio_v2.jsonl.gz']) if r['event']=='station']
            if next(r['mac'] for r in station_rows if r['idx']==1).lower()!=receiver_mac.lower():
                raise RuntimeError('controlled hidden receiver index does not match receiver MAC')
        report=analyze_case(run)
        (run/'attribution.json').write_text(json.dumps(report,indent=2)+'\n')
        row=record_case(args.output,results,case,run,report)
        extend_if_short(cases,results,case,args.max_extensions)
    result=suite_result(results)
    result['sample_role']=args.sample_role
    result['revision']='ax5-audit-r3'
    from meshpay.experiments.common.provenance import fingerprint
    result['source_fingerprint']=fingerprint()
    primary=[r for r in results if r['phase'] in ('two-node','three-node-low')]
    groups=[]
    for phase in ('two-node','three-node-low'):
        if args.phases and phase not in args.phases:
            continue
        for seed in args.seeds:
            samples=[r for r in primary if r['phase']==phase and r['seed']==seed and r['exact']]
            count=sum(r['exact'] for r in samples)
            measured=sum(r['service_mean_us']*r['exact'] for r in samples if r.get('service_mean_us') is not None)
            formula=sum(r['formula_mean_us']*r['exact'] for r in samples if r.get('formula_mean_us') is not None)
            error=formula/measured-1 if measured else None
            passed=count>=100 and error is not None and abs(error)<=.05 and all(r.get('reconstruction_error_us',1)<=.001 for r in samples)
            groups.append(dict(phase=phase,seed=seed,exact=count,relative_mean_error=error,status='PASS' if passed else 'FAIL'))
    result['primary_calibration_groups']=groups
    import random
    condition_stats=[]
    rng=random.Random(101)
    for phase in ('two-node','three-node-low'):
        seed_groups=[g for g in groups if g['phase']==phase and g['relative_mean_error'] is not None]
        if seed_groups:
            errors=[g['relative_mean_error'] for g in seed_groups]
            draws=sorted(sum(rng.choices(errors,k=len(errors)))/len(errors) for _ in range(2000))
            condition_stats.append(dict(phase=phase,seeds=len(errors),exact=sum(g['exact'] for g in seed_groups),
                mean_seed_relative_error=sum(errors)/len(errors),mean_seed_error_ci95=[draws[49],draws[1949]],
                ci_method='bootstrap independent seed means, 2000 draws'))
    result['calibration_conditions']=condition_stats
    accuracy=bool(groups) and all(g['status']=='PASS' for g in groups)
    result['timing_calibration_status']='PASS' if accuracy else 'FAIL'
    # Saturated workloads may leave application backlog. Require complete traces
    # and primary transport/calibration; preserve stress failures as observations.
    correctness=accuracy and all(r['transport_status']=='PASS' for r in primary) and all(r.get('trace_status')=='COMPLETE' for r in results)
    result['status']='PASS' if correctness else 'FAIL'
    stress=[r for r in results if r not in primary]
    result['stress_transport_status']=('PASS' if all(r['transport_status']=='PASS' for r in stress) else 'INCOMPLETE') if stress else 'NOT_RUN'
    result['selected_phases']=args.phases
    result['prediction_validation_status']='ISOLATED_HYPOTHESIS_EVALUATED_LOAD_PREDICTIONS_UNAVAILABLE'
    result['note']='Transport PASS is distinct from timing calibration and independent prediction.'
    (args.output/'preflight_summary.json').write_text(json.dumps(result,indent=2)+'\n')
    if result['status']!='PASS':
        raise RuntimeError('preflight correctness/calibration gate failed; inspect preflight_summary.json')
    (args.output/'PASS.json').write_text(json.dumps(result,indent=2)+'\n')
    print(f"Transport preflight passed; prediction validation: {result['prediction_validation_status']}",flush=True)



if __name__=='__main__':main()
