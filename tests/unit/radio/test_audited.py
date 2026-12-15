from meshpay.paths import ROOT
import json
import subprocess
import sys
from pathlib import Path
import pytest
from meshpay.models.radio.audited import attempt,psdu_member,payload_psdu,ppdu_us,saturated
from meshpay.experiments.radio.calibration import matrix
ROOT=Path(ROOT)

def test_padding_boundaries_and_symbol_arithmetic():
    for size in range(4000):
        padded=psdu_member(size)
        assert padded%4==0 and 8<=padded-size<=11
    assert payload_psdu(408)==504
    assert payload_psdu(2720)==2912
    assert ppdu_us(502)==pytest.approx(106.4)
    assert ppdu_us(502,mcs=0)>ppdu_us(502,mcs=7)
    assert attempt(502)['mean_service_us']==pytest.approx(255.9)
    assert attempt(502,success=False)['response_or_timeout_us']==75
    assert attempt(502,success=False)['response_rf_us']==0

def test_bianchi_slot_accounting_and_finite_retry_correction():
    isolated=saturated(1,502)
    assert isolated['network_us_per_success']==pytest.approx(attempt(502)['mean_service_us'])
    for n,p in ((2,.10462063228),(3,.17805820847)):
        row=saturated(n,502)
        assert row['conditional_collision_probability']==pytest.approx(p)
        assert row['idle_probability']+row['success_probability']+row['collision_slot_probability']==pytest.approx(1)
        assert row['finite_drop_probability']==pytest.approx(p**7)
        assert row['tagged_station_us_per_success']==pytest.approx(n*row['network_us_per_success'])

def test_matrix_has_exactly_three_nodes_and_all_isolated_seeds():
    cases=matrix([101,102,103,104,105],[20],10,60)
    assert {c['seed'] for c in cases if c['phase']=='two-node'}==set(range(101,106))
    assert all(c['contenders']==2 for c in cases if c['phase'].startswith('three-node'))
    assert any(c['mode']=='backlog' for c in cases)
    assert any(c['distance_m']==25 for c in cases)

def test_base_dry_run_matches_approved_configuration():
    cfg=json.loads(subprocess.check_output([sys.executable,str(ROOT/'meshpay/experiments/radio/base.py'),'--dry-run'],text=True))
    assert (cfg['clients'],cfg['authorities'],cfg['duration'],cfg['settle_time'],cfg['payment_rate'])==(20,8,540,60,2)
    assert cfg['wifi_mode']=='ax5' and cfg['medium']=='adhoc' and cfg['channel']==36
    assert cfg['routing']=='epidemic' and cfg['seed']==101
    assert cfg['min_velocity']==3 and cfg['max_velocity']==5

def test_provenance_detects_source_drift(tmp_path):
    from meshpay.experiments.common.provenance import fingerprint
    source=tmp_path/'native';(source/'wmediumd').mkdir(parents=True)
    code=source/'wmediumd/per.c';code.write_text('configured MCS approximation\n')
    first=fingerprint(source)
    code.write_text('changed implementation\n')
    assert fingerprint(source)!=first

