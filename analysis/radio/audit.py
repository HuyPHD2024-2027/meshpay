#!/usr/bin/env python3
"""Audit the original mean-backoff formula against matching radio service.

Uses observed PSDU sizes/aggregation/retry sequence, not observed backoff or
service duration, for the mean formula. This is a sequence-conditioned timing
audit, not an independent forecast of TCP packetization or exchange span.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import statistics
import random
import sys

from experiments.paths import ROOT
from analysis.radio.attribution import records,reconstruct
from analysis.radio.mean_backoff import attempt_us


def audit(run: Path) -> tuple[list[dict],dict]:
    attempts=list(records([run/'radio_v2.jsonl.gz']))
    header=next(r for r in attempts if r['event']=='header')
    report=reconstruct(attempts,list(records(sorted((run/'radio_sidecars').glob('*.gz')))),include_attempts=True)
    rows=[]
    for exchange in report.pop('exchanges'):
        plan=exchange.pop('modeled_attempts')
        if any(not a['he_su'] for a in plan):
            raise ValueError('primary mean-backoff comparison requires HE-SU transmissions')
        expected=sum(attempt_us(a['psdu_bytes'],cw=a['cw'],ndbps=header['ndbps'],response_us=a['response_us']) for a in plan)
        realized=sum(attempt_us(a['psdu_bytes'],cw=a['cw'],ndbps=header['ndbps'],response_us=a['response_us'],backoff_slots=a['backoff_slots']) for a in plan)
        gaps=[max(0,(b['start_ns']-a['completion_ns'])/1000) for a,b in zip(plan,plan[1:])]
        formula_rf=sum(52+13.6*math.ceil((22+8*a['psdu_bytes'])/header['ndbps'])+
            (32 if a['success'] and a['response_us'] else 0) for a in plan)
        rows.append(dict(**exchange,formula_rf_us=formula_rf,formula_mean_backoff_us=expected,
            formula_realized_backoff_us=realized,
            formula_minus_service_us=expected-exchange['service_us'],
            realized_reconstruction_error_us=realized-exchange['service_us'],
            max_inter_attempt_gap_us=max(gaps,default=0),
            retransmission_attempts=sum(a['stage']>0 for a in plan)))
    if not rows: raise ValueError('no exact samples to compare')
    observed=statistics.mean(r['service_us'] for r in rows)
    expected=statistics.mean(r['formula_mean_backoff_us'] for r in rows)
    rng=random.Random(101)
    boot=[]
    for _ in range(2000):
        sample=rng.choices(rows,k=len(rows))
        boot.append(sum(r['formula_mean_backoff_us'] for r in sample)/sum(r['service_us'] for r in sample)-1)
    boot.sort()
    report.update(relative_mean_error_ci95=[boot[49],boot[1949]],
        ci_method='paired exchange bootstrap, 2000 draws; within-run correlation can narrow this CI',
        calibration_status='PASS' if len(rows)>=100 and abs(expected/observed-1)<=.05 and max(abs(r['realized_reconstruction_error_us']) for r in rows)<=.001 else 'FAIL',
        sample_count=len(rows),formula='sum_g[34 + 9*CW_g/2 + 52 + 13.6*ceil((22+8*PSDU_g)/Ndbps) + response_g]',
        comparison_kind='observed-sequence-conditioned timing audit; not an independent traffic prediction',
        mean_formula_us=expected,mean_radio_service_us=observed,
        relative_mean_error=expected/observed-1,
        mean_elapsed_span_us=statistics.mean(r['span_us'] for r in rows),
        max_realized_reconstruction_error_us=max(abs(r['realized_reconstruction_error_us']) for r in rows),
        mean_transmission_attempts=statistics.mean(r['attempts'] for r in rows),
        retransmission_attempts=sum(r['retransmission_attempts'] for r in rows))
    prediction=run/'frozen_prediction.json'
    if prediction.exists():
        import hashlib
        from analysis.radio.mean_backoff import predict
        spec=json.loads(prediction.read_text())
        predicted=predict(spec)['exchanges'][0]['mean_completed_service_us']
        report['independent_prediction']=dict(scope=spec['scope'],mean_service_us=predicted,
            relative_mean_error=predicted/observed-1,prediction_sha256=hashlib.sha256(prediction.read_bytes()).hexdigest(),
            status='EVALUATED' if 'two-node' in run.name else 'OUTSIDE_ISOLATED_SCOPE')
    return rows,report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    rows,summary=audit(args.run)
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    with (args.output/'exchanges.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    lines=['# Average-backoff formula versus radio service','',
        'This audit conditions on observed frame sizes, aggregation and retry stages. It does not fit backoff or predict TCP packetization.','',
        '| Quantity | Mean (ms) |','|---|---:|',
        f"| Original formula, average backoff | {summary['mean_formula_us']/1000:.4f} |",
        f"| Emulated radio service S | {summary['mean_radio_service_us']/1000:.4f} |",
        f"| Elapsed exchange span R | {summary['mean_elapsed_span_us']/1000:.4f} |",'',
        f"Samples: {len(rows)}; relative mean error: {100*summary['relative_mean_error']:.2f}%; "
        f"mean radio attempts: {summary['mean_transmission_attempts']:.2f}; retry attempts: {summary['retransmission_attempts']}.",'',
        'A small sample can differ from the analytical mean because the emulator draws integer backoff slots. More isolated exchanges improve precision.','',
        'The four-TXOP 1.214 ms example requires those four declared PSDUs and no additional TCP ACKs or retries. Elapsed span also includes transport/processing gaps.']
    (args.output/'comparison.md').write_text('\n'.join(lines)+'\n')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(1,2,figsize=(10,3.8))
    x=list(range(1,len(rows)+1))
    axes[0].plot(x,[r['formula_mean_backoff_us']/1000 for r in rows],'o-',label='Original formula: mean backoff')
    axes[0].plot(x,[r['service_us']/1000 for r in rows],'s--',label='Emulated radio service S')
    axes[0].set_ylabel('Radio service (ms)');axes[0].set_xlabel('Exchange');axes[0].legend(fontsize=8)
    axes[1].plot(x,[r['span_us']/1000 for r in rows],'o-',label='Elapsed span R')
    axes[1].plot(x,[r['service_us']/1000 for r in rows],'s--',label='Radio service S')
    axes[1].set_ylabel('Time (ms)');axes[1].set_xlabel('Exchange');axes[1].legend(fontsize=8)
    fig.suptitle('Observed-sequence timing audit; no fitted timing coefficients',fontsize=11)
    fig.tight_layout();fig.savefig(args.output/'mean_backoff_comparison.png',dpi=180);fig.savefig(args.output/'mean_backoff_comparison.pdf');plt.close(fig)
    print(json.dumps(summary,indent=2))


if __name__=='__main__':main()
