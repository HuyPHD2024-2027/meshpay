#!/usr/bin/env python3
"""Compare a frozen prediction with independent seed-level means.

Manifest rows: group, seed, prediction_input, analysis_dir (analyze.py output).
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import sys

from experiments.paths import ROOT
from analysis.radio.validation import summarize
from analysis.radio.model import predict as predict_unsaturated
from analysis.radio.mean_backoff import predict as predict_mean_backoff


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    groups=defaultdict(list);seeds=set();fingerprints={}
    for row in json.loads(args.manifest.read_text()):
        key=(row['group'],row['seed'])
        if key in seeds:parser.error('duplicate seed within group')
        seeds.add(key)
        spec_path=Path(row['prediction_input'])
        spec=json.loads(spec_path.read_text())
        if row['seed'] in spec.get('calibration_seeds',[]):parser.error('fitting/validation seed overlap')
        summary=json.loads((Path(row['analysis_dir'])/'summary.json').read_text())
        model=summary.get('prediction_model','unsaturated')
        if model not in ('mean-backoff','unsaturated'): parser.error('unknown prediction model')
        fingerprint=hashlib.sha256(spec_path.read_bytes()+model.encode()).hexdigest()
        if row['group'] in fingerprints and fingerprints[row['group']]!=fingerprint:
            parser.error('each group must use a single frozen prediction input')
        fingerprints[row['group']]=fingerprint
        predictions=(predict_mean_backoff if model=='mean-backoff' else predict_unsaturated)(spec)
        if not predictions['converged'] or len(predictions['exchanges'])!=1:parser.error('one converged exchange class required per group')
        if summary['seed']!=row['seed']:parser.error('measurement seed mismatch')
        measured=summary['summaries']['service_us']
        if measured.get('n',0)==0:parser.error('run has no exact samples')
        groups[row['group']].append(dict(measured=measured['mean'],
            predicted=predictions['exchanges'][0]['mean_completed_service_us'],
            coverage=summary['coverage'],drop=summary['mac_drop_probability']))
    if not groups or any(len(runs)<5 for runs in groups.values()):
        parser.error('final comparison requires five independent seeds per group')
    args.output.mkdir(parents=True,exist_ok=False)
    rows=[]
    for group,runs in groups.items():
        stats=summarize([r['measured'] for r in runs])
        expected=runs[0]['predicted']
        rows.append(dict(group=group,seeds=len(runs),measured_mean_us=stats['mean'],
            ci_low_us=stats['mean_ci95'][0],ci_high_us=stats['mean_ci95'][1],predicted_mean_us=expected,
            relative_error=expected/stats['mean']-1 if expected is not None else None,
            mean_coverage=sum(r['coverage'] for r in runs)/len(runs),
            mean_mac_drop_probability=sum(r['drop'] for r in runs)/len(runs),
            prediction_sha256=fingerprints[group]))
    with (args.output/'comparison.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(max(5,len(rows)*1.5),3.5))
    for i,r in enumerate(rows):
        mean=r['measured_mean_us']
        ax.errorbar([i-.08],[mean],yerr=[[mean-r['ci_low_us']],[r['ci_high_us']-mean]],fmt='o',color='#16638c',label='Measured (CI across seeds)' if i==0 else None)
        if r['predicted_mean_us'] is not None:ax.scatter([i+.08],[r['predicted_mean_us']],marker='x',color='#bc3b2a',label='Predicted' if i==0 else None)
    ax.set_xticks(range(len(rows)),[r['group'] for r in rows]);ax.set_ylabel('Mean modeled service S (µs)');ax.legend()
    fig.tight_layout();fig.savefig(args.output/'prediction_errors.png',dpi=200);fig.savefig(args.output/'prediction_errors.pdf');plt.close(fig)


if __name__=='__main__':main()
