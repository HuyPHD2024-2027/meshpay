from __future__ import annotations
from meshpay.paths import ROOT

import copy
import gzip
import json
import socket
import subprocess
from pathlib import Path

import pytest
from meshpay.models.radio.model import predict
from meshpay.analysis.radio.attribution import reconstruct
from meshpay.telemetry.radio_trace import makefiles

ROOT=Path(ROOT)


def specification(rate=1):
    return dict(schema_version=2,phy={},per_curve=[[-10,1],[10,0],[60,0]],
        powers_dbm={'a':{'a':0,'b':-40},'b':{'a':-40,'b':0}},
        aggregation=dict(mss_bytes=1448,segment_overhead_bytes=94,max_frames=16,tcp_ack_every=2),
        exchanges=[dict(name='reference',arrival_rate=rate,messages=[dict(src='a',dst='b',bytes=1000)])])


def test_prediction_load_and_input_validation():
    low=predict(specification(.1)); high=predict(specification(1000))
    assert low['converged'] and high['converged']
    assert high['links'][0]['failure_probability']>low['links'][0]['failure_probability']
    assert low['exchanges'][0]['mean_completed_service_us']>0
    spec=specification();spec['exchanges'][0]['arrival_rate']=-1
    with pytest.raises(ValueError):predict(spec)


def test_native_kernel(tmp_path):
    binary=tmp_path/'kernel'
    subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Wno-unused-parameter',
        '-I',str(ROOT/'meshpay/network/wifi6/native'),str(ROOT/'tests/integration/native/contention_test.c'),'-lm','-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True,timeout=10)


def test_sidecar_session(tmp_path,monkeypatch):
    monkeypatch.setenv('MESHPAY_RADIO_SIDECAR_DIR',str(tmp_path))
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen()
    client=socket.create_connection(listener.getsockname());server,_=listener.accept()
    cr,cw=makefiles(client,'client',initiator=True);sr,sw=makefiles(server,'server',initiator=False)
    for proxy,direction,msg in [(cw,'send',{'type':'summary'}),(sr,'receive',{'type':'summary'}),
        (sw,'send',{'type':'exchange_ack'}),(cr,'receive',{'type':'exchange_ack'})]:
        proxy.radio_session.message(direction,msg,20)
    for x in (cr,cw,sr,sw,client,server,listener):x.close()
    rows=[json.loads(line) for p in tmp_path.glob('*.gz') for line in gzip.open(p,'rt')]
    messages=[x for x in rows if x['event']=='message']
    assert len({x['exchange_id'] for x in messages})==1
    assert all(x['begin']==0 and x['end']==20 for x in messages)


def fixture():
    header=dict(schema_version=2,event='header',clock='CLOCK_MONOTONIC',ndbps=1170)
    tcp=dict(src='a',dst='b',sport=1,dport=2,seq=100,ack=0,flags=2,payload_bytes=0)
    def attempt(fid,tcp,start):
        return dict(event='attempt',frame_id=fid,aggregate_id=fid,enqueue_ns=start,stage=0,backoff_slots=0,
            start_ns=start,rf_end_ns=start+65600,completion_ns=start+113600,
            service_ns=147600,rf_ns=65600,psdu_bytes=100,success=True,tcp=tcp)
    frames=[header,attempt(1,tcp,0),dict(event='delivery',frame_id=1,completion_ns=113600,actual_delivery_ns=114000,success=True),
        attempt(2,dict(tcp,seq=101,ack=201,flags=16,payload_bytes=10),200000),
        dict(event='delivery',frame_id=2,completion_ns=313600,actual_delivery_ns=314000,success=True),dict(event='end',pending=False)]
    reverse=attempt(99,dict(src='b',dst='a',sport=2,dport=1,seq=200,ack=101,flags=18,payload_bytes=0),0)
    frames.insert(-1,reverse)
    frames.insert(-1,dict(event='delivery',frame_id=99,completion_ns=113600,actual_delivery_ns=114000,success=True))
    side=[dict(event='message',direction='send',exchange_id='e',local=['a',1],peer=['b',2],begin=0,end=10),
        dict(event='exchange_complete',direction='receive',exchange_id='e')]
    return frames,side


