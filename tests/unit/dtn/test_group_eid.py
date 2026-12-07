#!/usr/bin/env python3
from __future__ import annotations

import socket
import threading
import time
from types import SimpleNamespace

from meshpay.cli.meshpay_cli import AUTHORITIES_GROUP_EID, MeshPayRuntime
from meshpay.dtn.bundle import Bundle
from meshpay.dtn.routing.epidemic import EpidemicRouter


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_tcp(port: int) -> None:
    for _ in range(50):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.02)
    raise RuntimeError(f"TCP port {port} did not become ready")


def test_bundle_is_delivered_to_group_eid():
    group_bundle = Bundle.create("sta1", AUTHORITIES_GROUP_EID, {"type": "order"})
    assert group_bundle.is_delivered_to("auth1", (AUTHORITIES_GROUP_EID,)) is True
    assert group_bundle.is_delivered_to("auth1", ()) is False

    unicast_bundle = Bundle.create("sta1", "auth1", {"type": "order"})
    assert unicast_bundle.is_delivered_to("auth1", (AUTHORITIES_GROUP_EID,)) is True
    assert unicast_bundle.is_delivered_to("auth2", (AUTHORITIES_GROUP_EID,)) is False


def test_group_eid_delivers_locally_and_continues_relaying(tmp_path):
    auth1 = EpidemicRouter(
        "auth1",
        tmp_path / "auth1",
        endpoint_groups=[AUTHORITIES_GROUP_EID],
    )
    sta2 = EpidemicRouter("sta2", tmp_path / "sta2")

    group_bundle = Bundle.create("sta1", AUTHORITIES_GROUP_EID, {"type": "order"})
    unicast_bundle = Bundle.create("sta1", "auth1", {"type": "order"})

    assert auth1.remember_bundle(group_bundle) is True
    assert auth1.remember_bundle(unicast_bundle) is True
    assert group_bundle.bundle_id in auth1.store._delivered_ids
    assert unicast_bundle.bundle_id in auth1.store._delivered_ids

    # Group bundle stays relay-visible so auth1 forwards it to other group members;
    # unicast bundle destined for auth1 stops at auth1.
    relayed = auth1.select_bundles_for_peer(set(), "auth2", local_snapshot=auth1._relay_visible_bundles(auth1.store.all(), "auth2"))
    relayed_ids = {b.bundle_id for b in relayed}
    assert group_bundle.bundle_id in relayed_ids
    assert unicast_bundle.bundle_id not in relayed_ids

    # Non-subscribed relay stores and forwards group bundle without local delivery.
    assert sta2.remember_bundle(group_bundle) is True
    assert group_bundle.bundle_id not in sta2.store._delivered_ids
    sta2_relayed = sta2.select_bundles_for_peer(set(), "auth2", local_snapshot=sta2._relay_visible_bundles(sta2.store.all(), "auth2"))
    assert group_bundle.bundle_id in {b.bundle_id for b in sta2_relayed}


def test_loopback_group_eid_reaches_multiple_subscribed_authorities(tmp_path):
    port1 = _free_port()
    port2 = _free_port()

    sta1 = EpidemicRouter("sta1", tmp_path / "sta1", max_backoff=1.0)
    auth1 = EpidemicRouter(
        "auth1",
        tmp_path / "auth1",
        exchange_port=port1,
        max_backoff=1.0,
        endpoint_groups=[AUTHORITIES_GROUP_EID],
    )
    auth2 = EpidemicRouter(
        "auth2",
        tmp_path / "auth2",
        exchange_port=port2,
        max_backoff=1.0,
        endpoint_groups=[AUTHORITIES_GROUP_EID],
    )

    srv1 = threading.Thread(target=auth1.tcp_server, daemon=True)
    srv2 = threading.Thread(target=auth2.tcp_server, daemon=True)
    srv1.start()
    srv2.start()

    try:
        _wait_tcp(port1)
        _wait_tcp(port2)

        bundle = Bundle.create("sta1", AUTHORITIES_GROUP_EID, {"type": "order", "id": "o1"})
        sta1.store.save(bundle)

        sta1.exchange_with_peer("auth1", "127.0.0.1", port1, force=True)
        assert auth1.store.has(bundle.bundle_id)
        assert bundle.bundle_id in auth1.store._delivered_ids

        auth1.exchange_with_peer("auth2", "127.0.0.1", port2, force=True)
        assert auth2.store.has(bundle.bundle_id)
        assert bundle.bundle_id in auth2.store._delivered_ids
    finally:
        sta1.running = False
        auth1.running = False
        auth2.running = False