def test_measured_export_pipeline_uses_instrumented_sources(tmp_path):
    """Artificial trace fixture exercises exporters; never a scientific result."""
    import gzip
    import importlib.util
    module_spec=importlib.util.spec_from_file_location('trace_fixture',ROOT/'tests/integration/radio/test_radio_exchange.py')
    module=importlib.util.module_from_spec(module_spec);module_spec.loader.exec_module(module)
    native,side=module.fixture()
    for r in native:
        if r['event']=='attempt':
            r.update(cw=15,response_rf_ns=32000,response_ns=48000,interference_noise_ratio=0.)
    for r in list(native):
        if r['event']=='attempt':native.append(dict(event='enqueue',frame_id=r['frame_id'],enqueue_ns=r['enqueue_ns']))
    for r in side:r.update(session_id='s',monotonic_ns=250000)
    side[0].update(message_type='summary',connection_id='c')
    side.extend([dict(event='session_open',session_id='s',connection_id='c',local=['a',1],peer=['b',2],initiator=True,monotonic_ns=0),
        dict(event='connect_timing',session_id='s',begin_ns=0,end_ns=100000),
        dict(event='message',direction='receive',message_type='exchange_ack',exchange_id='e',session_id='s',monotonic_ns=314000,begin=0,end=10),
        dict(event='session_close',session_id='s')])
    run=tmp_path/'mobile';run.mkdir();(run/'radio_sidecars').mkdir();(run/'traces').mkdir()
    for path,rows in ((run/'radio_v2.jsonl.gz',native),(run/'radio_sidecars/s.gz',side)):
        with gzip.open(path,'wt') as f:
            for row in rows:f.write(json.dumps(dict(row,schema_version=2))+'\n')
    def save(name,data): (run/name).write_text(json.dumps(data))
    save('requested_config.json',dict(clients=20,authorities=8,seed=101,duration=540.,settle_time=60.))
    save('radio_provenance.json',dict(revision='ax5-audit-r3',clock_anchor=dict(wall_ns=1000_000_000_000,monotonic_ns=0)))
    save('radio_run_validity.json',dict(run_valid=True))
    save('btvn_metrics.json',dict(n_created=1,n_to_deliveries=1,n_certified_60s=1,n_accepted=1))
    save('benchmark.json',dict(timing=dict(traffic_started_at=1000.,settle_started_at=1540.)))
    lifecycle=[dict(event='radio_exchange_started',attempt_id='a',started_ns=0),dict(event='radio_exchange_finished',attempt_id='a',started_ns=0,success=True,phase='ack_recv')]
    (run/'traces/router-test.jsonl').write_text(''.join(json.dumps(dict(r,schema_version=1))+'\n' for r in lifecycle))
    pre=tmp_path/'preflight';pre.mkdir()
    (pre/'preflight_summary.json').write_text(json.dumps(dict(cases=[dict(phase=phase,run=str(run)) for phase in ('two-node','three-node-low')])))
    out=tmp_path/'export'
    subprocess.run([sys.executable,str(ROOT/'meshpay/analysis/reporting/radio.py'),'--run',str(run),'--preflight',str(pre),'--output',str(out)],check=True)
    assert len(list(out.glob('0*.png')))==6
    assert not list(out.glob('*.pdf')), 'New research figures must be PNG only'
    table=json.loads((out/'06_frame_attempts.json').read_text())
    assert next(r['value'] for r in table if r['metric']=='Logical frame attempts')==3
    assert next(r['value'] for r in table if r['metric']=='Unfinished frames')==0
    assert json.loads((out/'status.json').read_text())['status']=='MEASURED'

def test_mobile_gate_requires_all_heldout_seeds_and_accuracy():
    from meshpay.experiments.radio.base import preflight_gate
    report=dict(revision='ax5-audit-r3',source_fingerprint='fresh',timing_calibration_status='PASS',sample_role='heldout',
        primary_calibration_groups=[dict(phase=phase,seed=seed,exact=100,status='PASS',relative_mean_error=.01) for phase in ('two-node','three-node-low') for seed in range(101,106)])
    assert preflight_gate(report,'fresh')
    assert not preflight_gate(report,'stale')
    report['primary_calibration_groups'][0]['exact']=99
    assert not preflight_gate(report,'fresh')
    report['primary_calibration_groups'][0].update(exact=100,relative_mean_error=.051)
    assert not preflight_gate(report,'fresh')
    report['primary_calibration_groups'][0]['relative_mean_error']=.01
    report['primary_calibration_groups'].pop()
    assert not preflight_gate(report,'fresh')

def test_radio_base_cleanup_preserves_raw_payment_reports(tmp_path,monkeypatch):
    from meshpay.experiments.liveness import suite
    from meshpay.experiments.radio.specification import SPEC
    from dataclasses import replace
    (tmp_path/'radio_provenance.json').write_text('{}')
    observed=[]
    monkeypatch.setattr(suite,'cleanup_completed_run',lambda run_dir,**kwargs:observed.append(kwargs))
    suite._cleanup_btvn_run(tmp_path,replace(SPEC,campaign='radio-v2',clients=20),retain_router_traces=True)
    for name in ('benchmark.json','benchmark.csv','payment.log'):
        assert name in observed[0]['required'] and name not in observed[0]['disposable']
    assert 'traces/router-sta1.jsonl' in observed[0]['diagnostics']

def test_radio_generation_keeps_full_window_before_settlement(monkeypatch):
    from examples import meshpay_benchmark as benchmark
    from types import SimpleNamespace
    waits=[]
    monkeypatch.setattr(benchmark,'time',SimpleNamespace(time=lambda:539.5,sleep=waits.append))
    benchmark._finish_radio_generation_window(SimpleNamespace(radio_model_version=2),540)
    assert waits==[.5]
    benchmark._finish_radio_generation_window(SimpleNamespace(radio_model_version=1),540)
    benchmark._finish_radio_generation_window(SimpleNamespace(radio_model_version=2),539)
    assert waits==[.5]
