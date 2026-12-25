#!/usr/bin/env python3

from __future__ import annotations

from dataclasses import replace
import heapq
import json
import os
import threading
import time
from pathlib import Path
from typing import Iterable, List, Optional

from meshpay.dtn.bundle import Bundle
from meshpay.dtn.quorum_policy import (
    QuorumPolicy,
    QuorumStateSlot,
    extract_meta,
    verify_confirmation_certificate,
)


_METRIC_EVENTS = {
    "created",
    "received",
    "delivered",
    "exchange",
    "incoming_exchange",
    "exchange_failed",
    "exchange_deferred",
    "contact_missed",
    "incoming_contact_missed",
}


def _env_true(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class BundleStore:
    """In-memory DTN bundle store with optional cold-path metrics logs.

    Hot-path benchmark operation is in memory plus IPC sockets:
      - bundle injection enters the running daemon through a Unix control socket
      - delivered payment payloads are emitted through a Unix delivery socket

    No bundle JSON files are persisted and there is no inbox.jsonl polling in
    this version.  ``events.jsonl`` and ``delivered.log`` remain optional debug
    outputs only, controlled by environment variables.
    """

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        max_events: int = 0,
        max_bundles: int = 0,
        max_bytes: int = 0,
        quorum_policy: str | None = None,
        quorum_deadline: float | None = None,
        node: str = "",
    ) -> None:
        self.path = Path(path) if path is not None else Path("")

        self.legacy_vaccine_pruning = _env_true("MESHPAY_DTN_LEGACY_VACCINE_PRUNING", False)
        resolved_policy = (
            quorum_policy
            if quorum_policy is not None
            else os.environ.get("MESHPAY_QUORUM_POLICY", "off").strip().lower()
        )
        resolved_deadline = (
            float(quorum_deadline)
            if quorum_deadline is not None
            else float(os.environ.get("MESHPAY_QUORUM_DEADLINE", "60.0"))
        )
        self.quorum = QuorumPolicy(
            policy=resolved_policy,
            deadline_s=resolved_deadline,
            node=node,
        )
        if self.quorum.policy == "unauth_vaccine":
            self.legacy_vaccine_pruning = True
        self._write_event_log = _env_true("MESHPAY_DTN_EVENT_LOG", False)
        self._write_delivered_log = _env_true("MESHPAY_DTN_DELIVERED_LOG", False)
        self._event_filter = os.environ.get("MESHPAY_DTN_EVENT_FILTER", "metrics").strip().lower()

        # The directory is still needed for Unix-domain socket paths and final
        # debug files, but we no longer persist one JSON file per bundle.
        if self.path:
            self.path.mkdir(parents=True, exist_ok=True)

        self.events_log = self.path / "events.jsonl"
        self.delivered_log = self.path / "delivered.log"

        self._lock = threading.RLock()
        self._bundles: dict[str, Bundle] = {}
        self._confirmed_order_ids: set[str] = set()
        self._delivered_ids: set[str] = set()
        self._bundle_order_ids: dict[str, str] = {}
        self._quorum_states: dict[tuple[str, int], QuorumStateSlot] = {}
        self._quorum_tombstones: set[tuple[str, int]] = set()
        self._bundle_state_keys: dict[str, tuple[str, int]] = {}
        self._add_version: int = 0
        self._remove_version: int = 0

        self.max_events = max(0, int(max_events))
        self.max_bundles = max(0, int(max_bundles))
        self.peak_payload = 0
        self.replica_value = None
        self.max_bytes = max(0, int(max_bytes))
        self.events: list[dict] = []

        self.new_bundle_event = threading.Event()
        self.diagnostics: dict[str, int] = {
            "bundles_saved": 0,
            "bundles_deleted": 0,
            "capacity_drops": 0,
            "confirmation_prunes": 0,
            "superseded_drops": 0,
            "qae_merges": 0,
            "qae_verified_prunes": 0,
            "qae_rejected_forged_prunes": 0,
            "qae_tombstone_suppressions": 0,
            "qae_fair_share_evictions": 0,
            "qae_admission_rejects": 0,
            "events_recorded": 0,
            "events_written": 0,
            "delivered_written": 0,
        }
        self.event_counts: dict[str, int] = {}

    @property
    def confirmed_order_ids(self) -> set[str]:
        with self._lock:
            return set(self._confirmed_order_ids)

    @confirmed_order_ids.setter
    def confirmed_order_ids(self, value: set[str]) -> None:
        with self._lock:
            self._confirmed_order_ids = set(value)

    @property
    def add_version(self) -> int:
        """Monotonic counter bumped whenever a bundle is stored."""
        with self._lock:
            return self._add_version

    @property
    def remove_version(self) -> int:
        """Invalidate remote possession history after any local deletion."""
        with self._lock:
            return self._remove_version

    def retained_receipt(self, bundle_ids: Iterable[str]) -> tuple[int, list[str]]:
        """Atomic removal generation and IDs actually retained at receipt time."""
        with self._lock:
            self._prune_expired_unlocked()
            return self._remove_version, sorted(set(bundle_ids).intersection(self._bundles))

    def is_empty(self) -> bool:
        """Return True when the store has no non-expired bundles."""
        with self._lock:
            self._prune_expired_unlocked()
            return not self._bundles

    def has(self, bundle_id: str) -> bool:
        with self._lock:
            bundle = self._bundles.get(bundle_id)
            return bundle is not None and not bundle.expired()

    def save(self, bundle: Bundle) -> bool:
        if not self.max_bytes:
            return self._save(bundle)
        with self._lock:
            if bundle.bundle_id in self._bundles:
                return not self._bundles[bundle.bundle_id].expired()
            drops = self.diagnostics["capacity_drops"]
            accepted = self._save(bundle)
            size = sum(b.size_bytes for b in self._bundles.values())
            if size > self.max_bytes:
                raise RuntimeError("payload capacity exceeded")
            delta = self.diagnostics["capacity_drops"] - drops
            if size > self.peak_payload or delta:
                self.peak_payload = max(size, self.peak_payload)
                self.record_event(dict(event="payload_accounting", peak=self.peak_payload,
                                       incoming=bundle.bundle_id, rejected=int(not accepted),
                                       evicted=delta - int(not accepted)))
            return accepted

    def _save(self, bundle: Bundle) -> bool:
        """Admit a bundle and report actual retention; reject before eviction."""
        if bundle.expired() or bundle.size_bytes < 0:
            return False
        if self.max_bytes > 0 and bundle.size_bytes > self.max_bytes:
            with self._lock:
                self.diagnostics["capacity_drops"] += 1
            self.record_event({"event": "buffer_capacity_drop",
                               "incoming_bundle_id": bundle.bundle_id,
                               "evicted_bundle_id": None,
                               "reason": "oversized_bundle"})
            return False
        evictions: list[dict] = []
        with self._lock:
            if (self.legacy_vaccine_pruning
                    and self._payload_type(bundle) in {"transfer_order", "signed_transfer_order"}
                    and self._order_id_for_bundle(bundle) in self._confirmed_order_ids):
                self.diagnostics["superseded_drops"] += 1
                return False

            if self.quorum.uses_merge:
                return self._save_with_quorum_unlocked(bundle, evictions)

            is_new = bundle.bundle_id not in self._bundles
            if is_new and (self.max_bundles > 0 or self.max_bytes > 0):
                self._prune_expired_unlocked()
                while self._bundles and (
                    (self.max_bundles > 0 and len(self._bundles) >= self.max_bundles)
                    or (
                        self.max_bytes > 0
                        and sum(b.size_bytes for b in self._bundles.values()) + bundle.size_bytes
                        > self.max_bytes
                    )
                ):
                    victim = min(
                        self._bundles.values(),
                        key=lambda b: (0 if len(b.hops) > 1 else 1, b.created_at, b.bundle_id),
                    )
                    if self.replica_value:
                        victim = min([*self._bundles.values(), bundle], key=self.replica_value)
                        if victim is bundle:
                            self.diagnostics["capacity_drops"] += 1
                            return False
                    self._bundles.pop(victim.bundle_id, None)
                    self._remove_version += 1
                    self._bundle_order_ids.pop(victim.bundle_id, None)
                    self.diagnostics["bundles_deleted"] += 1
                    self.diagnostics["capacity_drops"] += 1
                    evictions.append({
                        "event": "buffer_capacity_drop",
                        "evicted_bundle_id": victim.bundle_id,
                        "incoming_bundle_id": bundle.bundle_id,
                        "stored_bundles": len(self._bundles),
                    })

            self._bundles[bundle.bundle_id] = bundle
            self._index_bundle_unlocked(bundle)
            self._add_version += 1
            self.diagnostics["bundles_saved"] += 1
            # Historical trusted-only experiment: metadata is not authenticated here.
            if self.legacy_vaccine_pruning and self._payload_type(bundle) == "confirmation_order":
                order_id = self._order_id_for_bundle(bundle)
                if order_id:
                    self._confirmed_order_ids.add(order_id)
                    self._prune_by_order_id_unlocked(order_id)

        for event in evictions:
            self.record_event(event)
        self.new_bundle_event.set()
        return True

    def load(self, bundle_id: str) -> Optional[Bundle]:
        with self._lock:
            bundle = self._bundles.get(bundle_id)
            if bundle is None or bundle.expired():
                return None
            return bundle

    def discard(self, bundle_id: str) -> bool:
        """Remove one stored bundle after an explicit relay decision."""
        with self._lock:
            if bundle_id not in self._bundles:
                return False
            self._remove_bundle_unlocked(bundle_id)
            return True

    def occupancy_sample(self):
        with self._lock:
            self._prune_expired_unlocked()
            return dict(stored_bundles=len(self._bundles),
                        stored_payload_bytes=sum(b.size_bytes for b in self._bundles.values()),
                        logical_slots=self._logical_slot_count_unlocked(),
                        quorum_policy=self.quorum.policy)

    def quorum_snapshot(self):
        """Copy mutable signer indexes before concurrent contact scheduling."""
        with self._lock:
            return {k: replace(v, approvals=v.approvals.copy(), weights=v.weights.copy())
                    for k,v in self._quorum_states.items()}

    def all(self) -> List[Bundle]:
        with self._lock:
            self._prune_expired_unlocked()
            return list(self._bundles.values())

    def ids(self) -> set[str]:
        with self._lock:
            self._prune_expired_unlocked()
            return set(self._bundles)

    def snapshot(self) -> tuple[list[Bundle], set[str]]:
        with self._lock:
            self._prune_expired_unlocked()
            return list(self._bundles.values()), set(self._bundles)

    def unknown_to_peer(
        self,
        peer_ids: Iterable[str],
        peer_node: str | None = None,
        limit: Optional[int] = None,
    ) -> List[Bundle]:
        if limit is not None and limit <= 0:
            return []

        known = set(peer_ids)
        with self._lock:
            self._prune_expired_unlocked()
            bundles = [b for bid, b in self._bundles.items() if bid not in known]

        def priority(bundle: Bundle) -> tuple[int, float]:
            # Generic DTN scheduling: a bundle already facing its final
            # destination must not wait behind relay traffic. No MeshPay
            # payload type is interpreted here.
            dst_rank = 0 if peer_node and bundle.dst == peer_node else 1
            return dst_rank, bundle.created_at

        if limit is None or len(bundles) <= limit:
            return sorted(bundles, key=priority)
        return heapq.nsmallest(limit, bundles, key=priority)

    def prune_by_order_id(self, order_id: str) -> None:
        with self._lock:
            self._prune_by_order_id_unlocked(order_id)

    def mark_delivered(self, bundle: Bundle, node: str) -> bool:
        """Record delivery in memory. Returns False if already delivered."""
        with self._lock:
            if bundle.bundle_id in self._delivered_ids:
                return False
            self._delivered_ids.add(bundle.bundle_id)

        event = {
            "event": "delivered",
            "node": node,
            "bundle_id": bundle.bundle_id,
            "src": bundle.src,
            "dst": bundle.dst,
            "latency_ms": (time.time() - bundle.created_at) * 1000.0,
            "size_bytes": bundle.size_bytes,
            "hops": bundle.hops,
            "payload": bundle.payload,
        }

        if self._write_delivered_log:
            try:
                self.delivered_log.parent.mkdir(parents=True, exist_ok=True)
                with self.delivered_log.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(event, sort_keys=True) + "\n")
                with self._lock:
                    self.diagnostics["delivered_written"] += 1
            except Exception:
                pass

        self.record_event(event)
        return True

    def record_event(self, event: dict) -> None:
        """Record an in-memory event and optionally append cold debug metrics."""
        event = dict(event)
        event.setdefault("time", time.time())

        with self._lock:
            self.diagnostics["events_recorded"] += 1
            event_name = str(event.get("event", "unknown"))
            self.event_counts[event_name] = self.event_counts.get(event_name, 0) + 1
            if self.max_events > 0:
                self.events.append(event)
                if len(self.events) > self.max_events:
                    del self.events[: len(self.events) - self.max_events]

        trace = getattr(self, "trace", None)
        if trace is not None:
            trace.record_event(event)
        if not self._write_event_log:
            return
        if self._event_filter == "metrics" and event.get("event") not in _METRIC_EVENTS:
            return
        try:
            self.events_log.parent.mkdir(parents=True, exist_ok=True)
            with self.events_log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(event, sort_keys=True) + "\n")
            with self._lock:
                self.diagnostics["events_written"] += 1
        except Exception:
            pass

    @staticmethod
    def _payload_type(bundle: Bundle) -> str | None:
        if isinstance(bundle.payload, dict):
            return bundle.payload.get("type")
        return None

    @staticmethod
    def _order_id_for_bundle(bundle: Bundle) -> str | None:
        if not isinstance(bundle.payload, dict):
            return None
        data = bundle.payload.get("data", {})
        if not isinstance(data, dict):
            return None
        order_id = data.get("order_id") or data.get("i")
        return str(order_id) if order_id else None

    def _index_bundle_unlocked(self, bundle: Bundle) -> None:
        order_id = self._order_id_for_bundle(bundle)
        if order_id:
            self._bundle_order_ids[bundle.bundle_id] = order_id
        else:
            self._bundle_order_ids.pop(bundle.bundle_id, None)

    def _prune_by_order_id_unlocked(self, order_id: str) -> None:
        to_delete = [
            bid
            for bid, bundle in self._bundles.items()
            if self._payload_type(bundle) in {"transfer_order", "signed_transfer_order"}
            and self._order_id_for_bundle(bundle) == str(order_id)
        ]
        for bid in to_delete:
            self._bundles.pop(bid, None)
            self._remove_version += 1
            self._bundle_order_ids.pop(bid, None)
            self.diagnostics["bundles_deleted"] += 1
        if to_delete:
            self.diagnostics["confirmation_prunes"] += len(to_delete)

    def _prune_expired_unlocked(self) -> None:
        now = time.time()
        expired = [bid for bid, bundle in self._bundles.items() if bundle.expired(now)]
        for bid in expired:
            bundle = self._bundles[bid]
            if getattr(self, "trace", None) is not None:
                self.record_event({"event": "bundle_expired", "bundle_id": bid, "src": bundle.src,
                                   "dst": bundle.dst, "created_at": bundle.created_at, "ttl": bundle.ttl,
                                   "reason": "ttl_expired"})
            self._remove_bundle_unlocked(bid)

    def _remove_bundle_unlocked(self, bid: str) -> None:
        self._bundles.pop(bid, None)
        self._remove_version += 1
        self._bundle_order_ids.pop(bid, None)
        skey = self._bundle_state_keys.pop(bid, None)
        if skey is not None and skey in self._quorum_states:
            slot = self._quorum_states[skey]
            if slot.request_bundle is not None and slot.request_bundle.bundle_id == bid:
                slot.request_bundle = None
            for auth, ab in list(slot.approvals.items()):
                if ab.bundle_id == bid:
                    slot.approvals.pop(auth, None)
                    slot.weights.pop(auth, None)
            if slot.request_bundle is None and not slot.approvals:
                self._quorum_states.pop(skey, None)
        self.diagnostics["bundles_deleted"] += 1

    def _logical_slot_count_unlocked(self) -> int:
        unmerged = sum(1 for bid in self._bundles if bid not in self._bundle_state_keys)
        return len(self._quorum_states) + unmerged

    def _save_with_quorum_unlocked(self, bundle: Bundle, evictions: list[dict]) -> bool:
        if bundle.bundle_id in self._bundles:
            return True

        self._prune_expired_unlocked()
        meta = extract_meta(bundle)
        if meta and meta.kind != "confirmation_order":
            # Request-relative expiry travels in the existing bundle TTL.
            meta = replace(meta, created_at=min(meta.created_at,
                           bundle.created_at + bundle.ttl - self.quorum.deadline_s))
        if self.quorum.uses_auth_prune and meta is not None and meta.kind == "confirmation_order":
            if not verify_confirmation_certificate(bundle, self.quorum.certificate_verifier):
                self.diagnostics["qae_rejected_forged_prunes"] += 1
                return False
            self._quorum_tombstones.add(meta.key)
            self._confirmed_order_ids.add(meta.order_id)
            slot = self._quorum_states.pop(meta.key, None)
            if slot is not None:
                for bid in list(slot.bundle_ids()):
                    self._remove_bundle_unlocked(bid)
                self.diagnostics["qae_verified_prunes"] += 1

        if (self.quorum.uses_auth_prune and meta is not None
                and meta.kind in {"transfer_order", "signed_transfer_order"}
                and meta.key in self._quorum_tombstones):
            self.diagnostics["qae_tombstone_suppressions"] += 1
            return False

        # Byte-only experiment. Plan every victim before committing any change.
        if self.max_bytes and not self.max_bundles and meta and meta.kind in (
                "transfer_order", "signed_transfer_order"):
            states = self._quorum_states.copy()
            old = states.get(meta.key)
            updated = (replace(old, approvals=old.approvals.copy(), weights=old.weights.copy())
                       if old else QuorumStateSlot(meta.order_id, meta.epoch, meta.requester,
                                                   meta.created_at, meta.total_weight_units))
            if not updated.merge(bundle, meta):
                return False
            states[meta.key] = updated
            excess = sum(b.size_bytes for b in self._bundles.values()) + bundle.size_bytes - self.max_bytes
            victims = []
            if excess > 0:
                transit = sorted((b for i,b in self._bundles.items()
                                  if i not in self._bundle_state_keys and b.src != self.quorum.node),
                                 key=lambda b: (b.created_at,b.bundle_id))
                for b in transit:
                    victims.append(b.bundle_id)
                    excess -= b.size_bytes
                    if excess <= 0:
                        break
            while excess > 0:
                key, admit = self.quorum.select_victim_slot(states, None, len(states))
                if not admit or key is None or key == meta.key:
                    self.diagnostics["qae_admission_rejects"] += 1
                    self.diagnostics["capacity_drops"] += 1
                    return False
                for b in states.pop(key).all_bundles():
                    victims.append(b.bundle_id)
                    excess -= b.size_bytes
            for bid in victims:
                self._remove_bundle_unlocked(bid)
                self.diagnostics["capacity_drops"] += 1
            self._quorum_states[meta.key] = updated
            self._bundles[bundle.bundle_id] = bundle
            self._bundle_state_keys[bundle.bundle_id] = meta.key
            self._index_bundle_unlocked(bundle)
            self._add_version += 1
            self.diagnostics["bundles_saved"] += 1
            self.diagnostics["qae_merges"] += int(old is not None)
            self.new_bundle_event.set()
            return True

        # In-place merge into an existing QuorumStateSlot uses zero extra slots.
        if (meta is not None and meta.kind in {"transfer_order", "signed_transfer_order"}
                and meta.key in self._quorum_states):
            slot = self._quorum_states[meta.key]
            if self.max_bytes and sum(b.size_bytes for b in self._bundles.values()) + bundle.size_bytes > self.max_bytes:
                self.diagnostics["capacity_drops"] += 1
                return False
            if not slot.merge(bundle, meta):
                return False
            self._bundles[bundle.bundle_id] = bundle
            self._bundle_state_keys[bundle.bundle_id] = meta.key
            self._index_bundle_unlocked(bundle)
            self._add_version += 1
            self.diagnostics["bundles_saved"] += 1
            self.diagnostics["qae_merges"] += 1
            self.new_bundle_event.set()
            return True

        # New slot or non-merged bundle: enforce logical slot cap.
        if self.max_bundles > 0 or self.max_bytes > 0:
            self._prune_expired_unlocked()
            while self._bundles and (
                (self.max_bundles > 0 and self._logical_slot_count_unlocked() >= self.max_bundles)
                or (
                    self.max_bytes > 0
                    and sum(b.size_bytes for b in self._bundles.values()) + bundle.size_bytes
                    > self.max_bytes
                )
            ):
                unmerged_transit = [
                    b for bid, b in self._bundles.items()
                    if bid not in self._bundle_state_keys and b.src != self.quorum.node
                ]
                cert_cap = max(2, self.max_bundles // 4) if self.max_bundles > 0 else 0
                if unmerged_transit and (not self._quorum_states or len(unmerged_transit) > cert_cap):
                    victim = min(unmerged_transit, key=lambda b: (b.created_at, b.bundle_id))
                    self._remove_bundle_unlocked(victim.bundle_id)
                    self.diagnostics["capacity_drops"] += 1
                    continue
                victim_key, admit = self.quorum.select_victim_slot(
                    self._quorum_states, meta,
                    max(0, self.max_bundles - (self._logical_slot_count_unlocked() - len(self._quorum_states)))
                )
                if not admit:
                    self.diagnostics["qae_admission_rejects"] += 1
                    self.diagnostics["capacity_drops"] += 1
                    return False
                if victim_key is not None and victim_key in self._quorum_states:
                    vslot = self._quorum_states.pop(victim_key)
                    for bid in list(vslot.bundle_ids()):
                        self._remove_bundle_unlocked(bid)
                        self.diagnostics["capacity_drops"] += 1
                    if self.quorum.uses_fair_evict:
                        self.diagnostics["qae_fair_share_evictions"] += 1
                else:
                    unmerged_victims = [b for bid, b in self._bundles.items() if bid not in self._bundle_state_keys]
                    if not unmerged_victims:
                        break
                    victim = min(unmerged_victims, key=lambda b: (b.created_at, b.bundle_id))
                    self._remove_bundle_unlocked(victim.bundle_id)
                    self.diagnostics["capacity_drops"] += 1

        self._bundles[bundle.bundle_id] = bundle
        self._index_bundle_unlocked(bundle)
        if meta is not None and meta.kind in {"transfer_order", "signed_transfer_order"}:
            slot = QuorumStateSlot(
                order_id=meta.order_id,
                epoch=meta.epoch,
                requester=meta.requester,
                created_at=meta.created_at,
                total_weight_units=meta.total_weight_units,
            )
            slot.merge(bundle, meta)
            self._quorum_states[meta.key] = slot
            self._bundle_state_keys[bundle.bundle_id] = meta.key
        self._add_version += 1
        self.diagnostics["bundles_saved"] += 1
        self.new_bundle_event.set()
        return True
