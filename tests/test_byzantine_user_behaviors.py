import pytest

from mn_wifi.node import Station

from meshpay.benchmark.payment_metrics import collect_payment_metrics
from meshpay.cli.meshpay_cli import MeshPayRuntime
from meshpay.offline.byzantine_nodes import ByzantineClient
from meshpay.offline.crypto import sign_payload, verify_signature
from meshpay.offline.nodes.authority import Authority
from meshpay.types.transaction import TransferOrder


COMMITTEE = ["auth1", "auth2", "auth3", "auth4"]


@pytest.fixture(autouse=True)
def no_mininet_shell(monkeypatch):
    monkeypatch.setattr(Station, "__init__", lambda self, name, **params: None)


def _client(tmp_path, behavior, *, profile=None, accounts=0, seed=21):
    return ByzantineClient(
        name="sta1",
        committee=COMMITTEE,
        initial_balance=100,
        accounts_per_station=accounts,
        weight_state_path=tmp_path / f"client-{behavior}-{seed}.json",
        byzantine_seed=seed,
        byzantine_profile=profile or {"behavior": behavior},
    )


def _authority(tmp_path, name="auth1"):
    return Authority(
        name=name,
        committee=COMMITTEE,
        initial_balances={
            "sta1": 100,
            "sta1/u00001": 100,
            "sta1/u00002": 100,
            "sta1/u00003": 100,
            "sta2": 100,
        },
        weight_state_path=tmp_path / "weights.json",
    )


def test_double_spend_is_validly_signed_conflict_with_same_sequence(tmp_path):
    client = _client(tmp_path, "double_spend")
    base, conflict = client.prepare_payment_attempts("sta2", 1)
    assert base.count_as_payment is True
    assert conflict.count_as_payment is False
    assert base.order.order_id != conflict.order.order_id
    assert base.order.sender == conflict.order.sender
    assert base.order.sequence_number == conflict.order.sequence_number
    assert base.order.recipient != conflict.order.recipient
    assert verify_signature(
        conflict.order.sender,
        conflict.order.signing_dict(),
        conflict.order.signature,
    )

    authority = _authority(tmp_path)
    assert authority.handle_transfer(base.order) is not None
    assert authority.handle_transfer(conflict.order) is None
    assert authority.transfer_decision_for(conflict.order.order_id)["reason"] == "conflicting_pending_transfer"


def test_invalid_signature_and_overspend_have_attributable_rejections(tmp_path):
    invalid = _client(tmp_path, "invalid_signature")
    invalid_order = invalid.prepare_payment_attempts("sta2", 1)[0].order
    authority = _authority(tmp_path)
    assert authority.handle_transfer(invalid_order) is None
    assert authority.transfer_decision_for(invalid_order.order_id)["reason"] == "invalid_sender_signature"

    overspend = _client(tmp_path, "overspend", seed=22)
    overspend_order = overspend.prepare_payment_attempts("sta2", 1)[0].order
    assert overspend_order.amount == 101
    assert verify_signature(
        overspend_order.sender,
        overspend_order.signing_dict(),
        overspend_order.signature,
    )
    assert authority.handle_transfer(overspend_order) is None
    assert authority.transfer_decision_for(overspend_order.order_id)["reason"] == "insufficient_balance"


def test_honest_authority_reports_self_payment_and_stale_sequence(tmp_path):
    authority = _authority(tmp_path)
    client = _client(tmp_path, "honest")
    self_payment = client.pay("sta1", 1)
    assert authority.handle_transfer(self_payment) is None
    assert authority.transfer_decision_for(self_payment.order_id)["reason"] == "self_payment"

    stale = TransferOrder(
        order_id=None,
        sender="sta1",
        recipient="sta2",
        amount=1,
        sequence_number=0,
        timestamp=1.0,
        signature=None,
    )
    stale.signature = sign_payload(stale.sender, stale.signing_dict())
    assert authority.handle_transfer(stale) is None
    assert authority.transfer_decision_for(stale.order_id)["reason"] == "stale_sequence"


def test_replay_is_exact_and_authority_processing_is_idempotent(tmp_path):
    client = _client(
        tmp_path,
        "replay",
        profile={"behavior": "replay", "parameters": {"replay_count": 2}},
    )
    attempts = client.prepare_payment_attempts("sta2", 1)
    assert len(attempts) == 3
    assert attempts[1].order.to_dict() == attempts[0].order.to_dict()
    assert attempts[2].order.to_dict() == attempts[0].order.to_dict()

    authority = _authority(tmp_path)
    first = authority.handle_transfer(attempts[0].order)
    replay = authority.handle_transfer(attempts[1].order)
    assert replay is first
    assert authority.transfer_decision_for(first.order_id)["reason"] == "duplicate_order_idempotent"

    authority.state.accounts["sta1"].pending_confirmation = None
    authority.state.accounts["sta1"].sequence_number = first.transfer_order.sequence_number
    assert authority.handle_transfer(attempts[2].order) is None
    assert authority.transfer_decision_for(first.order_id)["reason"] == "stale_sequence"


