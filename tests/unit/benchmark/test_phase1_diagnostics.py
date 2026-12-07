"""Phase 1 diagnostics: no invented results or routing decisions."""
import gzip
import json
import struct

from meshpay.analysis.network.tcp_diagnostics import correlate, native_syn_frames, read_headers
from meshpay.experiments.benchmark.phase1 import CORE, CASES, analyze_events
from meshpay.telemetry.tcp_diagnostics import decode_tcp_info, observe


def test_tcp_info_stable_initial_abi():
    raw=bytes([1,2,3,4,5,0,0,0])+struct.pack("=24I",*range(24))
    result=decode_tcp_info(raw)
    assert result["state"]==1 and result["backoff"]==5
    assert result["rtt_us"]==15 and result["snd_cwnd_segments"]==18
    assert result["total_retrans"]==23
    assert "total_retrans" not in decode_tcp_info(raw[:12])
    assert decode_tcp_info(b"abc") is None


def test_disabled_observation(monkeypatch):
    class Router:
        trace=True
        def record_event(self,event):
            raise AssertionError("disabled diagnostic emitted")
    monkeypatch.delenv("MESHPAY_PHASE1_DIAGNOSTICS",raising=False)
    observe(Router(),"connect_start")


def test_event_accounting_and_partial_delivery():
    def e(name,t,node="sta1",**kw):
        return dict(event=name,time=t,node=node,**kw)
    rows=[
        e("phase1_inbound_admitted",0,socket_id=1),
        e("phase1_inbound_wait",.5,socket_id=1,completed_rounds=1),
        e("incoming_exchange_deferred",2),
        e("phase1_inbound_read",3,socket_id=1),
        e("phase1_inbound_released",4,socket_id=1),
        e("phase1_connect_end",4,peer="auth1",begin_ns=0,end_ns=1000000,success=True),
        e("phase1_connect_end",5,peer="auth2",begin_ns=0,end_ns=1000000000,success=False,error="timeout"),
        e("phase1_attempt_session_ready",5.1,attempt_id="a",socket_id=2,tcp_info={"total_retrans":3}),
        e("phase1_attempt_finished",6,attempt_id="a",socket_id=2,tcp_info={"total_retrans":5},
          admitted=True,success=False,phase="ack_recv",begin_ns=0,end_ns=2000000),
        e("phase1_attempt_finished",6,attempt_id="b",admitted=False,success=False,
          phase="connect",begin_ns=0,end_ns=1),
        e("bundle_forward_attempted",6,exchange_id="batch",bundle_id="one",peer="auth1"),
        e("bundle_forward_attempted",6,exchange_id="batch",bundle_id="two",peer="auth1"),
        e("phase1_batch_receipt",7,node="auth1",exchange_id="batch",retained_ids=["one"]),
    ]
    r=analyze_events(rows,1,8)
    assert r["fresh_connect_success_fraction"]==.5
    assert r["connect_failed_ms"]["p95"]==1000
    assert r["outbound_abort_fraction"]==1 and r["failure_phases"]=={"ack_recv":1}
    assert r["inbound_persistent_waiting_at_refusal"]["mean"]==1
    assert r["attempt_tcp_total_retrans_delta"]["mean"]==2
    assert r["bundle_attempts"]==2 and r["retained_without_sender_ack"]==1
    assert r["unmatched_attempts"]==1
    assert r["sender_ack_matches"]==0


def test_native_handshake_and_kernel_join(tmp_path):
    native=tmp_path/"radio.jsonl.gz"
    tcp=dict(src="10.0.0.1",sport=1234,dst="10.0.0.2",dport=5000,seq=12,flags=2)
    with gzip.open(native,"wt") as stream:
        for frame,stage,ts,ok in [(1,0,110,False),(1,1,120,True),(2,0,150,True)]:
            row=dict(event="attempt",frame_id=frame,enqueue_ns=100 if frame==1 else 140,
                     stage=stage,start_ns=ts,success=ok,tcp=tcp)
            stream.write(json.dumps(row,separators=(",",":"))+"\n")
    directory=tmp_path/"headers";directory.mkdir()
    (directory/"status.json").write_text(json.dumps({"sta1":{"exit_code":0,"forced_stop":False}}))
    (directory/"sta1.stderr").write_text("0 packets dropped by kernel\n")
    (directory/"sta1.txt").write_text(
        "1.01 wlan0 Out ARP, Request who-has 10.0.0.2 tell 10.0.0.1, length 28\n"
        "1.02 wlan0 In ARP, Reply 10.0.0.2 is-at aa:bb:cc:dd:ee:ff, length 28\n"
        "1.03 wlan0 Out IP 10.0.0.1.1234 > 10.0.0.2.5000: Flags [S], seq 12\n")
    status,syn,arp=read_headers(directory)
    connects=[dict(node="sta1",peer_ip="10.0.0.2",peer_port=5000,begin_wall=1.,end_wall=2.,
                   begin_ns=0,end_ns=200,success=False,endpoints=None)]
    c=correlate(connects,native_syn_frames(native),status,syn,arp)[0]
    assert c["native_tuple_basis"]=="unique_kernel_syn_tuple_candidate"
    assert c["native_syn"]["syn"]==dict(frame_ids=2,repeated_sequence_frame_ids=1,
                  mac_attempts=3,mac_retry_attempts=1,mac_failed_attempts=1)
    assert abs(c["arp_candidate_request_reply_ms"]-10)<1e-6
    unknown=correlate([dict(node="sta9",peer_ip="10.0.0.2",peer_port=5000,
                 begin_ns=0,end_ns=200,success=False,endpoints=None)],{}, {}, {}, {})[0]
    assert unknown["native_syn"] is None


def test_campaign_is_small_and_optional_low_load():
    assert CORE==("static2","mobile2")
    assert CASES["static2"]==("static",2.,20)
    assert CASES["mobile2"]==("mobile",2.,20)
    assert CASES["mobile_low"]==("mobile",.1,23)
