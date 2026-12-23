"""Offline unit tests for the four-pillar QAE quorum policy."""

from __future__ import annotations

import time
from uuid import uuid4

from meshpay.dtn.bundle import Bundle
from meshpay.dtn.quorum_policy import verify_confirmation_certificate
from meshpay.dtn.routing.epidemic import EpidemicRouter
from meshpay.dtn.store import BundleStore


def _req_bundle(order_id: str, sender: str = "sta1", created_at: float | None = None, seq: int = 1) -> Bundle:
    ts = time.time() if created_at is None else created_at
    b = Bundle.create(
        src=sender,
        dst="authorities",
        payload={
            "app": "meshpay.offline",
            "type": "transfer_order",
            "v": 3,
            "data": {
                "i": order_id,
                "s": sender,
                "r": "sta2",
                "a": 1,
                "q": seq,
                "t": ts,
                "g": f"sig-{sender}",
            },
        },
        ttl=900.0,
    )
    b.created_at = ts
    return b


def _approval_bundle(
    order_id: str,
    authority: str,
    requester: str = "sta1",
    weight_units: int = 125000,
    total_weight_units: int = 1000000,
    epoch: int = 0,
    created_at: float | None = None,
) -> Bundle:
    ts = time.time() if created_at is None else created_at
    b = Bundle.create(
        src=authority,
        dst=requester,
        payload={
            "app": "meshpay.offline",
            "type": "signed_transfer_order",
            "v": 3,
            "data": {
                "i": order_id,
                "v": {
                    "a": authority,
                    "g": f"sig-{authority}-{order_id}",
                    "e": epoch,
                    "w": weight_units,
                    "n": total_weight_units,
                    "c": "digest",
                },
                "t": ts,
            },
        },
        ttl=900.0,
    )
    b.created_at = ts
    return b


def _cert_bundle(
    order_id: str,
    authorities: list[str],
    requester: str = "sta1",
    weight_units: int = 125000,
    total_weight_units: int = 1000000,
    epoch: int = 0,
    sig_override: str | None = None,
) -> Bundle:
    votes = [
        {
            "a": auth,
            "g": sig_override if sig_override is not None else f"sig-{auth}-{order_id}",
            "e": epoch,
            "w": weight_units,
            "n": total_weight_units,
            "c": "digest",
        }
        for auth in authorities
    ]
    return Bundle.create(
        src=requester,
        dst="sta2",
        payload={
            "app": "meshpay.offline",
            "type": "confirmation_order",
            "v": 3,
            "data": {
                "i": order_id,
                "s": requester,
                "r": "sta2",
                "a": 1,
                "q": 1,
                "v": votes,
                "t": time.time(),
                "e": epoch,
                "n": total_weight_units,
                "c": "digest",
            },
        },
        ttl=900.0,
    )


def test_off_policy_preserves_unmerged_baseline(tmp_path):
    store = BundleStore(tmp_path / "s", max_bundles=16, quorum_policy="off")
    oid = uuid4().hex
    assert store.save(_req_bundle(oid, "sta1"))
    for i in range(1, 9):
        assert store.save(_approval_bundle(oid, f"auth{i}", "sta1"))
    # Unmerged baseline consumes 9 separate bundle slots.
    assert len(store.ids()) == 9
    assert store.diagnostics["qae_merges"] == 0


def test_qae_merge_collapses_9_bundles_into_1_slot_at_b16(tmp_path):
    store = BundleStore(tmp_path / "s", max_bundles=16, quorum_policy="full", node="sta16")
    # 16 active requests × (1 request + 8 distinct approvals) = 144 bundles -> 16 logical slots!
    for idx in range(1, 17):
        oid = uuid4().hex
        sender = f"sta{idx}"
        assert store.save(_req_bundle(oid, sender))
        for a in range(1, 9):
            assert store.save(_approval_bundle(oid, f"auth{a}", sender))
    assert store._logical_slot_count_unlocked() == 16
    assert len(store.ids()) == 144
    assert store.diagnostics["capacity_drops"] == 0
    assert store.diagnostics["qae_merges"] == 16 * 8


