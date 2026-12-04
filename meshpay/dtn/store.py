#!/usr/bin/env python3

from __future__ import annotations

import heapq
import json
import os
import threading
import time
from pathlib import Path
from typing import Iterable, List, Optional

from meshpay.dtn.bundle import Bundle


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
    ) -> None:
        self.path = Path(path) if path is not None else Path("")

        self.legacy_vaccine_pruning = _env_true("MESHPAY_DTN_LEGACY_VACCINE_PRUNING", False)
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
        self._add_version: int = 0
        self._remove_version: int = 0

        self.max_events = max(0, int(max_events))
        self.max_bundles = max(0, int(max_bundles))
        self.max_bytes = max(0, int(max_bytes))
        self.events: list[dict] = []

        self.new_bundle_event = threading.Event()
        self.diagnostics: dict[str, int] = {
            "bundles_saved": 0,
            "bundles_deleted": 0,
            "capacity_drops": 0,
            "confirmation_prunes": 0,
            "superseded_drops": 0,
            "concurrent_duplicate_drops": 0,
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

    def superseded_receipt(self, bundles: Iterable[Bundle]) -> list[str]:
        """Trusted-only terminal rejection, separate from retained receipts."""
        with self._lock:
            if not self.legacy_vaccine_pruning:
                return []
            return sorted({b.bundle_id for b in bundles
                           if self._payload_type(b) in {"transfer_order", "signed_transfer_order"}
                           and self._order_id_for_bundle(b) in self._confirmed_order_ids
                           and b.bundle_id not in self._bundles})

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
            existing = self._bundles.get(bundle.bundle_id)
            if existing is not None and not existing.expired():
                self.diagnostics["concurrent_duplicate_drops"] += 1
                return False
            is_new = existing is None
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
            removed = self._bundles.pop(bundle_id, None)
            self._bundle_order_ids.pop(bundle_id, None)
            if removed is not None:
                self._remove_version += 1
                self.diagnostics["bundles_deleted"] += 1
            return removed is not None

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
            self._bundles.pop(bid, None)
            self._remove_version += 1
            self._bundle_order_ids.pop(bid, None)
            self.diagnostics["bundles_deleted"] += 1
