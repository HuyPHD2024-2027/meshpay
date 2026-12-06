"""Observational payment evidence; this adapter never changes protocol decisions."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import threading
import time

from meshpay.telemetry.tracing import EventWriter, TraceContext
from meshpay.payments.crypto import verify_signature
from meshpay.payments.quorum import verify_authority_vote
from meshpay.payments.types.transaction import TransferOrder, SignedTransferOrder, ConfirmationOrder


class ProtocolTrace:
    def __init__(self, directory: Path, *, scenario_id: str, seed: int, roles: dict[str, str],
                 byzantine_authorities=()):
        self.directory = Path(directory)
        self.roles = dict(roles)
        self.byzantine_authorities = set(byzantine_authorities)
        self.writer = EventWriter(self.directory / "payments.jsonl",
                                  TraceContext(scenario_id, seed, "runtime", "coordinator", "runtime"))
        self._lock = threading.RLock()
        self._votes = {}
        self._orders = {}
        self._schedule = None
        self._traffic_ended_at = None
        self.writer.emit({"event": "trace_started", "mode": "observational",
                          "clock_model": "host_wall_time_and_monotonic_ns"})

    def emit(self, event: dict, node: str = "runtime") -> dict:
        record = dict(event)
        observed_at = record.get("time", time.time())
        phase = "warmup"
        if self._schedule is not None:
            elapsed = observed_at - self._schedule["started_at"]
            phase = "benign" if self._schedule["attack"] == "none" else (
                "before" if elapsed < self._schedule["tpre"] else
                "during" if elapsed < self._schedule["tpre"] + self._schedule["tatk"] else "after")
        if self._traffic_ended_at is not None and observed_at >= self._traffic_ended_at:
            phase = "drain"
        record.setdefault("phase", phase)
        record["node"] = node
        record["node_role"] = self.roles.get(node, "coordinator" if node == "runtime" else "unknown")
        return self.writer.emit(record)

    def legacy(self, event: dict) -> None:
        # Canonical evidence for these stages is recorded with full signed objects.
        if event["event"] in {"payment_created", "authority_signed_transfer", "confirmation_created"}:
            return
        if event["event"] == "payment_submission_finished":
            self._traffic_ended_at = event["time"]
        node = event.get("node") or event.get("authority") or event.get("src") or event.get("sender_host") or "runtime"
        self.emit(event, node)

    def configure_schedule(self, **schedule):
        self._schedule = dict(schedule)
        self.emit({"event": "traffic_window_configured", **schedule})

    def protocol(self, name: str, node, obj, *, accepted_by_collector: bool | None = None,
                 observed_at: float | None = None, hops: list[str] | None = None) -> None:
        order = obj if isinstance(obj, TransferOrder) else obj.transfer_order
        epoch = obj.authority_vote.epoch if isinstance(obj, SignedTransferOrder) else (
            obj.quorum_epoch if isinstance(obj, ConfirmationOrder) else order.epoch)
        registry = getattr(node, "weight_registry", None)
        snapshot = registry.snapshot_for_epoch(epoch) if registry is not None else None
        record = {
            "event": name, "order_id": str(order.order_id), "payer": order.sender,
            "sequence": order.sequence_number, "epoch": epoch, "message_type": type(obj).__name__,
            "object": obj.to_dict(), "committee_descriptor": asdict(snapshot) if snapshot else None,
            "payer_signature_valid": verify_signature(order.sender, order.signing_dict(), order.signature),
        }
        if observed_at is not None:
            record["time"] = observed_at
        if hops is not None:
            record["hops"] = list(hops)
        with self._lock:
            if name == "payment_created":
                self._orders.setdefault(str(order.order_id), order.signing_dict())
            record["matches_created_order"] = self._orders.get(str(order.order_id)) == order.signing_dict()
        if snapshot:
            record["quorum_threshold_units"] = 2 * snapshot.total_weight_units // 3 + 1
        if isinstance(obj, SignedTransferOrder):
            vote = obj.authority_vote
            record.update(authority=vote.authority, authority_weight_units=vote.weight_units,
                          collector=order.sender.split("/", 1)[0],
                          signature_valid=bool(snapshot and verify_authority_vote(order, vote, snapshot)),
                          accepted_by_collector=accepted_by_collector)
        self.emit(record, node.name)
        if (isinstance(obj, SignedTransferOrder) and name == "signed_transfer_order_delivered_to_collector"
                and record["signature_valid"] and record["payer_signature_valid"]
                and record["matches_created_order"] and accepted_by_collector is True):
            key = (str(order.order_id), epoch, node.name)
            with self._lock:
                votes = self._votes.setdefault(key, {})
                votes.setdefault(obj.authority_vote.authority, obj.authority_vote.weight_units)
                self.emit({"event": "quorum_progress", "order_id": str(order.order_id), "payer": order.sender,
                           "sequence": order.sequence_number, "epoch": epoch, "signers": sorted(votes),
                           "collected_weight_units": sum(votes.values()),
                           "correct_weight_units": sum(w for a, w in votes.items() if a not in self.byzantine_authorities),
                           "total_weight_units": snapshot.total_weight_units,
                           "quorum_threshold_units": 2 * snapshot.total_weight_units // 3 + 1,
                           "basis": "verified_matching_approval_received",
                           "accepted_by_collector": accepted_by_collector,
                           "acceptance_decision_snapshot_is_atomic": False}, node.name)

    def injection(self, bundle, *, stored: bool) -> None:
        self.emit({"event": "bundle_injected", "bundle_id": bundle.bundle_id, "src": bundle.src,
                   "dst": bundle.dst, "bundle": bundle.to_dict(), "stored": stored,
                   "injection_started_at": bundle.created_at, "injection_ack_at": time.time(),
                   "time_basis": "control_ack_receipt_not_exact_store_arrival"}, bundle.src)
        items = bundle.payload.get("data", {}).get("items", []) if bundle.payload.get("type") == "payload_batch" else [bundle.payload]
        for item in items:
            if item.get("type") == "transfer_order":
                order = TransferOrder.from_dtn_payload(item)
                self.emit({"event": "transfer_order_injected", "order_id": str(order.order_id),
                           "payer": order.sender, "sequence": order.sequence_number, "epoch": order.epoch,
                           "bundle_id": bundle.bundle_id, "dst": bundle.dst, "stored": stored}, bundle.src)

    def close(self):
        self.emit({"event": "trace_ended"})
        self.writer.close()