def test_qae_prune_rejects_forged_antipacket_while_unauth_vaccine_falls_for_it(tmp_path):
    oid = uuid4().hex
    req = _req_bundle(oid, "sta1")

    # 1. Forged certificate: empty signature or < 2/3 weight (only 2 of 8 signers)
    forged_empty = _cert_bundle(oid, [f"auth{i}" for i in range(1, 7)], sig_override="")
    forged_low_w = _cert_bundle(oid, ["auth1", "auth2"])
    forged_dup = _cert_bundle(oid, ["auth1"] * 6)
    assert not verify_confirmation_certificate(forged_empty)
    assert not verify_confirmation_certificate(forged_low_w)
    assert not verify_confirmation_certificate(forged_dup)

    # Full QAE rejects forged anti-packets and preserves honest request
    qae_store = BundleStore(tmp_path / "qae", max_bundles=16, quorum_policy="full", node="sta16")
    assert qae_store.save(req)
    assert not qae_store.save(forged_empty)
    assert not qae_store.save(forged_low_w)
    assert qae_store.has(req.bundle_id)
    assert qae_store.diagnostics["qae_rejected_forged_prunes"] == 2

    # Unauthenticated VACCINE deletes the honest request on forged cert!
    vac_store = BundleStore(tmp_path / "vac", max_bundles=16, quorum_policy="unauth_vaccine", node="sta16")
    assert vac_store.save(req)
    assert vac_store.save(forged_low_w)
    assert not vac_store.has(req.bundle_id)

    # Valid 6-of-8 certificate prunes in QAE and suppresses re-infection
    valid_cert = _cert_bundle(oid, [f"auth{i}" for i in range(1, 7)])
    assert verify_confirmation_certificate(valid_cert)
    assert qae_store.save(valid_cert)
    assert not qae_store.has(req.bundle_id)
    assert qae_store.has(valid_cert.bundle_id)
    assert qae_store.diagnostics["qae_verified_prunes"] == 1
    assert not qae_store.save(_approval_bundle(oid, "auth7", "sta1"))
    assert qae_store.diagnostics["qae_tombstone_suppressions"] == 1


def test_qae_evict_protects_under_quota_honest_clients_from_byzantine_flood(tmp_path):
    store = BundleStore(tmp_path / "s", max_bundles=16, quorum_policy="full", node="sta16")
    now = time.time()
    # One honest request from sta1 (under quota)
    honest_oid = uuid4().hex
    honest_req = _req_bundle(honest_oid, "sta1", created_at=now - 10.0)
    assert store.save(honest_req)

    # Byzantine sta2 floods 20 pre-signed requests (each with 2 colluding approvals)
    for seq in range(1, 21):
        oid = uuid4().hex
        store.save(_req_bundle(oid, "sta2", created_at=now + seq * 0.01, seq=seq))
        store.save(_approval_bundle(oid, "auth1", "sta2", created_at=now + seq * 0.01))
        store.save(_approval_bundle(oid, "auth2", "sta2", created_at=now + seq * 0.01))

    # Honest sta1's slot must survive because sta2 is over its fair-share quota!
    assert store.has(honest_req.bundle_id)
    assert store.diagnostics["qae_fair_share_evictions"] > 0


def test_qae_forward_ranks_direct_cert_req_and_missing_weight(tmp_path):
    router = EpidemicRouter(
        node="sta16",
        store_path=tmp_path / "r",
        max_bundles_per_exchange=10,
        max_store_bundles=32,
        quorum_policy="full",
        quorum_deadline=60.0,
    )
    now = time.time()
    oid_a = uuid4().hex
    oid_b = uuid4().hex
    b_req = _req_bundle(oid_a, "sta1", created_at=now - 5.0)
    b_direct = _approval_bundle(oid_a, "auth1", requester="sta5", created_at=now - 2.0)
    b_heavy = _approval_bundle(oid_b, "auth2", requester="sta3", weight_units=250000, created_at=now - 1.0)
    b_light = _approval_bundle(oid_b, "auth3", requester="sta3", weight_units=100000, created_at=now - 3.0)
    b_expired = _approval_bundle(uuid4().hex, "auth4", requester="sta4", created_at=now - 120.0)
    for b in (b_light, b_expired, b_heavy, b_req, b_direct):
        assert router.store.save(b)

    selected = router.select_bundles_for_peer(set(), "sta5", local_snapshot=router.store.all())
    ids = [b.bundle_id for b in selected]
    # Direct to sta5 first, then live request, then heavy approval, then light approval, expired last.
    assert ids.index(b_direct.bundle_id) == 0
    assert ids.index(b_req.bundle_id) == 1
    assert ids.index(b_heavy.bundle_id) < ids.index(b_light.bundle_id)
    assert ids[-1] == b_expired.bundle_id


