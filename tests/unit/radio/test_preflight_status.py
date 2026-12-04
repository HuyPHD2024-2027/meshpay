from __future__ import annotations
from meshpay.paths import ROOT

import json
from pathlib import Path
import pytest
from meshpay.experiments.radio.calibration import case_result, record_case, suite_result


def saved_workers(tmp_path,contenders=3,completed=10,offered=10):
    run=tmp_path/'run';run.mkdir()
    for i in range(contenders):
        (run/f'sta{i+2}.json').write_text(json.dumps(dict(offered=offered,completed=completed,failed=0,queue_remaining=0)))
    return run


def test_shared_frames_do_not_turn_completed_transport_into_failure(tmp_path):
    run=saved_workers(tmp_path)
    case=dict(contenders=3,rate=100,duration=10,seed=101,phase='three-contender')
    report=dict(exact_exchanges=0,coverage=0,exclusions={'shared_piggyback_ack':30})
    rows=[]
    result=record_case(tmp_path,rows,case,run,report)
    assert result['completed']==result['offered']==30
    assert result['transport_status']=='PASS'
    assert result['exact_sample_status']=='UNAVAILABLE'
    suite=suite_result(rows)
    assert suite['status']=='PASS'
    assert suite['prediction_validation_status']=='PARTIAL'
    assert suite['no_exact_sample_cases']==[str(run)]
    assert json.loads((tmp_path/'progress.json').read_text())[0]['exclusions']==report['exclusions']


def test_isolated_calibration_still_requires_exact_samples(tmp_path):
    run=saved_workers(tmp_path,contenders=1)
    with pytest.raises(RuntimeError,match='isolated calibration'):
        record_case(tmp_path,[],dict(contenders=1,phase='two-node'),run,dict(exact_exchanges=0,coverage=0))


def test_no_transport_completion_still_stops_preflight(tmp_path):
    run=saved_workers(tmp_path,completed=0)
    with pytest.raises(RuntimeError,match='no completed exchanges'):
        record_case(tmp_path,[],dict(contenders=3,phase='three-contender'),run,dict(exact_exchanges=0,coverage=0))


def test_partially_completed_transport_cannot_produce_a_pass(tmp_path):
    run=saved_workers(tmp_path,completed=9)
    row=case_result(dict(contenders=3,phase='three-contender'),run,dict(exact_exchanges=3,coverage=.1))
    assert row['transport_status']=='INCOMPLETE'
    assert suite_result([row])['status']=='INCOMPLETE'
    assert suite_result([])['status']=='INCOMPLETE'


def test_resume_preserves_matching_complete_artifacts(tmp_path,monkeypatch):
    from meshpay.experiments.radio.calibration import completed_report
    run=tmp_path/'saved';run.mkdir()
    manifest={'schema_version':2,'traffic':{'seed':101,'rate':100}}
    report={'schema_version':2,'exact_exchanges':0,'coverage':0}
    (run/'config.json').write_text(json.dumps(manifest))
    (run/'attribution.json').write_text(json.dumps(report))
    (run/'radio_v2.jsonl.gz').write_bytes(b'preserved-native-trace')
    (run/'radio_sidecars').mkdir()
    (run/'radio_sidecars/session.gz').write_bytes(b'preserved-sidecar')
    before={str(p.relative_to(run)):p.read_bytes() for p in run.rglob('*') if p.is_file()}
    assert completed_report(run,manifest)==report
    with pytest.raises(RuntimeError,match='configuration mismatch'):
        completed_report(run,dict(manifest,traffic={'seed':102,'rate':100}))
    assert before=={str(p.relative_to(run)):p.read_bytes() for p in run.rglob('*') if p.is_file()}
    (run/'attribution.json').unlink()
    from meshpay.experiments.radio import calibration as run_preflight
    monkeypatch.setattr(run_preflight,'analyze_case',lambda path:report)
    assert completed_report(run,manifest)==report
    assert (run/'radio_v2.jsonl.gz').read_bytes()==b'preserved-native-trace'
    (run/'radio_v2.jsonl.gz').unlink()
    with pytest.raises(RuntimeError,match='incomplete run'):
        completed_report(run,manifest)


def test_owned_capture_stops_before_interface_teardown():
    from meshpay.experiments.radio.calibration import close_capture_and_network
    events=[]
    class Process:
        def poll(self):return None
        def terminate(self):events.append('signal')
        def wait(self,timeout):events.append('drain');return 0
    class Net:
        def stop(self):events.append('teardown')
    close_capture_and_network(Process(),Net())
    assert events==['signal','drain','teardown']


def test_capture_shutdown_failure_still_cleans_network():
    from meshpay.experiments.radio.calibration import close_capture_and_network
    events=[]
    class Process:
        def poll(self):return 1
        def wait(self,timeout):return 1
    class Net:
        def stop(self):events.append('teardown')
    with pytest.raises(RuntimeError,match='exited with status'):
        close_capture_and_network(Process(),Net())
    assert events==['teardown']


def test_pending_native_trace_is_censored_without_inventing_exact_samples(tmp_path):
    import gzip
    from meshpay.experiments.radio.calibration import analyze_case
    from meshpay.analysis.radio.attribution import reconstruct,PendingFramesAtShutdown
    run=tmp_path/'pending';run.mkdir();(run/'radio_sidecars').mkdir()
    native=[dict(event='header',clock='CLOCK_MONOTONIC',ndbps=1170),dict(event='end',pending=True)]
    side=[dict(event='session_open',session_id='s'),dict(event='message',direction='send',exchange_id='e'),
        dict(event='exchange_complete',direction='receive',exchange_id='e'),dict(event='session_close',session_id='s')]
    for path,rows in ((run/'radio_v2.jsonl.gz',native),(run/'radio_sidecars/session.gz',side)):
        with gzip.open(path,'wt') as stream:
            stream.write(''.join(json.dumps(dict(r,schema_version=2))+'\n' for r in rows))
    with pytest.raises(PendingFramesAtShutdown):reconstruct(native,side)
    report=analyze_case(run)
    assert report['trace_status']=='CENSORED_PENDING_AT_SHUTDOWN'
    assert report['protocol_completed_exchanges']==1 and report['exact_exchanges']==0
    assert report['exchanges']==[] and report['mac_drop_probability'] is None
    assert report['exclusions']['exchange_censored_trace']==1
    native[-1]={'event':'other'}
    with gzip.open(run/'radio_v2.jsonl.gz','wt') as stream:
        stream.write(''.join(json.dumps(dict(r,schema_version=2))+'\n' for r in native))
    with pytest.raises(ValueError,match='missing native trace end'):analyze_case(run)
