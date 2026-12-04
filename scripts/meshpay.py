#!/usr/bin/env python3
"""One public entrypoint for MeshPay research workflows."""
from __future__ import annotations
import argparse
import importlib
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ['PYTHONPATH']=str(ROOT)+(os.pathsep+os.environ['PYTHONPATH'] if os.environ.get('PYTHONPATH') else '')

RUNNERS={
 'radio-base':'experiments.radio.workflow','radio-approved':'experiments.radio.workflow',
 'radio-mobile':'experiments.radio.base','radio-calibration':'experiments.radio.calibration',
 'liveness':'experiments.liveness.suite','load-stress':'experiments.liveness.load',
 'scaling-replicates':'experiments.liveness.replicates','legacy-radio':'experiments.radio.legacy',
 'scale-diagnostics':'experiments.liveness.diagnostics'}
ANALYZERS={
 'radio-run':'analysis.radio.run_validation','radio-audit':'analysis.radio.audit','radio':'analysis.radio.validation','radio-compare':'analysis.radio.comparison',
 'radio-references':'analysis.radio.references','radio-figures':'analysis.reporting.radio',
 'paper-scaling':'analysis.payments.campaign','paper-stress':'analysis.payments.liveness',
 'liveness-figures':'analysis.reporting.liveness','stress-figures':'analysis.reporting.stress',
 'scaling-figures':'analysis.reporting.scaling','network-figures':'analysis.network.campaign',
 'legacy-radio-figures':'analysis.reporting.legacy_radio','report-slides':'analysis.reporting.report_slides'}

def call(module,args):
    sys.argv=[module,*args]
    result=importlib.import_module(module).main()
    return result if isinstance(result,int) else 0

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    commands.add_parser('studies',help='List configured studies and evidence status')
    check=commands.add_parser('check',help='Run tests; native builds remain rootless')
    check.add_argument('group',choices=['all','radio'],nargs='?',default='all');check.add_argument('--native',action='store_true')
    for name,choices in (('run',RUNNERS),('analyze',ANALYZERS)):
        sub=commands.add_parser(name);sub.add_argument('study',choices=sorted(choices));sub.add_argument('arguments',nargs=argparse.REMAINDER)
    publish=commands.add_parser('publish',help='Validate asset provenance and compile the selected publication')
    publish.add_argument('target',choices=['paper-2026','report-slides','wifi6-slides']);publish.add_argument('--check-only',action='store_true')
    restore=commands.add_parser('restore-assets',help='Restore historical publication assets from Git with SHA-256 verification')
    restore.add_argument('target',choices=['all','paper-2026','report-slides','wifi6-slides'],nargs='?',default='all')
    compact=commands.add_parser('compact-failed',help='Losslessly compress verified router logs from a failed run')
    compact.add_argument('run',type=Path)
    index=commands.add_parser('index',help='Index recorded runs without modifying raw evidence')
    index.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.command=='studies':
        for path in sorted((ROOT/'experiments/studies').glob('*.json')):
            study=json.loads(path.read_text())
            if 'study_id' in study:print(f"{study['study_id']}: {study['description']} [{study['evidence_status']}]")
        return 0
    if args.command=='check':
        from experiments.common.checks import check
        check(args.group,args.native);return 0
    if args.command in ('run','analyze'):return call((RUNNERS if args.command=='run' else ANALYZERS)[args.study],args.arguments)
    if args.command=='publish':
        from analysis.reporting.publication import publish
        publish(args.target,compile_pdf=not args.check_only);return 0
    if args.command=='restore-assets':
        from analysis.reporting.publication import restore_assets
        print(f'{restore_assets(args.target)} historical assets restored');return 0
    if args.command=='compact-failed':
        from experiments.common.storage import compact_failed_router_traces
        print(f'{compact_failed_router_traces(args.run)} bytes reclaimed');return 0
    if args.command=='index':
        from experiments.common.catalog import index_runs
        index_runs(ROOT/'results',args.output);return 0

if __name__=='__main__':raise SystemExit(main())
