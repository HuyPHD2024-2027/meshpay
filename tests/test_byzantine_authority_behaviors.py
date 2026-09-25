import time

import pytest

from mn_wifi.node import Station

from meshpay.cli.meshpay_cli import MeshPayRuntime
from meshpay.offline.byzantine_nodes import (
    ByzantineAuthority,
    ByzantineClient,
    ByzantineSafetyOracle,
)
from meshpay.offline.crypto import sign_payload
from meshpay.offline.nodes.authority import Authority
from meshpay.offline.nodes.client import Client
from meshpay.offline.quorum import authority_vote_signing_dict
from meshpay.offline.weighted_quorum import WeightRegistry
from meshpay.types.common import TransactionStatus
from meshpay.types.transaction import (
    AuthorityVote,
    ConfirmationOrder,
    SignedTransferOrder,
    TransferOrder,
)


COMMITTEE = ["auth1", "auth2", "auth3", "auth4"]


@pytest.fixture(autouse=True)
def no_mininet_shell(monkeypatch):
    monkeypatch.setattr(Station, "__init__", lambda self, name, **params: None)


def _client(tmp_path, cls=Client, *, profile=None, name="sta1"):
    kwargs = {}
    if cls is ByzantineClient:
        kwargs.update(byzantine_profile=profile, byzantine_seed=21)
    return cls(
        name=name,
        committee=COMMITTEE,
        initial_balance=100,
        weight_state_path=tmp_path / "weights.json",
        **kwargs,
    )


def _authority(tmp_path, cls=Authority, *, name="auth1", profile=None):
    kwargs = {}
    if cls is ByzantineAuthority:
        kwargs.update(byzantine_profile=profile, byzantine_seed=21)
    return cls(
        name=name,
        committee=COMMITTEE,
        initial_balances={"sta1": 100, "sta2": 100, "sta3": 100},
        weight_state_path=tmp_path / "weights.json",
        **kwargs,
    )


def test_silent_and_selective_withhold_emit_no_vote(tmp_path):
    order = _client(tmp_path).pay("sta2", 1)
    silent = _authority(
        tmp_path, ByzantineAuthority, profile={"behavior": "silent"}
    )
    assert silent.handle_transfer(order) is None
    actions = [e for e in silent.byzantine_events if e["event"].startswith("byzantine_action")]
    assert [e["event"] for e in actions] == [
        "byzantine_action_attempted", "byzantine_action_accepted"
    ]
    assert actions[-1]["reason"] == "authority_remained_silent"

    selective = _authority(
        tmp_path,
        ByzantineAuthority,
        name="auth2",
        profile={
            "behavior": "selective_withhold",
            "parameters": {"recipients": ["sta2"]},
        },
    )
    assert selective.handle_transfer(order) is None
    assert selective.byzantine_events[-1]["reason"] == "selective_withhold_applied"


def test_selective_withhold_can_target_a_physical_sender_cohort(tmp_path):
    targeted = _client(tmp_path, name="sta1").pay("sta2/u00001", 1)
    other = _client(tmp_path, name="sta3").pay("sta2/u00002", 1)
    selective = _authority(
        tmp_path,
        ByzantineAuthority,
        name="auth2",
        profile={
            "behavior": "selective_withhold",
            "parameters": {"sender_hosts": ["sta1"]},
        },
    )

    assert selective.handle_transfer(targeted) is None
    assert selective.byzantine_events[-1]["reason"] == "selective_withhold_applied"
    assert selective.handle_transfer(other) is not None


def test_delay_is_applied_only_when_profile_is_active(tmp_path, monkeypatch):
    delays = []
    monkeypatch.setattr(
        "meshpay.offline.byzantine_nodes.byzantine_authority.time.sleep",
        lambda value: delays.append(value),
    )
    client = _client(tmp_path)
    authority = _authority(
        tmp_path,
        ByzantineAuthority,
        profile={"behavior": "delay", "activation": "during_attack", "delay_seconds": 0.25},
    )
    authority.set_byzantine_phase("pre_attack")
    assert authority.handle_transfer(client.pay("sta2", 1)) is not None
    assert delays == []

    other_client = _client(tmp_path, name="sta3")
    authority.set_byzantine_phase("during_attack")
    assert authority.handle_transfer(other_client.pay("sta2", 1)) is not None
    assert delays == [0.25]


