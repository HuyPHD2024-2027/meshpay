"""Passive bundle-attempt/receipt observations, separate from routing policy."""

from __future__ import annotations

from pathlib import Path
import threading
import time
from uuid import uuid4

from meshpay.telemetry.tracing import EventWriter, TraceContext


class TransportTrace:
    def __init__(self, path: Path, context: TraceContext):
        self.writer = EventWriter(path, context)
        self.node = context.node
        self._lock = threading.RLock()
        self.pending = {}
        self.writer.emit({"event": "trace_started", "contact_layer": "transport",
                          "physical_one_hop_verified": False})

    def record_event(self, event):
        result = self.writer.emit(event)
        if event.get("event") in {"exchange_failed", "contact_missed", "incoming_contact_missed", "peer_session_closed"}:
            self.fail_pending(event.get("event"), peer=event.get("peer"))
        return result

    def begin_batch(self, peer, bundles):
        exchange_id = uuid4().hex
        started_at = time.time()
        with self._lock:
            self.pending[exchange_id] = (peer, tuple(bundles), started_at)
        self.writer.emit({"event": "contact_started", "contact_id": exchange_id,
                          "peer": peer, "direction": "local_to_peer", "contact_layer": "transport",
                          "physical_one_hop_verified": False, "started_at": started_at,
                          "basis": "outgoing_tcp_exchange_window"})
        for bundle in bundles:
            self.writer.emit({"event": "bundle_forward_attempted", "exchange_id": exchange_id,
                              "peer": peer, "bundle_id": bundle.bundle_id, "src": bundle.src,
                              "dst": bundle.dst, "created_at": bundle.created_at, "ttl": bundle.ttl,
                              "size_bytes": bundle.size_bytes})
        return exchange_id

    def acknowledge(self, peer, exchange_id, bundle_ids):
        with self._lock:
            pending = self.pending.pop(exchange_id, None)
        if pending is None:
            self.writer.emit({"event": "trace_ack_unmatched", "peer": peer, "exchange_id": exchange_id})
            return
        expected_peer, bundles, start = pending
        if peer != expected_peer:
            raise ValueError("trace acknowledgement peer mismatch")
        acknowledged = set(bundle_ids)
        ended_at = time.time()
        acknowledged_bytes = sum(bundle.size_bytes for bundle in bundles if bundle.bundle_id in acknowledged)
        elapsed_s = max(ended_at - start, 0.0)
        for bundle in bundles:
            success = bundle.bundle_id in acknowledged
            self.writer.emit({"event": "bundle_forward_succeeded" if success else "bundle_forward_failed",
                              "exchange_id": exchange_id, "peer": peer, "bundle_id": bundle.bundle_id,
                              "basis": "peer_acknowledgement", "application_acceptance": False,
                              "reason": "peer_acknowledged" if success else "bundle_not_acknowledged"})
        self.writer.emit({"event": "contact_ended", "contact_id": exchange_id, "peer": peer,
                          "started_at": start, "ended_at": ended_at, "contact_layer": "transport",
                          "physical_one_hop_verified": False, "exchange_acknowledged": True,
                          "acknowledged_bundle_count": sum(b.bundle_id in acknowledged for b in bundles),
                          "acknowledged_payload_bytes": acknowledged_bytes,
                          "achieved_payload_goodput_bytes_per_second": acknowledged_bytes / elapsed_s if elapsed_s > 0 else None,
                          "measurement_basis": "peer_acknowledged_bundle_payload_over_exchange_window"})

    def fail_pending(self, reason: str, *, peer: str | None = None):
        with self._lock:
            pending = {key: value for key, value in self.pending.items() if peer is None or value[0] == peer}
            self.pending = {key: value for key, value in self.pending.items() if key not in pending}
        for exchange_id, (peer, bundles, start) in pending.items():
            for bundle in bundles:
                self.writer.emit({"event": "bundle_forward_failed", "exchange_id": exchange_id,
                                  "peer": peer, "bundle_id": bundle.bundle_id, "reason": reason,
                                  "delivery_outcome": "unknown_without_ack"})
            self.writer.emit({"event": "contact_ended", "contact_id": exchange_id, "peer": peer,
                              "started_at": start, "ended_at": time.time(), "contact_layer": "transport",
                              "physical_one_hop_verified": False, "exchange_acknowledged": False,
                              "acknowledged_payload_bytes": None,
                              "achieved_payload_goodput_bytes_per_second": None,
                              "measurement_basis": "delivery_unknown_without_peer_acknowledgement"})