def test_withhold_confirmation_suppresses_a_valid_quorum(tmp_path):
    client = _client(tmp_path, "withhold_confirmation")
    order = client.prepare_payment_attempts("sta2", 1)[0].order
    confirmation = None
    for name in COMMITTEE[:3]:
        signed = _authority(tmp_path, name=name).handle_transfer(order)
        confirmation = client.handle_signed_transfer(signed)
    assert confirmation is None
    assert str(order.order_id) in client.pending_transfers
    events = [e for e in client.byzantine_events if e["event"] == "byzantine_action_accepted"]
    assert events[-1]["reason"] == "valid_quorum_observed_confirmation_suppressed"


def test_flood_budget_and_activation_are_deterministic_and_bounded(tmp_path):
    profile = {
        "behavior": "flood",
        "activation": "during_attack",
        "rate_per_second": 5,
        "parameters": {
            "window_seconds": 2,
            "max_messages": 7,
            "max_per_trigger": 3,
        },
    }
    inactive = _client(tmp_path, "flood", profile=profile, accounts=1)
    assert len(inactive.prepare_payment_attempts("sta2", 1, "sta1/u00001", "pre_attack")) == 1
    assert not [e for e in inactive.byzantine_events if e["event"] == "byzantine_action_attempted"]

    active = _client(tmp_path, "flood", profile=profile, accounts=3, seed=23)
    counts = []
    for index in range(1, 4):
        attempts = active.prepare_payment_attempts(
            "sta2", 1, f"sta1/u{index:05d}", "during_attack"
        )
        counts.append(sum(attempt.is_byzantine_action for attempt in attempts))
    assert counts == [3, 3, 1]
    assert active._flood_emitted == 7


def test_runtime_keeps_replay_overhead_out_of_logical_payment_count(tmp_path):
    client = _client(
        tmp_path,
        "replay",
        profile={"behavior": "replay", "parameters": {"replay_count": 2}},
    )
    authorities = [type("AuthorityRef", (), {"name": name})() for name in COMMITTEE]

    class FakeNet:
        def get(self, name):
            if name == "sta1":
                return client
            raise KeyError(name)

    runtime = MeshPayRuntime(
        FakeNet(),
        [client],
        authorities,
        routing="epidemic",
        router_file="dtn/epidemic.py",
        log_dir=tmp_path,
        root_dir=tmp_path,
    )
    enqueued = []
    runtime.enqueue_payload = lambda **kwargs: enqueued.append(kwargs)
    runtime.pay_account("sta1", "sta2", 1)

    assert sum(e["event"] == "payment_created" for e in runtime._payment_events) == 1
    assert sum(e["event"] == "byzantine_action_attempted" for e in runtime._payment_events) == 2
    assert len(enqueued) == 3 * len(COMMITTEE)
    tagged = [
        row for row in enqueued if "_meshpay_byzantine_action" in row["payload"]
    ]
    assert len(tagged) == 2 * len(COMMITTEE)

    runtime.ensure_payment_log()
    runtime.flush_payment_log()
    report = collect_payment_metrics(tmp_path, started_at=0.0, ended_at=1.0)
    assert report["summary"]["payments_created"] == 1
    assert report["summary"]["payments_confirmed"] == 0
    assert report["byzantine_actions"]["attempted"] == 2
    assert report["byzantine_actions"]["accepted"] == 0


def test_runtime_records_honest_authority_rejection_reason(tmp_path):
    client = _client(tmp_path, "invalid_signature")
    authority = _authority(tmp_path)

    class FakeNet:
        def get(self, name):
            return {"sta1": client, "auth1": authority}[name]

    runtime = MeshPayRuntime(
        FakeNet(),
        [client],
        [authority],
        routing="epidemic",
        router_file="dtn/epidemic.py",
        log_dir=tmp_path,
        root_dir=tmp_path,
    )
    attempt = client.prepare_payment_attempts("sta2", 1)[0]
    from meshpay.offline.dtn_adapter import DTNAdapter

    payload = DTNAdapter.to_payload(attempt.order)
    payload["_meshpay_byzantine_action"] = {
        "actor": "sta1",
        "behavior": "invalid_signature",
        "action": "invalid_signature",
        "phase": "always",
        "attempt_reason": attempt.reason,
    }
    runtime.handle_payment_payload(authority, payload)
    rejected = [
        event
        for event in runtime._payment_events
        if event["event"] == "byzantine_action_rejected"
    ]
    assert rejected[-1]["actor"] == "sta1"
    assert rejected[-1]["authority"] == "auth1"
    assert rejected[-1]["phase"] == "always"
    assert rejected[-1]["reason"] == "invalid_sender_signature"


def test_probability_sequence_is_seed_reproducible(tmp_path):
    profile = {"behavior": "invalid_signature", "probability": 0.5}
    first = _client(tmp_path, "invalid_signature", profile=profile, accounts=6, seed=99)
    second = _client(tmp_path, "invalid_signature", profile=profile, accounts=6, seed=99)

    def trace(client):
        result = []
        for index in range(1, 7):
            attempt = client.prepare_payment_attempts(
                "sta2", 1, f"sta1/u{index:05d}", "always"
            )[0]
            result.append(attempt.is_byzantine_action)
        return result

    assert trace(first) == trace(second)