def test_malformed_payload_falls_back_cleanly(tmp_path):
    store = BundleStore(tmp_path / "s", max_bundles=4, quorum_policy="full", node="sta1")
    b = Bundle.create(src="sta2", dst="sta3", payload={"unexpected": [1, 2, 3]}, ttl=300.0)
    assert store.save(b)
    assert store.has(b.bundle_id)


def test_real_compact_confirmation_order_round_trip(tmp_path):
    from uuid import UUID
    from meshpay.payments.types.transaction import (
        AuthorityVote,
        ConfirmationOrder,
        SignedTransferOrder,
        TransferOrder,
    )

    oid = uuid4()
    order = TransferOrder(
        order_id=oid,
        sender="sta1/u00001",
        recipient="sta2/u00002",
        amount=1,
        sequence_number=1,
        timestamp=time.time(),
        signature="sig-sender",
        epoch=0,
    )
    votes = [
        AuthorityVote(
            authority=f"auth{i}",
            signature=f"sig-auth{i}",
            epoch=0,
            weight_units=125000,
            total_weight_units=1000000,
            committee_digest="digest",
        )
        for i in range(1, 7)
    ]
    conf = ConfirmationOrder(
        order_id=oid,
        transfer_order=order,
        authority_votes=votes,
        timestamp=time.time(),
        quorum_epoch=0,
        total_weight_units=1000000,
        committee_digest="digest",
    )
    req_b = Bundle.create(src="sta1", dst="authorities", payload=order.to_dtn_payload())
    conf_b = Bundle.create(src="sta1", dst="sta2", payload=conf.to_dtn_payload())
    late_approval = SignedTransferOrder(
        order_id=UUID(oid.hex),
        transfer_order=order,
        authority_vote=AuthorityVote("auth7", "sig-auth7", 0, 125000, 1000000, "digest"),
        timestamp=time.time(),
    )
    late_b = Bundle.create(src="auth7", dst="sta1", payload=late_approval.to_dtn_payload())

    assert verify_confirmation_certificate(conf_b)
    store = BundleStore(tmp_path / "s", max_bundles=16, quorum_policy="full", node="sta16")
    assert store.save(req_b)
    assert store.save(conf_b)
    assert not store.has(req_b.bundle_id)
    assert store.has(conf_b.bundle_id)
    assert store.diagnostics["qae_verified_prunes"] == 1
    assert store.diagnostics["qae_rejected_forged_prunes"] == 0
    assert not store.save(late_b)
    assert store.diagnostics["qae_tombstone_suppressions"] == 1


def test_live_under_quota_honest_request_admitted_and_certs_do_not_starve_slots(tmp_path):
    store = BundleStore(tmp_path / "s", max_bundles=8, quorum_policy="full", node="sta16")
    now = time.time()
    # Fill 6 slots with old transit confirmation_orders and 2 slots with active requests
    for i in range(6):
        oid = uuid4().hex
        assert store.save(_cert_bundle(oid, [f"auth{a}" for a in range(1, 7)], requester=f"sta{i+1}"))
    r1 = _req_bundle(uuid4().hex, "sta7", created_at=now)
    r2 = _req_bundle(uuid4().hex, "sta8", created_at=now)
    assert store.save(r1)
    assert store.save(r2)

    # A new live, under-quota honest request from sta9 MUST be admitted (evicting old transit cert, not rejecting!)
    r3 = _req_bundle(uuid4().hex, "sta9", created_at=now + 1.0)
    assert store.save(r3)
    assert store.has(r3.bundle_id)
    assert store.diagnostics["qae_admission_rejects"] == 0