def test_equivocating_authority_signs_two_same_sequence_conflicts(tmp_path):
    attacker = _client(
        tmp_path,
        ByzantineClient,
        profile={"behavior": "double_spend"},
    )
    base, conflict = attacker.prepare_payment_attempts("sta2", 1)
    authority = _authority(
        tmp_path,
        ByzantineAuthority,
        profile={"behavior": "equivocate", "parameters": {"collusion_group": "g1"}},
    )
    first = authority.handle_transfer(base.order)
    second = authority.handle_transfer(conflict.order)
    assert first is not None and second is not None
    assert first.order_id != second.order_id
    assert first.transfer_order.sequence_number == second.transfer_order.sequence_number
    assert authority.byzantine_events[-1]["reason"] == "conflicting_vote_emitted"
    assert authority.byzantine_events[-1]["collusion_group"] == "g1"


@pytest.mark.parametrize(
    ("profile", "expected_reason"),
    [
        ({"behavior": "sign_invalid"}, "invalid_authority_vote"),
        ({"behavior": "stale_epoch"}, "stale_epoch"),
        ({"behavior": "corrupt_vote", "parameters": {"field": "weight_units"}}, "invalid_authority_vote"),
        ({"behavior": "corrupt_vote", "parameters": {"field": "total_weight_units"}}, "invalid_authority_vote"),
        ({"behavior": "corrupt_vote", "parameters": {"field": "committee_digest"}}, "invalid_authority_vote"),
        ({"behavior": "corrupt_vote", "parameters": {"field": "authority"}}, "invalid_authority_vote"),
    ],
)
def test_mutated_votes_are_rejected_by_honest_client(tmp_path, profile, expected_reason):
    client = _client(tmp_path)
    order = client.pay("sta2", 1)
    authority = _authority(tmp_path, ByzantineAuthority, profile=profile)
    signed = authority.handle_transfer(order)
    assert signed is not None
    assert client.handle_signed_transfer(signed) is None
    decision = client.signed_transfer_decision_for(
        order.order_id, str(signed.authority_vote.authority)
    )
    assert decision["accepted"] is False
    assert decision["reason"] == expected_reason


def test_duplicate_authority_vote_never_adds_weight_twice(tmp_path):
    client = _client(tmp_path)
    order = client.pay("sta2", 1)
    signed = _authority(tmp_path).handle_transfer(order)
    assert client.handle_signed_transfer(signed) is None
    assert client.handle_signed_transfer(signed) is None
    assert len(client.signed_transfer_orders[str(order.order_id)]) == 1
    decision = client.signed_transfer_decision_for(order.order_id, "auth1")
    assert decision["reason"] == "duplicate_authority_vote"

    snapshot = client.weight_registry.current_snapshot()
    oracle = ByzantineSafetyOracle(client.weight_registry.snapshot_for_epoch, {"auth1"})
    oracle.observe(signed)
    oracle.observe(signed)
    weights = oracle.report()["cases"][0]["signed_weight_by_order"][str(order.order_id)]
    assert weights["total"] == snapshot.weight_for("auth1")


def _signed_vote(order, authority, snapshot):
    signature = sign_payload(
        authority,
        authority_vote_signing_dict(
            order,
            authority,
            snapshot.epoch,
            snapshot.weight_for(authority),
            snapshot.total_weight_units,
            snapshot.committee_digest,
        ),
    )
    return AuthorityVote(
        authority=authority,
        signature=signature,
        epoch=snapshot.epoch,
        weight_units=snapshot.weight_for(authority),
        total_weight_units=snapshot.total_weight_units,
        committee_digest=snapshot.committee_digest,
    )


def _confirmation(order, signers, snapshot):
    return ConfirmationOrder(
        order_id=order.order_id,
        transfer_order=order,
        authority_votes=[_signed_vote(order, name, snapshot) for name in signers],
        timestamp=time.time(),
        quorum_epoch=snapshot.epoch,
        total_weight_units=snapshot.total_weight_units,
        committee_digest=snapshot.committee_digest,
        status=TransactionStatus.CONFIRMED,
    )