def test_exact_attribution_and_timing_independently():
    frames,side=fixture(); result=reconstruct(frames,side)
    assert result['coverage']==1
    row=result['exchanges'][0]
    assert row['service_us']==147.6 and row['span_us']==113.6 and row['host_delay_us']==.4
    broken=copy.deepcopy(frames);broken[3]['service_ns']+=1
    with pytest.raises(ValueError,match='timing'):reconstruct(broken,side)
    side[0]['end']=11
    assert reconstruct(frames,side)['exact_exchanges']==0


def test_shared_frame_exclusion():
    frames,side=fixture();side[0]['end']=5
    side.append(dict(side[0],exchange_id='f',begin=5,end=10))
    result=reconstruct(frames,side)
    assert result['exact_exchanges']==0
    assert result['exclusions']['shared_or_unmapped_data_frame']==1


def test_ack_and_retransmission_attribution():
    frames,side=fixture()
    reverse=dict(src='b',dst='a',sport=2,dport=1,seq=200,ack=101,flags=18,payload_bytes=0)
    syn=copy.deepcopy(frames[1]);syn.update(frame_id=3,aggregate_id=3,tcp=reverse)
    frames.insert(-1,syn)
    frames.insert(-1,dict(event='delivery',frame_id=3,completion_ns=syn['completion_ns'],actual_delivery_ns=syn['completion_ns']+400,success=True))
    ack=copy.deepcopy(frames[3]);ack.update(frame_id=4,aggregate_id=4,tcp=dict(reverse,seq=201,ack=111,flags=16))
    frames.insert(-1,ack)
    frames.insert(-1,dict(event='delivery',frame_id=4,completion_ns=ack['completion_ns'],actual_delivery_ns=ack['completion_ns']+400,success=True))
    retrans=copy.deepcopy(frames[3]);retrans.update(frame_id=5,aggregate_id=5)
    frames.insert(-1,retrans)
    frames.insert(-1,dict(event='delivery',frame_id=5,completion_ns=retrans['completion_ns'],actual_delivery_ns=retrans['completion_ns']+400,success=True))
    result=reconstruct(frames,side)
    assert result['exact_exchanges']==1
    assert result['exchanges'][0]['frames']==3
    assert result['exchanges'][0]['service_us']==pytest.approx(3*147.6)


def test_shared_aggregate_exclusion_and_censoring():
    frames,side=fixture()
    shared=copy.deepcopy(frames[3]);shared.update(frame_id=3,tcp=None)
    frames.insert(-1,shared)
    assert reconstruct(frames,side)['exact_exchanges']==0
    frames[-1]['pending']=True
    with pytest.raises(ValueError,match='pending'):reconstruct(frames,side)


def test_prediction_input_has_explicit_phy_and_retry_requirements():
    spec=specification();del spec['per_curve']
    with pytest.raises(KeyError):predict(spec)
    spec=specification();spec['exchanges'][0]['messages'][0]['ac']={'cw_min':15,'cw_max':7,'attempts':3}
    with pytest.raises(ValueError):predict(spec)


def test_versioned_benchmark_configuration_and_replay(tmp_path,monkeypatch):
    from meshpay.experiments.benchmark.payment_config import MeshPayBenchmarkConfig
    from meshpay.experiments.benchmark.run_artifacts import replay_command
    from examples import meshpay_benchmark as benchmark
    import sys
    monkeypatch.setattr(sys,"argv",["benchmark","--routing","epidemic"])
    config=benchmark.build_config(benchmark.parse_args())
    assert config.radio_model_version==1
    from dataclasses import replace
    config=replace(config,radio_model_version=2)
    with pytest.raises(ValueError,match='ax5'):config.validate()
    config=replace(config,wifi_mode='ax5',channel=36)
    config.validate()
    command=replay_command(config.to_dict(),tmp_path)
    assert command[command.index('--radio-model-version')+1]=='2'
