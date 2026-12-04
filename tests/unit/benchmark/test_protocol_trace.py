from __future__ import annotations
from meshpay.paths import ROOT

from dataclasses import replace
import time
from types import SimpleNamespace
from uuid import uuid4

from meshpay.telemetry.tracing import read_traces
from meshpay.telemetry.protocol_trace import ProtocolTrace
from meshpay.payments.crypto import sign_payload
from meshpay.payments.quorum import authority_vote_signing_dict, has_weighted_quorum
from meshpay.payments.weighted_quorum import WeightSnapshot
from meshpay.payments.types.transaction import AuthorityVote, SignedTransferOrder, TransferOrder


def signed_order_fixture(count=8):
    order = TransferOrder(uuid4(), "sta1/u1", "sta2/u1", 1, 1, time.time())
    order.signature = sign_payload(order.sender, order.signing_dict())
    committee = tuple(f"auth{i}" for i in range(1, count + 1))
    snapshot = WeightSnapshot(0, committee, "unit-fixture-descriptor", {a: 1 for a in committee}, count)
    return order, snapshot


def approval(order, snapshot, authority):
    body = authority_vote_signing_dict(order, authority, snapshot.epoch, snapshot.weights[authority],
                                      snapshot.total_weight_units, snapshot.committee_digest)
    vote = AuthorityVote(authority, sign_payload(authority, body), snapshot.epoch, snapshot.weights[authority],
                         snapshot.total_weight_units, snapshot.committee_digest)
    return SignedTransferOrder(order.order_id, order, vote, time.time())


def test_verified_progress_deduplicates_and_separates_correct_authority_weight(tmp_path):
    order, snapshot = signed_order_fixture()
    registry = SimpleNamespace(snapshot_for_epoch=lambda epoch: snapshot)
    payer = SimpleNamespace(name="sta1", weight_registry=registry)
    trace = ProtocolTrace(tmp_path, scenario_id="unit-fixture", seed=20,
                          roles={"sta1": "user"}, byzantine_authorities={"auth2"})
    trace.configure_schedule(started_at=time.time(), attack="none", tpre=0, tatk=0)
    trace.protocol("payment_created", payer, order)
    first = approval(order, snapshot, "auth1")
    for _ in range(2):
        trace.protocol("signed_transfer_order_delivered_to_collector", payer, first, accepted_by_collector=True)
    second = approval(order, snapshot, "auth2")
    trace.protocol("signed_transfer_order_delivered_to_collector", payer, second, accepted_by_collector=False)
    invalid = approval(order, snapshot, "auth3")
    invalid.authority_vote = replace(invalid.authority_vote, signature="bad")
    trace.protocol("signed_transfer_order_delivered_to_collector", payer, invalid, accepted_by_collector=False)
    trace.close()
    events = read_traces([tmp_path / "payments.jsonl"])
    progress = [e for e in events if e["event"] == "quorum_progress"]
    assert [e["collected_weight_units"] for e in progress] == [1, 1]
    assert progress[-1]["correct_weight_units"] == 1
    assert progress[-1]["quorum_threshold_units"] == 6
    assert progress[-1]["basis"] == "verified_matching_approval_received"
    assert any(e.get("signature_valid") is False for e in events)
    assert any(e["event"] == "signed_transfer_order_delivered_to_collector"
               and e["authority"] == "auth2" and e["accepted_by_collector"] is False for e in events)


def test_valid_signature_for_altered_order_does_not_count_for_created_order(tmp_path):
    order, snapshot = signed_order_fixture()
    payer = SimpleNamespace(name="sta1", weight_registry=SimpleNamespace(snapshot_for_epoch=lambda _: snapshot))
    trace = ProtocolTrace(tmp_path, scenario_id="unit-fixture", seed=20, roles={"sta1": "user"})
    trace.protocol("payment_created", payer, order)
    conflict = replace(order, recipient="sta2/other")
    conflict.signature = sign_payload(conflict.sender, conflict.signing_dict())
    trace.protocol("signed_transfer_order_delivered_to_collector", payer, approval(conflict, snapshot, "auth1"))
    trace.close()
    events = read_traces([tmp_path / "payments.jsonl"])
    assert not any(e["event"] == "quorum_progress" for e in events)
    received = next(e for e in events if e["event"] == "signed_transfer_order_delivered_to_collector")
    assert received["signature_valid"] is True and received["matches_created_order"] is False


def test_eight_equal_authorities_need_six_distinct_verified_votes():
    order, snapshot = signed_order_fixture()
    votes = [approval(order, snapshot, a).authority_vote for a in snapshot.committee]
    assert not has_weighted_quorum(order, votes[:5], snapshot)
    assert not has_weighted_quorum(order, votes[:5] + [votes[0]], snapshot)
    assert has_weighted_quorum(order, votes[:6], snapshot)


def test_unequal_weights_use_exact_integer_threshold():
    order, _ = signed_order_fixture()
    snapshot = WeightSnapshot(0, ("a", "b", "c"), "unequal-fixture", {"a": 6, "b": 3, "c": 1}, 10)
    votes = [approval(order, snapshot, a).authority_vote for a in snapshot.committee]
    assert not has_weighted_quorum(order, [votes[0]], snapshot)
    assert has_weighted_quorum(order, [votes[0], votes[2]], snapshot)


def test_failed_state_collector_does_not_skip_runtime_cleanup():
    import pytest
    from meshpay.cli.meshpay_cli import MeshPayRuntime

    runtime = MeshPayRuntime.__new__(MeshPayRuntime)
    called = []
    for name in ("flush_payload_batches", "_close_control_connections", "flush_payment_log",
                 "stop_delivery_listener", "stop_dtn_routers", "cleanup_ipc_sockets"):
        setattr(runtime, name, lambda name=name: called.append(name))

    def fail():
        raise ValueError("sampler failed")

    runtime.trace_state_collector = SimpleNamespace(stop=fail)
    runtime.trace = None
    with pytest.raises(RuntimeError, match="sampler failed"):
        runtime.stop()
    assert called[-3:] == ["stop_delivery_listener", "stop_dtn_routers", "cleanup_ipc_sockets"]
    assert runtime.running is False