def _conflicting_orders(tmp_path):
    attacker = _client(
        tmp_path,
        ByzantineClient,
        profile={"behavior": "double_spend"},
    )
    attempts = attacker.prepare_payment_attempts("sta2", 1)
    return attempts[0].order, attempts[1].order


def test_below_bound_case_has_no_two_valid_quorums(tmp_path):
    registry = WeightRegistry(tmp_path / "weights.json", COMMITTEE)
    snapshot = registry.initialize()
    first, second = _conflicting_orders(tmp_path)
    oracle = ByzantineSafetyOracle(registry.snapshot_for_epoch, {"auth1"})
    oracle.observe(_confirmation(first, ["auth1", "auth2", "auth3"], snapshot))
    oracle.observe(_confirmation(second, ["auth1", "auth4"], snapshot))
    report = oracle.report()
    case = report["cases"][0]
    assert case["assumption_holds"] is True
    assert len(case["valid_confirmations"]) == 1
    assert report["safety_violation_observed"] is False


def test_above_bound_collusion_reports_concrete_violation_separately(tmp_path):
    registry = WeightRegistry(tmp_path / "weights.json", COMMITTEE)
    snapshot = registry.initialize()
    first, second = _conflicting_orders(tmp_path)
    oracle = ByzantineSafetyOracle(registry.snapshot_for_epoch, {"auth1", "auth2"})
    oracle.observe(_confirmation(first, ["auth1", "auth2", "auth3"], snapshot))
    oracle.observe(_confirmation(second, ["auth1", "auth2", "auth4"], snapshot))
    report = oracle.report()
    case = report["cases"][0]
    assert case["assumption_holds"] is False
    assert len(case["valid_confirmations"]) == 2
    assert case["safety_violation"] is True
    assert report["safety_violation_observed"] is True


def test_weight_timeline_separates_honest_byzantine_and_reachable_weight(tmp_path):
    registry = WeightRegistry(tmp_path / "weights.json", COMMITTEE)
    snapshot = registry.initialize()
    oracle = ByzantineSafetyOracle(registry.snapshot_for_epoch, {"auth1"})
    oracle.record_weight_snapshot(
        epoch=snapshot.epoch,
        phase="during",
        reachable_authorities={"auth1", "auth3"},
        timestamp=10.0,
    )
    row = oracle.report()["weight_timeline"][0]
    assert row["byzantine_weight_units"] == snapshot.weight_for("auth1")
    assert row["honest_weight_units"] == snapshot.total_weight_units - snapshot.weight_for("auth1")
    assert row["reachable_byzantine_weight_units"] == snapshot.weight_for("auth1")
    assert row["reachable_honest_weight_units"] == snapshot.weight_for("auth3")
    assert row["reachable_weight_units"] == snapshot.weight_for("auth1") + snapshot.weight_for("auth3")


def test_runtime_records_client_rejection_of_byzantine_vote(tmp_path):
    client = _client(tmp_path)
    authority = _authority(
        tmp_path, ByzantineAuthority, profile={"behavior": "sign_invalid"}
    )

    class FakeNet:
        def get(self, name):
            return {"sta1": client, "auth1": authority}[name]

    runtime = MeshPayRuntime(
        FakeNet(), [client], [authority], "epidemic", "dtn/epidemic.py", tmp_path, tmp_path
    )
    order = client.pay("sta2", 1)
    signed = authority.handle_transfer(order)
    queued = []
    runtime.enqueue_payload = lambda **kwargs: queued.append(kwargs)
    runtime.route_outgoing_object(authority, signed)
    runtime.handle_payment_payload(client, queued[0]["payload"])
    rejected = [
        event for event in runtime._payment_events
        if event.get("event") == "byzantine_action_rejected"
        and event.get("actor_role") == "authority"
    ]
    assert rejected[-1]["reason"] == "invalid_authority_vote"
    assert rejected[-1]["outcome_stage"] == "client_vote_validation"
