from __future__ import annotations
from meshpay.paths import ROOT

from types import SimpleNamespace
import socket
import pytest
from meshpay.models.radio.mean_backoff import attempt_us, predict


def test_original_slide_four_txop_reference():
    result=predict(dict(schema_version=2,exchanges=[dict(name='slide',frames=[
        dict(psdu_bytes=n) for n in (502,502,2908,158)])]))
    assert result['exchanges'][0]['mean_completed_service_us']==pytest.approx(1214.)
    assert result['exchanges'][0]['modeled_transmissions']==4
    assert attempt_us(502)==pytest.approx(255.9)


def test_expected_backoff_equals_mean_over_all_discrete_draws():
    for cw in (3,15,31,1023):
        realized=[attempt_us(502,cw=cw,backoff_slots=b) for b in range(cw+1)]
        assert sum(realized)/len(realized)==pytest.approx(attempt_us(502,cw=cw))
    assert attempt_us(502,cw=31)>attempt_us(502,cw=15)


def test_invalid_formula_inputs():
    for kwargs in (dict(psdu_bytes=-1),dict(psdu_bytes=100,cw=-1),dict(psdu_bytes=100,ndbps=0)):
        with pytest.raises(ValueError):attempt_us(**kwargs)


def test_wmediumd_power_update_waits_for_interface_registration(monkeypatch):
    from mn_wifi import link
    calls=[]
    monkeypatch.setattr(link.wmediumd_mode,'mode',link.w_cst.INTERFERENCE_MODE)
    monkeypatch.setattr(link.w_server,'connected',False)
    monkeypatch.setattr(link.w_server,'update_txpower',lambda request:calls.append(request))
    monkeypatch.setattr(link,'w_txpower',lambda iface,power:(iface,power))
    intf=SimpleNamespace(txpower=15)
    link.IntfWireless.setTXPowerWmediumd(intf)
    monkeypatch.setattr(link.w_server,'connected',True)
    link.IntfWireless.setTXPowerWmediumd(intf)
    assert calls==[]
    intf.wmIface=object()
    link.IntfWireless.setTXPowerWmediumd(intf)
    assert calls==[(intf.wmIface,15)]
    monkeypatch.setattr(link.w_server,'connected',False)
    link.IntfWireless.setTXPowerWmediumd(intf)
    assert len(calls)==1


def test_preflight_receiver_disables_nagle(monkeypatch):
    from meshpay.experiments.radio import worker
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen()
    client=socket.create_connection(listener.getsockname());server,_=listener.accept()
    observed=[]
    def makefiles(conn,*args,**kwargs):
        observed.append(conn.getsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY))
        raise RuntimeError('stop after checking socket configuration')
    monkeypatch.setattr(worker,'makefiles',makefiles)
    try:
        with pytest.raises(RuntimeError):worker.serve_connection(server)
        assert observed==[1]
    finally:
        server.close();client.close();listener.close()
