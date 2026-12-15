"""A same-station transfer still needs verified recipient acceptance."""

from __future__ import annotations
from meshpay.paths import ROOT

from dataclasses import replace
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

from meshpay.cli.meshpay_cli import MeshPayRuntime
from meshpay.payments.crypto import sign_payload
from meshpay.payments.nodes.client import Client
from meshpay.payments.quorum import authority_vote_signing_dict
from meshpay.payments.wallet import Wallet
from meshpay.payments.weighted_quorum import WeightSnapshot
from meshpay.payments.types.common import TransactionStatus
from meshpay.payments.types.transaction import AuthorityVote, ConfirmationOrder, TransferOrder


def local_certificate():
    committee = tuple(f"auth{i}" for i in range(1, 5))
    snapshot = WeightSnapshot(0, committee, "local-test-committee",
                              {name: 250000 for name in committee}, 1000000)
    order = TransferOrder(uuid4(), "sta3/u00088", "sta3/u00070", 1, 1, time.time())
    order.signature = sign_payload(order.sender, order.signing_dict())
    votes = []
    for authority in committee[:3]:
        body = authority_vote_signing_dict(order, authority, 0, 250000, 1000000,
                                           snapshot.committee_digest)
        votes.append(AuthorityVote(authority, sign_payload(authority, body), 0,
                                   250000, 1000000, snapshot.committee_digest))
    confirmation = ConfirmationOrder(order.order_id, order, votes, time.time(), 0,
                                     1000000, snapshot.committee_digest,
                                     TransactionStatus.CONFIRMED)
    client = Client.__new__(Client)
    client.name = "sta3"
    client._lock = threading.RLock()
    client.accounts = {order.sender: Wallet(order.sender, 9),
                       order.recipient: Wallet(order.recipient, 0)}
    client.confirmation_orders = {str(order.order_id): confirmation}
    client.accepted_confirmation_ids = set()
    client.weight_registry = SimpleNamespace(snapshot_for_epoch=lambda _: snapshot,
                                              current_snapshot=lambda: snapshot)
    return client, confirmation


def test_same_host_certificate_credits_recipient_once_and_logs_acceptance():
    client, confirmation = local_certificate()
    runtime = MeshPayRuntime.__new__(MeshPayRuntime)
    runtime.trace = None
    runtime.authorities = [SimpleNamespace(name="auth1")]
    events, enqueued = [], []
    runtime.record_event = lambda event: events.append(event)
    runtime.enqueue_payload = lambda **kwargs: enqueued.append(kwargs)

    runtime.route_outgoing_object(client, confirmation)

    assert [event["event"] for event in events] == ["confirmation_created", "payment_accepted"]
    assert events[1]["recipient_account"] == confirmation.transfer_order.recipient
    assert client.accounts[confirmation.transfer_order.recipient].balance == 1
    assert client.accounts[confirmation.transfer_order.sender].balance == 9
    assert [row["dst_name"] for row in enqueued] == ["auth1"]
    assert client.handle_confirmation(confirmation) is False
    assert client.accounts[confirmation.transfer_order.recipient].balance == 1


def test_local_acceptance_still_rejects_invalid_authority_vote():
    client, confirmation = local_certificate()
    invalid = replace(confirmation, authority_votes=[
        replace(confirmation.authority_votes[0], signature="bad"),
        *confirmation.authority_votes[1:]])
    assert client.handle_confirmation(invalid) is False
    assert client.accounts[confirmation.transfer_order.recipient].balance == 0
    assert not client.accepted_confirmation_ids


def test_remote_recipient_still_uses_dtn_delivery():
    _client, confirmation = local_certificate()
    runtime = MeshPayRuntime.__new__(MeshPayRuntime)
    runtime.trace = None
    runtime.authorities = [SimpleNamespace(name="auth1")]
    events, enqueued = [], []
    runtime.record_event = lambda event: events.append(event)
    runtime.enqueue_payload = lambda **kwargs: enqueued.append(kwargs)

    def unexpected_local_acceptance(_confirmation):
        raise AssertionError("remote recipient must not be accepted on the sender station")

    src = SimpleNamespace(name="sta9", handle_confirmation=unexpected_local_acceptance)
    runtime.route_outgoing_object(src, confirmation)

    assert [event["event"] for event in events] == ["confirmation_created"]
    assert sorted(row["dst_name"] for row in enqueued) == ["auth1", "sta3"]