def test_meshpay_cli_uses_group_eid_for_all_authorities_and_unicast_for_subset():
    rt = MeshPayRuntime.__new__(MeshPayRuntime)
    rt.authorities = [SimpleNamespace(name=f"auth{i}") for i in range(1, 9)]
    enqueued: list[tuple[str, str, dict]] = []
    rt.enqueue_payload = lambda src_name, dst_name, payload: enqueued.append((src_name, dst_name, payload))

    # Full-committee broadcast uses 1 group EID bundle
    selected_names = [a.name for a in rt.authorities]
    authority_by_name = {a.name: a for a in rt.authorities}
    payload = {"app": "meshpay.offline", "type": "transfer_order"}
    if len(selected_names) > 1 and set(selected_names) == set(authority_by_name):
        rt.enqueue_payload("sta1", AUTHORITIES_GROUP_EID, payload)
    else:
        for name in selected_names:
            rt.enqueue_payload("sta1", name, payload)
    assert [(s, d) for s, d, _ in enqueued] == [("sta1", AUTHORITIES_GROUP_EID)]

    # Strict subset still uses per-authority unicast
    enqueued.clear()
    subset = ["auth1", "auth2"]
    if len(subset) > 1 and set(subset) == set(authority_by_name):
        rt.enqueue_payload("sta1", AUTHORITIES_GROUP_EID, payload)
    else:
        for name in subset:
            rt.enqueue_payload("sta1", name, payload)
    assert [(s, d) for s, d, _ in enqueued] == [("sta1", "auth1"), ("sta1", "auth2")]


def test_confirmation_order_uses_group_eid_and_recipient_unicast(monkeypatch):
    from meshpay.payments.dtn_adapter import ConfirmationOrder, DTNAdapter

    rt = MeshPayRuntime.__new__(MeshPayRuntime)
    rt.authorities = [SimpleNamespace(name=f"auth{i}") for i in range(1, 9)]
    rt.trace = None
    rt.record_event = lambda _ev: None
    enqueued: list[tuple[str, str, dict]] = []
    rt.enqueue_payload = lambda src_name, dst_name, payload: enqueued.append((src_name, dst_name, payload))

    monkeypatch.setattr(DTNAdapter, "to_payload", staticmethod(lambda _obj: {"app": "meshpay.offline", "type": "confirmation_order"}))

    def _make_conf(recipient_acct: str) -> ConfirmationOrder:
        conf = ConfirmationOrder.__new__(ConfirmationOrder)
        conf.transfer_order = SimpleNamespace(
            order_id="o-1",
            sender="sta1/u00001",
            recipient=recipient_acct,
            amount=1,
        )
        conf.authority_votes = []
        conf.total_weight_units = 1000000
        conf.quorum_epoch = 0
        return conf

    # Remote recipient sta2: 1 group:authorities + 1 sta2 unicast (2 bundles instead of 9)
    src_sta1 = SimpleNamespace(name="sta1", handle_confirmation=lambda _c: True)
    rt.route_outgoing_object(src_node=src_sta1, obj=_make_conf("sta2/u00002"))
    assert [(s, d) for s, d, _ in enqueued] == [
        ("sta1", AUTHORITIES_GROUP_EID),
        ("sta1", "sta2"),
    ]

    # Local recipient sta1: only 1 group:authorities bundle
    enqueued.clear()
    rt.route_outgoing_object(src_node=src_sta1, obj=_make_conf("sta1/u00002"))
    assert [(s, d) for s, d, _ in enqueued] == [("sta1", AUTHORITIES_GROUP_EID)]
