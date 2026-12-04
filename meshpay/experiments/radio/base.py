#!/usr/bin/env python3
"""Run the approved mobile workload and report evidence gates separately."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from meshpay.paths import ROOT
from meshpay.experiments.radio.specification import SPEC
from meshpay.experiments.liveness.suite import DEFAULT_BASELINE, execute_case, load_baseline_config
from dataclasses import replace


def preflight_gate(report,current_fingerprint):
    groups=report.get('primary_calibration_groups',[])
    expected={(phase,seed) for phase in ('two-node','three-node-low') for seed in range(101,106)}
    actual={(g['phase'],g['seed']) for g in groups}
    return (report.get('revision')=='ax5-audit-r3' and report.get('source_fingerprint')==current_fingerprint and
        report.get('timing_calibration_status')=='PASS' and report.get('sample_role')=='heldout' and actual==expected and
        all(g.get('exact',0)>=100 and g.get('status')=='PASS' and abs(g.get('relative_mean_error',1))<=.05 for g in groups))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed',type=int,default=101)
    parser.add_argument('--output-root',type=Path,default=ROOT/'results/radio_exchange_v2/ax5-audit-r3/20clients_seed101')
    parser.add_argument('--aggregate-limit',type=int,default=16)
    parser.add_argument('--preflight',type=Path,default=ROOT/'results/radio_exchange_v2/ax5-audit-r3/preflight_heldout/PASS.json')
    parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args()
    spec=replace(SPEC,clients=20,case_id='base_ax5_audit_r3_20c_8a_2tps_540s_60s',campaign='radio-v2',
        description='Approved mobile base: 20 clients, 8 authorities, audit-r3, no attacks')
    baseline=load_baseline_config(DEFAULT_BASELINE)
    baseline.update(radio_model_version=2,radio_aggregate_limit=args.aggregate_limit)
    if args.dry_run:
        from meshpay.experiments.liveness.suite import build_benchmark_config
        run=args.output_root/spec.campaign.lower()/f'{spec.case_id}_seed{args.seed}'
        print(json.dumps(build_benchmark_config(baseline,spec,run,args.seed,wifi_mode='ax5').to_dict(),indent=2))
        return
    if os.geteuid()!=0: parser.error('Mininet requires root; run this command with sudo')
    if not args.preflight.is_file(): parser.error('run the two-node and load-sweep preflight first')
    preflight=json.loads(args.preflight.read_text())
    if preflight.get('status')!='PASS' or preflight.get('schema_version')!=2:
        parser.error('preflight report is not a v2 PASS')
    from meshpay.experiments.common.provenance import fingerprint
    if not preflight_gate(preflight,fingerprint()):
        parser.error('current-revision held-out calibration must pass before the mobile run')
    if preflight.get('prediction_validation_status')=='PARTIAL':
        print('Transport preflight passed, but exact prediction validation is partial; T+ will collect additional evidence.',flush=True)
    version=subprocess.check_output(['/usr/bin/wmediumd','-V'],text=True)
    if '+contention-v2' not in version: parser.error('install the prepared wmediumd stack first')
    run=args.output_root/spec.campaign.lower()/f'{spec.case_id}_seed{args.seed}'
    if run.exists(): parser.error(f'refusing to overwrite {run}; select a new output root')
    os.environ['MESHPAY_ROUTER_TRACE_GZIP']='1'
    result=execute_case(spec,args.seed,args.output_root,baseline,wifi_mode='ax5',retain_router_traces=True)
    print(json.dumps(result,indent=2))
    from meshpay.analysis.radio.run_validation import write_assessment
    report=write_assessment(run,run,fresh=False)
    print(json.dumps(report,indent=2))
    if not report['run_valid']:
        raise SystemExit('Mobile evidence gate failed: '+', '.join(report['failed_checks'])+'; diagnostic artifacts preserved')


if __name__=='__main__': main()
