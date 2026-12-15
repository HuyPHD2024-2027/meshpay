"""Exact compact-JSON message sizes for declared payment fixtures."""
from __future__ import annotations
import hashlib
import json
import time
from uuid import UUID
from meshpay.dtn.bundle import Bundle
from meshpay.dtn.wire import _encode_message
from meshpay.payments.types.transaction import AuthorityVote, ConfirmationOrder, SignedTransferOrder, TransferOrder

def predict_summary_vector_bytes(
    k: int,
    node_name: str = "sta1",
    wire_encoding: str = "compact_json",
) -> int:
    """Exact historical summary-vector fixture size with *k* IDs (not receipt-history framing)."""
    msg = {
        "type": "summary",
        "node": node_name,
        "epoch": "0123456789abcdef0123456789abcdef",
        "ids": [f"{i:024x}" for i in range(k)],
        "store_count": k,
        "summary_complete": True,
        "routing": {},
    }
    return len(_encode_message(msg, wire_encoding=wire_encoding).encode("utf-8"))

def build_reference_messages(
    *,
    seed_hex: str = "ab" * 64,
    committee_digest: str = "cd" * 8,
    summary_k: int = 10,
    wire_encoding: str = "compact_json",
) -> dict:
    """Construct canonical MeshPay messages and exact encoded wire sizes."""
    t0 = 1794570000.123456
    # Use a fresh 10-digit.6-digit float for Bundle.created_at so live BundleStore
    # runs never prune the bundle as expired while keeping exact 17-char JSON size.
    live_created_at = float(f"{int(time.time())}.123456")

    oid_to = UUID("11111111-2222-4333-8444-555555555551")
    oid_sto = UUID("11111111-2222-4333-8444-555555555552")
    oid_co = UUID("11111111-2222-4333-8444-555555555553")

    transfer = TransferOrder(
        order_id=oid_to,
        sender="sta1/u00001",
        recipient="sta3/u00001",
        amount=10,
        sequence_number=1,
        timestamp=t0,
        signature=seed_hex,
    )
    transfer_for_sto = TransferOrder(
        order_id=oid_sto,
        sender="sta1/u00001",
        recipient="sta3/u00001",
        amount=10,
        sequence_number=1,
        timestamp=t0,
        signature=seed_hex,
    )
    transfer_for_co = TransferOrder(
        order_id=oid_co,
        sender="sta1/u00001",
        recipient="sta3/u00001",
        amount=10,
        sequence_number=1,
        timestamp=t0,
        signature=seed_hex,
    )
    vote = AuthorityVote(
        authority="auth1",
        signature=seed_hex,
        epoch=0,
        weight_units=1250,
        total_weight_units=10000,
        committee_digest=committee_digest,
    )
    signed = SignedTransferOrder(
        order_id=oid_sto,
        transfer_order=transfer_for_sto,
        authority_vote=vote,
        timestamp=t0,
    )
    votes6 = [
        AuthorityVote(
            authority=f"auth{i}",
            signature=seed_hex,
            epoch=0,
            weight_units=1250,
            total_weight_units=10000,
            committee_digest=committee_digest,
        )
        for i in range(1, 7)
    ]
    confirmation = ConfirmationOrder(
        order_id=oid_co,
        transfer_order=transfer_for_co,
        authority_votes=votes6,
        timestamp=t0,
        quorum_epoch=0,
        total_weight_units=10000,
        committee_digest=committee_digest,
    )

    def _make_bundle(src: str, dst: str, payload: dict) -> Bundle:
        raw = json.dumps(
            {"src": src, "dst": dst, "payload": payload, "created_at": live_created_at},
            sort_keys=True,
        ).encode("utf-8")
        return Bundle(
            bundle_id=hashlib.sha256(raw).hexdigest()[:24],
            src=src,
            dst=dst,
            payload=payload,
            created_at=live_created_at,
            ttl=120.0,
            hops=[src],
            size_bytes=len(json.dumps(payload).encode("utf-8")),
        )

    b_to = _make_bundle("sta1", "auth1", transfer.to_dtn_payload())
    b_sto = _make_bundle("auth1", "sta1", signed.to_dtn_payload())
    b_co = _make_bundle("sta1", "sta3", confirmation.to_dtn_payload())

    def wire_len(msg: dict) -> int:
        return len(_encode_message(msg, wire_encoding=wire_encoding).encode("utf-8"))

    sv_msg = {
        "type": "summary",
        "node": "sta1",
        "epoch": "0123456789abcdef0123456789abcdef",
        "ids": [f"{i:024x}" for i in range(summary_k)],
        "store_count": summary_k,
        "summary_complete": True,
        "routing": {},
    }
    sv_b_msg = {
        "type": "summary",
        "node": "sta2",
        "epoch": "fedcba9876543210fedcba9876543210",
        "ids": [f"{i:024x}" for i in range(summary_k)],
        "store_count": summary_k,
        "summary_complete": True,
        "routing": {},
    }
    empty_batch = {"type": "bundle_batch", "bundles": []}
    mixed_batch = {
        "type": "bundle_batch",
        "bundles": [b_to.to_dict(), b_sto.to_dict(), b_co.to_dict()],
        "ack_ids": [],
    }
    ack_msg = {"type": "exchange_ack", "ids": [b_to.bundle_id, b_sto.bundle_id, b_co.bundle_id]}

    return {
        "wire_encoding": wire_encoding,
        "summary_k": summary_k,
        "bundles": {
            "transfer_order": b_to,
            "signed_transfer_order": b_sto,
            "confirmation_order": b_co,
        },
        "wire_bytes": {
            "summary_vector": wire_len(sv_msg),
            "sv_b_plus_empty_batch": wire_len(sv_b_msg) + wire_len(empty_batch),
            "transfer_order": wire_len({"type": "bundle_batch", "bundles": [b_to.to_dict()]}),
            "signed_transfer_order": wire_len({"type": "bundle_batch", "bundles": [b_sto.to_dict()]}),
            "confirmation_order": wire_len({"type": "bundle_batch", "bundles": [b_co.to_dict()]}),
            "mixed_batch": wire_len(mixed_batch),
            "exchange_ack": wire_len(ack_msg),
        },
    }
