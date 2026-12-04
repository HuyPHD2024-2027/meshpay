"""Read-only catalog of raw run evidence. Recorded PASS is not scientific validity."""
from __future__ import annotations
from datetime import datetime, timezone
import json
from pathlib import Path

def load(path):
    try:return json.loads(path.read_text())
    except (OSError,ValueError):return None

def index_runs(root,output):
    root=Path(root);rows=[]
    for path in sorted(root.rglob('btvn_run_status.json')):
        run=path.parent;status=load(path) or {};cfg=load(run/'benchmark_config.json') or {};metrics=load(run/'btvn_metrics.json') or {}
        validity=load(run/'radio_run_validity.json');provenance=load(run/'radio_provenance.json') or {}
        rows.append(dict(run_id=str(run.relative_to(root)),kind='payment',recorded_status=status.get('status','UNKNOWN'),
            scientific_validity=validity.get('run_valid') if validity else None,
            clients=cfg.get('clients'),authorities=cfg.get('authorities'),seed=cfg.get('seed'),routing=cfg.get('routing'),
            offered_tps=cfg.get('payment_rate'),radio_revision=provenance.get('revision','legacy-unspecified'),
            created=metrics.get('n_created'),confirmed_by_end=metrics.get('n_confirmed'),confirmed_60s=metrics.get('n_certified_60s'),accepted=metrics.get('n_accepted'),
            has_payment_trace=any((run/name).is_file() for name in ('payment.log','traces/payments.jsonl','traces/payments.jsonl.gz')),
            provenance=str(run/'radio_provenance.json') if provenance else None))
    for path in sorted(root.rglob('attribution.json')):
        run=path.parent;cfg=load(run/'config.json') or {};report=load(path) or {};provenance=load(run/'radio_provenance.json') or {}
        if 'traffic' not in cfg:continue
        rows.append(dict(run_id=str(run.relative_to(root)),kind='radio_calibration',
            recorded_status=report.get('trace_status','UNKNOWN'),scientific_validity=None,
            seed=cfg['traffic'].get('seed'),phase=cfg['traffic'].get('phase'),exact_exchanges=report.get('exact_exchanges'),
            coverage=report.get('coverage'),radio_revision=provenance.get('revision','legacy-unspecified')))
    result=dict(schema_version=1,generated_at=datetime.now(timezone.utc).isoformat(),raw_root=str(root.resolve()),
        note='Read-only inventory. Recorded process status and scientific validity are distinct; missing validity remains null.',runs=rows)
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,indent=2)+'\n')
    print(f'Indexed {len(rows)} runs in {output}; raw artifacts unchanged')
    return result
