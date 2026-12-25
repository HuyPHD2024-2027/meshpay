from types import SimpleNamespace
import json
import sys

import pytest

from meshpay.attacks.controller import BenchmarkAttack
from meshpay.experiments.benchmark.runner import build_config, parse_args
from meshpay.experiments.mobility import relay_campaign
from meshpay.experiments.mobility.predict import COUNTS, targets
from meshpay.experiments.mobility.relay_campaign import validate
from meshpay.payments import quorum
from meshpay.payments.weighted_quorum import WeightSnapshot


@pytest.mark.parametrize("weights,arrivals,expected", [
    ([1]*8,range(6),True), ([1]*8,range(5),False),
    ([1]*8,[0,1,2,3,4,4],False), ([1]*8,[],False),
    ([4,2,2,1],[0,1],False), ([4,2,2,1],[0,1,3],True),
])
def test_strict_quorum(monkeypatch,weights,arrivals,expected):
    committee = {str(i):w for i,w in enumerate(weights)}
    snapshot = WeightSnapshot(0,tuple(committee),"test",committee,sum(weights))
    monkeypatch.setattr(quorum,"verify_authority_vote",lambda *args: True)
    votes = [SimpleNamespace(authority=str(i),weight_units=weights[i]) for i in arrivals]
    assert quorum.has_weighted_quorum(None,votes,snapshot) is expected


def test_nested_placements():
    for seed in range(20,25):
        for k in COUNTS:
            assert targets(seed,k)==targets(seed,8)[:k]
            assert len(set(targets(seed,k)))==k


def test_persistent_relay(tmp_path):
    changes,events=[],[]
    runtime=SimpleNamespace(record_event=events.append,
                            set_relay_policy=lambda node,cfg,active: changes.append((node,active)))
    node=SimpleNamespace(name="sta1")
    controller=BenchmarkAttack(runtime,[node],[node],tmp_path,"relay",0,0,120,0,1,0,20,
                               target_plan={"primary":{"targets":["sta1"]}},relay_policy="drop_all")
    controller.begin_persistent_relay()
    assert changes==[("sta1",True)] and controller._thread is None
    assert controller.metadata()["relay_policy_active"]
    controller.end_persistent_relay()
    controller.cleanup()
    assert changes==[("sta1",True),("sta1",False)]
    assert [r["event"] for r in events]==[
        "attack_configured","relay_policy_applied","attack_started",
        "relay_policy_applied","attack_stopped","attack_cleanup"]
    assert [(r["node"],r["active"]) for r in events
            if r["event"]=="relay_policy_applied"]==changes
    assert not json.loads((tmp_path/"attack_metadata.json").read_text())["relay_policy_active"]


def test_cli_default(monkeypatch):
    monkeypatch.setattr(sys,"argv",["benchmark","--routing","epidemic"])
    assert not build_config(parse_args()).relay_through_settle
    monkeypatch.setattr(sys,"argv",["benchmark","--routing","epidemic","--relay-through-settle"])
    with pytest.raises(ValueError,match="full-duration"):
        build_config(parse_args()).validate()


def test_zero_confirmations_are_recorded(tmp_path):
    timing=dict(started_at=0,ended_at=180,traffic_ended_at=120)
    (tmp_path/"benchmark.json").write_text(json.dumps(dict(timing=timing)))
    committee=dict(weights={str(i):1 for i in range(8)},byzantine=[])
    (tmp_path/"byzantine_metadata.json").write_text(json.dumps(dict(authorities=committee)))
    (tmp_path/"payment.log").write_text("".join(json.dumps(dict(event="payment_created",order_id=i,
                                            time=i/2,sender_host="sta1"))+"\n" for i in range(240)))
    assert validate(tmp_path,[])["completed"]==0


def test_trace_must_cover_settle(tmp_path):
    import gzip
    timing=dict(started_at=1,ended_at=181,traffic_ended_at=121)
    (tmp_path/"benchmark.json").write_text(json.dumps(dict(timing=timing)))
    committee=dict(weights={str(i):1 for i in range(8)},byzantine=[])
    (tmp_path/"byzantine_metadata.json").write_text(json.dumps(dict(authorities=committee)))
    (tmp_path/"payment.log").write_text("".join(json.dumps(dict(event="payment_created",order_id=i,
                                            time=1+i/2,sender_host="sta1"))+"\n" for i in range(240)))
    (tmp_path/"attack_metadata.json").write_text(json.dumps(dict(targets=["sta1"],
                                  relay_policy_active=False,relay_through_settle=True)))
    (tmp_path/"traces").mkdir()
    for stop in (121,182):
        with gzip.open(tmp_path/"traces/router-sta1.jsonl.gz","wt") as f:
            for t,event in [(0,"policy_active"),(60,"bundle_suppressed"),(stop,"policy_inactive")]:
                print(json.dumps(dict(time=t,event="relay_"+event,policy="drop_all"),separators=(",",":")),file=f)
        if stop==121:
            with pytest.raises(ValueError,match="Unverified refusal"):
                validate(tmp_path,["sta1"])
        else:
            assert validate(tmp_path,["sta1"])["suppressed"]=={"sta1":1}


def test_stop_after_pilot(tmp_path, monkeypatch):
    root = tmp_path / "campaign"
    executed = []
    monkeypatch.setattr(relay_campaign.os, "geteuid", lambda: 0)
    monkeypatch.setattr(relay_campaign, "plan", lambda r, seed, k, placement=0: {
        "seed": seed, "k": k, "placement": placement,
        "targets": ["sta5"] if k else [], "command": ["echo", f"{k}_{seed}"],
        "environment": {}, "baseline": "abc",
    })
    def fake_run(cmd, **kwargs):
        executed.append(cmd[1])
        tag = cmd[1]
        k, seed = map(int, tag.split("_"))
        (root/f"p0_k{k}_seed{seed}").mkdir(exist_ok=True)
    monkeypatch.setattr(relay_campaign.subprocess, "run", fake_run)
    monkeypatch.setattr(relay_campaign, "validate", lambda folder, names: {
        "completed": 100, "early": 80, "median": 30.0,
        "suppressed": {n: 5 for n in names}, "delays": [30.0], "signatures": 10,
    })
    monkeypatch.setattr(sys, "argv", ["relay_campaign", "--root", str(root), "--stop-after-pilot"])
    relay_campaign.main()
    assert executed == ["0_20", "0_21", "0_22", "0_23", "0_24", "1_20"]
    rows = json.loads((root/"live.json").read_text())
    assert len(rows) == 6
    assert not (root/"boundary.json").exists()
