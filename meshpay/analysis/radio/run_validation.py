"""Assess completion, payment progress, deadline outcomes and trace integrity separately."""
from __future__ import annotations
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from meshpay.analysis.radio.attribution import records, reconstruct


def assess_outcome(metrics: dict, status: dict, timing: dict) -> dict:
    """Positive confirmation is a run-end progress requirement, not a 60 s target."""
    confirmed=metrics.get('n_confirmed',0)
    checks=dict(
        process_completed=status.get('exit_code')==0 and status.get('status')=='PASS',
        timing_valid=(abs(timing.get('traffic_duration_s',0)-540)<=1 and
            abs(timing.get('settle_time_s',0)-60)<=.01 and timing.get('network_raw_covers_settle') is True),
        payment_progress=(metrics.get('n_created',0)>0 and metrics.get('n_to_deliveries',0)>0 and confirmed>0),
        router_traces_complete=(metrics.get('router_traces_complete') is True and status.get('router_trace_status')=='PASS'))
    return dict(schema_version=2,configuration='20 clients, 8 authorities, 540 s generation + 60 s settlement',
        checks=checks,created=metrics.get('n_created'),authority_delivery=metrics.get('n_to_deliveries'),
        confirmed_by_end=confirmed,confirmed_within_60s=metrics.get('n_certified_60s'),
        accepted_by_end=metrics.get('n_accepted'),
        deadline_outcome='NO_CONFIRMATIONS_WITHIN_60S' if metrics.get('n_certified_60s')==0 else 'OBSERVED',
        incomplete_router_nodes=metrics.get('incomplete_router_nodes',[]),observed_timing=timing,
        note='Deadline outcomes are performance results. Full radio/publication validity additionally requires complete instrumentation and exact attribution.')


def _radio_records(run: Path):
    # Native captures contain enqueue records and redundant metadata that exact
    # reconstruction does not need. Keep all attempt/member identities and the
    # original timing/sequence fields, including unsupported traffic, so shared
    # aggregates cannot become falsely attributable through filtering.
    fields={'event','schema_version','frame_id','aggregate_id','enqueue_ns','start_ns','rf_end_ns',
        'completion_ns','service_ns','rf_ns','stage','backoff_slots','psdu_bytes','cw','tcp',
        'he_su','response_ns','response_rf_ns','success','actual_delivery_ns'}
    selected=[];counts=Counter()
    for row in records([run/'radio_v2.jsonl.gz']):
        event=row['event'];counts[event]+=1
        if event in ('header','end'):selected.append(row)
        elif event in ('attempt','delivery'):selected.append({key:value for key,value in row.items() if key in fields})
    return selected,dict(counts)


def assess_run(run: Path, *, include_radio=True) -> tuple[dict,dict|None]:
    input_errors=[]
    def document(name):
        try:
            value=json.loads((run/name).read_text())
            if not isinstance(value,dict):raise ValueError('expected a JSON object')
            return value
        except (OSError,ValueError) as exc:
            input_errors.append(f'{name}: {type(exc).__name__}: {exc}')
            return {}
    metrics=document('btvn_metrics.json')
    status=document('btvn_run_status.json')
    benchmark=document('benchmark.json')
    cfg=document('benchmark_config.json')
    report=assess_outcome(metrics,status,benchmark.get('timing',{}));report['source_run']=str(run.resolve())
    report['input_errors']=input_errors
    report['checks']['required_reports_complete']=not input_errors
    report['checks']['approved_configuration']=(cfg.get('clients'),cfg.get('authorities'),cfg.get('seed'),
        cfg.get('payment_rate'),cfg.get('duration'),cfg.get('settle_time'),cfg.get('medium'),
        cfg.get('wifi_mode'),cfg.get('routing'),cfg.get('radio_model_version'),
        cfg.get('channel'),cfg.get('bw_mhz'),cfg.get('attack'))==(
            20,8,101,2.,540.,60.,'adhoc','ax5','epidemic',2,36,20,'none')
    attribution=None
    report['radio_status']='NOT_EVALUATED'
    if include_radio:
        try:
            native,counts=_radio_records(run)
            attribution=reconstruct(native,list(records(sorted((run/'radio_sidecars').glob('*.gz')))))
            report.update(radio_status='COMPLETE',native_record_counts=counts,
                exact_exchanges=attribution['exact_exchanges'],coverage=attribution['coverage'],
                unclosed_sessions=attribution['unclosed_sessions'],attribution_exclusions=attribution['exclusions'])
        except (ValueError,EOFError,OSError) as exc:
            report.update(radio_status='INVALID',radio_error=f'{type(exc).__name__}: {exc}')
    report['checks']['exact_radio_attribution']=(report['radio_status']=='COMPLETE' and
        report.get('exact_exchanges',0)>0 and report.get('unclosed_sessions',1)==0)
    report['failed_checks']=[name for name,passed in report['checks'].items() if not passed]
    report['run_valid']=not report['failed_checks']
    report['reason']='; '.join(report['failed_checks']) or None
    return report,attribution


def write_assessment(run: Path, output: Path, *, include_radio=True, fresh=True):
    output.mkdir(parents=True,exist_ok=not fresh)
    report,attribution=assess_run(run,include_radio=include_radio)
    with (output/'radio_run_validity.json').open('x') as stream:stream.write(json.dumps(report,indent=2)+'\n')
    if attribution is not None:
        with (output/'radio_attribution.json').open('x') as stream:stream.write(json.dumps(attribution,indent=2)+'\n')
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True,help='Fresh assessment directory; original artifacts are never overwritten')
    parser.add_argument('--skip-radio',action='store_true',help='Inspect progress/trace flags without exact radio reconstruction')
    args=parser.parse_args()
    report=write_assessment(args.run,args.output,include_radio=not args.skip_radio)
    print(json.dumps({key:value for key,value in report.items() if key not in ('attribution_exclusions','observed_timing')},indent=2))
    return 0

if __name__=='__main__':raise SystemExit(main())
