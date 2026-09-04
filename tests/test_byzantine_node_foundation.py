import pytest

from mn_wifi.node import Station

from meshpay.offline.byzantine_nodes import ByzantineAuthority, ByzantineClient
from meshpay.offline.crypto import verify_signature
from meshpay.offline.nodes.authority import Authority
from meshpay.offline.nodes.client import Client


COMMITTEE = ["auth1", "auth2", "auth3", "auth4"]


@pytest.fixture(autouse=True)
def no_mininet_shell(monkeypatch):
    """Node logic unit tests must not launch Mininet shell processes."""
    monkeypatch.setattr(Station, "__init__", lambda self, name, **params: None)


def _client(cls, tmp_path, name="sta1", profile=None):
    kwargs = {}
    if cls is ByzantineClient:
        kwargs["byzantine_profile"] = profile or {"behavior": "double_spend"}
    return cls(
        name=name,
        committee=COMMITTEE,
        initial_balance=100,
        weight_state_path=tmp_path / f"{name}-{cls.__name__}-weights.json",
        **kwargs,
    )


def _authority(cls, tmp_path, name="auth1", profile=None):
    kwargs = {}
    if cls is ByzantineAuthority:
        kwargs["byzantine_profile"] = profile or {"behavior": "silent"}
    return cls(
        name=name,
        committee=COMMITTEE,
        initial_balances={"sta1": 100, "sta2": 100},
        weight_state_path=tmp_path / f"{name}-{cls.__name__}-weights.json",
        **kwargs,
    )


def test_byzantine_client_foundation_preserves_honest_payment_creation(tmp_path):
    honest = _client(Client, tmp_path)
    byzantine = _client(ByzantineClient, tmp_path)
    honest_order = honest.pay("sta2", 1)
    byzantine_order = byzantine.pay("sta2", 1)
    for order in (honest_order, byzantine_order):
        assert order.sender == "sta1"
        assert order.recipient == "sta2"
        assert order.amount == 1
        assert order.sequence_number == 1
        assert verify_signature(order.sender, order.signing_dict(), order.signature)
    assert byzantine.is_byzantine is True
    assert byzantine.byzantine_events[0]["event"] == "byzantine_node_initialized"


def test_byzantine_authority_foundation_preserves_honest_validation(tmp_path):
    sender = _client(Client, tmp_path, name="sta1")
    order = sender.pay("sta2", 1)
    honest = _authority(Authority, tmp_path, name="auth1")
    byzantine = _authority(
        ByzantineAuthority,
        tmp_path,
        name="auth2",
        profile={"behavior": "honest"},
    )
    assert honest.handle_transfer(order) is not None
    signed = byzantine.handle_transfer(order)
    assert signed is not None
    assert signed.authority_vote.authority == "auth2"
    assert byzantine.is_byzantine is True


def test_client_hooks_are_narrow_and_overridable(tmp_path):
    class HookClient(Client):
        def _after_transfer_created(self, order):
            self.hook_order = order
            return order

        def _allow_confirmation_creation(self, order, signed_transfers):
            return False

    client = _client(HookClient, tmp_path)
    order = client.pay("sta2", 1)
    assert client.hook_order is order


def test_authority_hooks_can_withhold_without_weakening_validation(tmp_path):
    class WithholdingAuthority(Authority):
        def _allow_transfer_response(self, order):
            self.withheld = order
            return False

    sender = _client(Client, tmp_path)
    order = sender.pay("sta2", 1)
    authority = _authority(WithholdingAuthority, tmp_path)
    assert authority.handle_transfer(order) is None
    assert authority.withheld is order
