#!/usr/bin/env python3
"""Export exact samples; compare held-out measurements to frozen predictions."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import random
import statistics
import sys

from meshpay.paths import ROOT
from meshpay.analysis.radio.attribution import records, reconstruct
from meshpay.models.radio.model import predict as predict_unsaturated
from meshpay.models.radio.mean_backoff import predict as predict_mean_backoff


def summarize(values: list[float]) -> dict:
    if not values: return {'n':0}
    values=sorted(values)
    rng=random.Random(137)
    means=sorted(statistics.mean(rng.choices(values,k=len(values))) for _ in range(1000))
    return dict(n=len(values),mean=statistics.mean(values),p50=statistics.median(values),
        p95=values[min(len(values)-1,int(.95*len(values)))],
        mean_ci95=[means[25],means[974]],ci_unit='exchange; use replicate means for final inference')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model',choices=['mean-backoff','unsaturated'],default='mean-backoff')
    parser.add_argument('--prediction-input',type=Path,required=True)
    parser.add_argument('--trace',type=Path)
    parser.add_argument('--sidecars',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--seed',type=int)
    parser.add_argument('--reserved-seeds',type=int,nargs='+',default=[101,102,103,104,105])
    args=parser.parse_args()
    spec=json.loads(args.prediction_input.read_text())
    if set(spec.get('calibration_seeds',[])) & set(args.reserved_seeds):
        parser.error('calibration and reserved validation seeds overlap')
    prediction=(predict_mean_backoff if args.model=='mean-backoff' else predict_unsaturated)(spec)
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/'prediction_input.json').write_text(json.dumps(spec,indent=2)+'\n')
    (args.output/'prediction.json').write_text(json.dumps(prediction,indent=2)+'\n')
    if not args.trace: return
    if args.seed not in args.reserved_seeds or not args.sidecars:
        parser.error('measurement comparison requires a reserved seed and sidecars')
    report=reconstruct(list(records([args.trace])),list(records(sorted(args.sidecars.glob('*.jsonl.gz')))))
    fields=['exchange_id','service_us','span_us','host_delay_us','rf_us','data_rf_us','waiting_us','frames','attempts','mac_dropped_frames']
    with (args.output/'exchanges.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(report.pop('exchanges'))
    with (args.output/'exchanges.csv').open() as stream: samples=list(csv.DictReader(stream))
    report['summaries']={key:summarize([float(x[key]) for x in samples]) for key in ('service_us','span_us','host_delay_us','rf_us')}
    # A heterogeneous campaign needs per-class predictions/measurements; refuse
    # an invalid comparison against an arbitrary first predicted exchange.
    if len(prediction['exchanges'])==1 and samples:
        expected=prediction['exchanges'][0]['mean_completed_service_us']
        measured=report['summaries']['service_us']['mean']
        report['mean_error_us']=expected-measured if expected is not None else None
        report['relative_error']=expected/measured-1 if expected is not None and measured else None
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        lo,hi=report['summaries']['service_us']['mean_ci95']
        fig,ax=plt.subplots(figsize=(5,3))
        ax.errorbar([0],[measured],yerr=[[measured-lo],[hi-measured]],fmt='o',label='Measured exact samples (95% bootstrap CI)')
        if expected is not None: ax.scatter([1],[expected],marker='x',label='Mean-backoff formula' if args.model=='mean-backoff' else 'Unsaturated model prediction')
        ax.set_xticks([0,1],['Measured','Predicted']);ax.set_ylabel('Mean modeled service S (µs)')
        ax.legend(fontsize=7);fig.tight_layout();fig.savefig(args.output/'prediction_vs_measurement.png',dpi=180);plt.close(fig)
    report['seed']=args.seed
    report['prediction_model']=args.model
    (args.output/'summary.json').write_text(json.dumps(report,indent=2)+'\n')


if __name__=='__main__': main()
