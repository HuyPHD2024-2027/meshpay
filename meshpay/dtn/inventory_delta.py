"""Exact summary compression, scoped to one ordered TCP stream.

A new stream always starts with a full snapshot. Receipts and routing metadata
are independent of this codec. A bad delta aborts the exchange rather than
using an incomplete inventory; reconnecting automatically restores full state.
"""
import hashlib
import json
import os

MODE = "exact_delta_v1"


def _digest(ids):
    return hashlib.sha256(json.dumps(sorted(ids), separators=(",", ":")).encode()).hexdigest()


class InventoryCodec:
    def __init__(self):
        self.sent = None
        self.received = None
        self.peer_supports = False

    def encode(self, summary):
        result = dict(summary)
        if os.environ.get("MESHPAY_DTN_INCREMENTAL_INVENTORY", "0") != "1":
            return result
        ids = set(summary["ids"])
        identity = (summary["node"], summary["epoch"])
        digest = _digest(ids)
        result["inventory_delta_supported"] = True
        result["inventory_digest"] = digest
        if self.peer_supports and self.sent is not None and self.sent[0] == identity:
            _, old, base = self.sent
            candidate = dict(result, inventory_mode=MODE, ids=sorted(ids - old),
                             removed_ids=sorted(old - ids), inventory_base_digest=base)
            if len(json.dumps(candidate, separators=(",", ":"))) < len(json.dumps(result, separators=(",", ":"))):
                result = candidate
        self.sent = (identity, ids, digest)
        return result

    def decode(self, summary):
        result = dict(summary)
        identity = (summary.get("node"), summary.get("epoch"))
        self.peer_supports = summary.get("inventory_delta_supported") is True
        if not self.peer_supports and summary.get("inventory_mode") != MODE:
            self.received = None
            return result
        ids = set(summary.get("ids", []))
        if summary.get("inventory_mode") == MODE:
            if self.received is None or self.received[0] != identity or self.received[2] != summary.get("inventory_base_digest"):
                raise ConnectionError("inventory delta base missing or mismatched")
            old = self.received[1]
            removed = set(summary.get("removed_ids", []))
            if not removed <= old or ids & (old - removed):
                raise ConnectionError("invalid inventory delta")
            ids = (old - removed) | ids
        digest = _digest(ids)
        if self.peer_supports or summary.get("inventory_mode") == MODE:
            if digest != summary.get("inventory_digest") or len(ids) != summary.get("store_count"):
                raise ConnectionError("inventory digest or count mismatch")
        if summary.get("summary_complete") is True:
            self.received = (identity, ids, digest)
        else:
            self.received = None
        result["ids"] = sorted(ids)
        if result.get("inventory_mode") == MODE:
            result["inventory_mode"] = "exact_inventory_v1"
        return result


def stream_codec(writer):
    codec = getattr(writer, "_meshpay_inventory_codec", None)
    if codec is None:
        codec = InventoryCodec()
        writer._meshpay_inventory_codec = codec
    return codec
