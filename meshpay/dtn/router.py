#!/usr/bin/env python3

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import os
import random
import signal
import socket
import subprocess
import threading
import time
import uuid
import zlib
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from meshpay.dtn import config
from meshpay.dtn.bundle import Bundle
from meshpay.dtn.contact_budget import ContactBudget, ContactBudgetConfig
from meshpay.dtn.store import BundleStore
from meshpay.telemetry.observations import normalize_router_event
from meshpay.attacks.relay_policy import RelayFaultPolicy, RelayPolicyConfig, payload_kind


# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

DEFAULT_DISCOVERY_PORT: int = config.DEFAULT_DISCOVERY_PORT
DEFAULT_EXCHANGE_PORT:  int = config.DEFAULT_EXCHANGE_PORT

# Wire encoding mode:
# - "compact_json" (default): unified deterministic single-line JSON with
#   minimal separators, matching the analytical airtime model byte-for-byte.
# - "legacy": historical thresholded plain-JSON / base64(zlib) hybrid encoding.
from meshpay.dtn.wire import WIRE_ENCODING_ENV, active_wire_encoding, _encode_message, _decode_message
from meshpay.dtn.transport import TCPExchangeMixin
from meshpay.dtn.discovery import ContactDiscoveryMixin


class DTNRouter(TCPExchangeMixin, ContactDiscoveryMixin):
    """Base DTN router with medium-specific neighbour discovery and TCP exchange.

    Peer selection policy
    ---------------------
    adhoc
        UDP broadcast "discover" + unicast "peer" replies.  TCP exchange is
        initiated only after a unicast peer reply is received (avoids
        false-peer storms in sparse Wi-Fi tests).
    mesh
        802.11s neighbour table from ``iw station dump`` supplemented by
        unicast probes toward a paced subset of the static peer list.
    """

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def __init__(
        self,
        node: str,
        store_path: str | Path,
        discovery_port: int = DEFAULT_DISCOVERY_PORT,
        exchange_port: int = DEFAULT_EXCHANGE_PORT,
        discovery_interval: float = config.DEFAULT_DISCOVERY_INTERVAL,
        connect_timeout: float = config.DEFAULT_CONNECT_TIMEOUT,
        socket_timeout: float = config.DEFAULT_SOCKET_TIMEOUT,
        max_backoff: float = config.DEFAULT_MAX_BACKOFF,
        max_parallel_exchanges: int = config.DEFAULT_MAX_PARALLEL_EXCHANGES,
        max_bundles_per_exchange: int = config.DEFAULT_MAX_BUNDLES_PER_EXCHANGE,
        max_bytes_per_exchange: int = config.DEFAULT_MAX_BYTES_PER_EXCHANGE,
        max_summary_ids: int = config.DEFAULT_MAX_SUMMARY_IDS,
        max_inbound_exchanges: int = config.DEFAULT_MAX_INBOUND_EXCHANGES,
        contact_miss_log_interval: float = config.DEFAULT_CONTACT_MISS_LOG_INTERVAL,
        success_cooldown: float = config.DEFAULT_SUCCESS_COOLDOWN,
        discovery_mode: str = "adhoc",
        wireless_iface: str | None = None,
        static_peers: List[Tuple[str, str, str | None]] | None = None,
        control_socket: str | Path | None = None,
        delivery_socket: str | Path | None = None,
        trace_file: str | Path | None = None,
        trace_seed: int = 0,
        trace_scenario: str = "preflight",
        trace_role: str = "unknown",
        max_store_bundles: int = 0,
        max_store_bytes: int = 0,
        endpoint_groups: Iterable[str] = (),
        quorum_policy: str | None = None,
        quorum_deadline: float | None = None,
    ) -> None:
        if discovery_mode not in {"adhoc", "mesh"}:
            raise ValueError("discovery_mode must be one of: adhoc, mesh")

        self.node             = node
        self.endpoint_groups: frozenset[str] = frozenset(g for g in endpoint_groups if g)
        self.store            = BundleStore(
            store_path,
            max_bundles=max_store_bundles,
            max_bytes=max_store_bytes,
            quorum_policy=quorum_policy,
            quorum_deadline=quorum_deadline,
            node=node,
        )
        self.relay_fault = RelayFaultPolicy(node)
        self.contact_budget = ContactBudget()
        self.trace = None
        if trace_file is not None:
            from meshpay.telemetry.transport_trace import TransportTrace
            from meshpay.telemetry.tracing import TraceContext
            self.trace = TransportTrace(Path(trace_file), TraceContext(trace_scenario, trace_seed, node, trace_role, "router"))
            self.store.trace = self.trace
        self.control_socket   = Path(control_socket) if control_socket else None
        self.delivery_socket  = Path(delivery_socket) if delivery_socket else None
        self.discovery_port   = int(discovery_port)
        self.exchange_port    = int(exchange_port)
        self.discovery_interval = float(discovery_interval)
        self.discovery_mode   = discovery_mode
        self.wireless_iface   = wireless_iface or f"{self.node}-wlan0"
        self.running          = True

        # Mesh needs more headroom for connect/socket/backoff due to emulation
        # load — but we no longer clamp success_cooldown, which was causing
        # connection storms (nodes reconnecting 4× per second with nothing to do).
        self.connect_timeout, self.socket_timeout, self.max_backoff = config.effective_timeouts(
            self.discovery_mode, connect_timeout, socket_timeout, max_backoff,
        )
        self.success_cooldown = float(success_cooldown)   # no clamp — use config value

        # Cooldown after an exchange where nothing was transferred.
        self.empty_sync_cooldown: float = config.DEFAULT_EMPTY_SYNC_COOLDOWN

        self.max_bundles_per_exchange  = max(1, int(max_bundles_per_exchange))
        self.max_bytes_per_exchange    = max(1024, int(max_bytes_per_exchange))
        self.max_summary_ids           = max(1, int(max_summary_ids))
        self.max_parallel_exchanges    = int(max_parallel_exchanges)
        self.contact_miss_log_interval = float(contact_miss_log_interval)

        # ---- exchange concurrency & backoff --------------------------------
        self._exchange_mu: threading.Lock = threading.Lock()
        self._active_exchanges: Set[Tuple[str, str, int]]            = set()
        self._failed_peers:    Set[Tuple[str, str, int]]             = set()
        self._last_attempt:    Dict[Tuple[str, str, int], float]     = {}
        self._backoff:         Dict[Tuple[str, str, int], float]     = {}
        self._exchange_slots   = threading.BoundedSemaphore(max(1, self.max_parallel_exchanges))
        # Bound scheduled workers as well as active exchanges. A large peer
        # list must not create one thread per candidate on every new bundle.
        self._schedule_slots = threading.BoundedSemaphore(max(1, self.max_parallel_exchanges))
        self._scheduled_mu = threading.Lock()
        self._scheduled_peers: Set[Tuple[str, str, int]] = set()
        self._incoming_exchange_slots = threading.BoundedSemaphore(
            max(1, int(max_inbound_exchanges))
        )

        # Persistent outbound TCP sessions. Per-peer exchange serialization is
        # already enforced by _active_exchanges.
        self._session_mu = threading.RLock()
        self._peer_sessions: Dict[Tuple[str, str, int], tuple] = {}

        # Receipt-driven peer history. Remote deletions invalidate stale possession.
        self._inventory_mu = threading.RLock()
        self._router_epoch = uuid.uuid4().hex
        self._peer_epochs: Dict[str, str] = {}
        self._peer_known_ids: Dict[str, Set[str]] = {}
        self._peer_inventory_versions: Dict[str, int] = {}
        self._history_local_remove_version = 0

        # One persistent daemon -> runtime delivery connection replaces one
        # Unix connection and handler thread per delivered bundle.
        self._delivery_mu = threading.RLock()
        self._delivery_conn: Optional[socket.socket] = None

        # ---- logging throttles --------------------------------------------
        self._last_contact_miss_log:   Dict[Tuple[str, str, int], float] = {}
        self._last_mesh_neighbor_log:  Dict[str, float]                  = {}
        self._last_mesh_unknown_log:   Dict[str, float]                  = {}
        self._last_mesh_reachable_log: Dict[str, float]                  = {}

        # ---- discovery state ----------------------------------------------
        self._seen_discovery_nonces: Dict[str, float] = {}
        self.peers: Dict[str, str] = {}
        self.adhoc_peer_ttl = max(3.0 * self.discovery_interval, 6.0)
        self._adhoc_peer_last_seen: Dict[str, float] = {}
        self._adhoc_unicast_verified_at: Dict[str, float] = {}
        self._adhoc_last_unicast_probe_at: Dict[str, float] = {}
        self._adhoc_direct_cursor = 0
        self._adhoc_push_cursor = 0
        self._adhoc_last_push_mono = 0.0
        self._adhoc_push_pending = False
        self._adhoc_push_coalesce_s = 0.15
        self._adhoc_heard_peers: Dict[str, float] = {}
        self._sync_state_mu = threading.Lock()
        self._peer_state_digest: Dict[str, str] = {}
        self._peer_store_empty: Dict[str, bool] = {}
        self._synced_peer_state: Dict[str, Tuple[str, str]] = {}

        # ---- static / mesh peer maps --------------------------------------
        self.static_peers:  Dict[str, Tuple[str, str | None]] = {}
        self.peers_by_mac:  Dict[str, Tuple[str, str]]        = {}

        for peer_node, peer_ip, peer_mac in (static_peers or []):
            if peer_node == self.node:
                continue
            clean_mac = self._normalize_mac(peer_mac)
            self.static_peers[peer_node] = (peer_ip, clean_mac)
            if clean_mac:
                self.peers_by_mac[clean_mac] = (peer_node, peer_ip)

        # ---- mesh-specific state ------------------------------------------
        self.mesh_probe_peers_per_round   = max(6, self.max_parallel_exchanges * 2)
        self.mesh_exchange_peers_per_tick = max(1, self.max_parallel_exchanges)
        self.mesh_peer_ttl                = max(self.discovery_interval * 6.0, 6.0)
        self.mesh_reachable_peers:    Dict[str, Tuple[str, int, float]]         = {}
        self._mesh_empty_sync:        Dict[Tuple[str, str, int], Tuple[float, int]] = {}
        self._mesh_bypass_symmetry:   Set[str] = set()  # peers that should skip the symmetry guard on next schedule
        self._mesh_probe_cursor    = 0
        self._mesh_exchange_cursor = 0
        self._adhoc_probe_cursor   = 0

    # ------------------------------------------------------------------
    # Static helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_mac(mac: str | None) -> str | None:
        return mac.strip().lower() if mac and mac.strip() else None

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------

    def log(self, message: str) -> None:
        entry = {"time": time.time(), "node": self.node, "event": "router_log", "message": message}
        print(f"[{self.node}] {message}", flush=True)
        self.store.record_event(entry)

    def record_event(self, event: dict) -> None:
        self.store.record_event(normalize_router_event(event, self.node, time.time()))

    def _transport_stats_loop(self) -> None:
        """Emit one compact aggregate snapshot per minute for auditability."""
        while self.running:
            time.sleep(60.0)
            with self._session_mu:
                sessions = len(self._peer_sessions)
            with self._inventory_mu:
                known_ids = sum(len(ids) for ids in self._peer_known_ids.values())
            self.log(
                "transport_stats "
                + json.dumps(
                    {
                        "store_bundles": len(self.store.ids()),
                        "outbound_sessions": sessions,
                        "peer_known_ids": known_ids,
                        "events": dict(self.store.event_counts),
                    },
                    separators=(",", ":"),
                    sort_keys=True,
                )
            )
            self.record_event({"event": "buffer_sample",
                               **self.store.occupancy_sample(),
                               "capacity_drops": self.store.diagnostics.get("capacity_drops", 0),
                               "buffer_model": (
                                   "bounded_in_memory_store"
                                   if (self.store.max_bundles > 0 or self.store.max_bytes > 0)
                                   else "unbounded_in_memory_store"
                               )})

    # ------------------------------------------------------------------
    # Wire I/O
    # ------------------------------------------------------------------



    # ------------------------------------------------------------------
    # Bundle serialisation
    # ------------------------------------------------------------------

    def is_local_destination(self, bundle: Bundle) -> bool:
        """Return True if this node or one of its subscribed BPv7 group EIDs is the bundle destination."""
        return bundle.is_delivered_to(self.node, self.endpoint_groups)

    def bundle_to_wire(self, bundle: Bundle, peer_node: str) -> dict:
        """Serialise a bundle for transmission (override in subclasses)."""
        return bundle.to_dict()

    def _bundles_to_batch(self, bundles: List[Bundle], peer_node: str) -> dict:
        """Pack bundles unchanged; optional metadata correlates trace receipts."""
        if hasattr(self,"opportunity"):
            self.opportunity(peer_node,sum(b.size_bytes for b in bundles))
        message = {
            "type": "bundle_batch",
            "bundles": [self.bundle_to_wire(b, peer_node) for b in bundles],
        }
        if self.trace is not None:
            message["observation_exchange_id"] = self.trace.begin_batch(peer_node, bundles)
        return message

    def _relay_visible_bundles(self, bundles: List[Bundle], peer_node: str) -> List[Bundle]:
        visible = []
        for bundle in bundles:
            if bundle.direct_only and bundle.dst != peer_node:
                continue
            if bundle.dst == self.node or bundle.expired():
                continue
            wire_bytes = (len(_encode_message({"type": "bundle_batch", "bundles": [bundle.to_dict()]}).encode("utf-8"))
                          if self.contact_budget.applies(bundle, peer_node) else 0)
            budget_decision = self.contact_budget.decision(bundle, peer_node, wire_bytes, now=time.time())
            if budget_decision != "pass":
                self.record_event({"event": "contact_budget_restricted", "bundle_id": bundle.bundle_id,
                                   "peer": peer_node, "reason": budget_decision,
                                   "estimated_single_bundle_wire_bytes": wire_bytes,
                                   "budget": self.contact_budget.snapshot()})
                continue
            was_held = bundle.bundle_id in self.relay_fault._held_until
            decision = self.relay_fault.decision(bundle)
            if decision == "pass":
                if was_held:
                    self.record_event({"event": "relay_bundle_released", "bundle_id": bundle.bundle_id,
                                       "peer": peer_node})
                visible.append(bundle)
            elif decision == "drop":
                if self.store.discard(bundle.bundle_id):
                    self.record_event({"event": "relay_bundle_suppressed", "policy": self.relay_fault.config.policy,
                                       "bundle_id": bundle.bundle_id, "src": bundle.src, "dst": bundle.dst,
                                       "peer": peer_node, "payload_type": payload_kind(bundle),
                                       "transit": True, "action": "drop"})
            else:
                self.record_event({"event": "relay_bundle_held", "bundle_id": bundle.bundle_id,
                                   "peer": peer_node, "release_at": self.relay_fault._held_until[bundle.bundle_id]})
        return visible

    def _bounded_bundles(self, bundles: List[Bundle], summary_bytes=0) -> List[Bundle]:
        """Apply both bundle-count and approximate wire-byte contact budgets."""
        selected: List[Bundle] = []
        used = summary_bytes
        for bundle in bundles[: self.max_bundles_per_exchange]:
            estimated = max(1, int(bundle.size_bytes)) + 512
            if (selected or summary_bytes) and used + estimated > self.max_bytes_per_exchange:
                break
            selected.append(bundle)
            used += estimated
        return selected

    def _local_state_digest(self) -> Optional[str]:
        """Return a monotonic store add-version digest, or None to disable digest skipping."""
        return f"{self._router_epoch}:{self.store.add_version}:{self.store.remove_version}"

    def _record_peer_digest(
        self,
        peer_node: str,
        digest: Optional[str],
        empty: Optional[bool] = None,
    ) -> bool:
        """Record peer digest/empty state; return True if an existing digest changed."""
        with self._sync_state_mu:
            if empty is not None:
                self._peer_store_empty[peer_node] = bool(empty)
            if digest is None:
                return False
            digest_str = str(digest)
            prev = self._peer_state_digest.get(peer_node)
            self._peer_state_digest[peer_node] = digest_str
            return prev is not None and prev != digest_str

    def _is_peer_in_sync(self, peer_node: str) -> bool:
        """Return True if neither endpoint has new bundles since the last converged exchange."""
        my_digest = self._local_state_digest()
        if my_digest is None:
            return False
        with self._sync_state_mu:
            peer_digest = self._peer_state_digest.get(peer_node)
            peer_empty = self._peer_store_empty.get(peer_node)
            synced = self._synced_peer_state.get(peer_node)
        if peer_empty is True and self.store.is_empty():
            return True
        if synced is None:
            return False
        synced_my, synced_peer = synced
        if synced_my != my_digest:
            return False
        if peer_digest is not None and peer_digest != synced_peer:
            return False
        return True

    def _mark_peer_synced(
        self,
        peer_node: str,
        my_digest: Optional[str],
        peer_digest: Optional[str],
        peer_empty: Optional[bool] = None,
    ) -> None:
        """Record converged (local_digest, peer_digest) state after an exchange."""
        with self._sync_state_mu:
            if peer_empty is not None:
                self._peer_store_empty[peer_node] = bool(peer_empty)
            if my_digest is not None and peer_digest is not None:
                digest_str = str(peer_digest)
                self._peer_state_digest[peer_node] = digest_str
                self._synced_peer_state[peer_node] = (my_digest, digest_str)

    def _clear_peer_synced(self, peer_node: str) -> None:
        """Invalidate converged state when a transfer may leave remaining work."""
        with self._sync_state_mu:
            self._synced_peer_state.pop(peer_node, None)

    def _summary_message(
        self,
        peer_node: str,
        local_bundles: List[Bundle],
        local_ids: Set[str],
    ) -> dict:
        """Advertise exact current inventory alongside retained-bundle receipts.

        Inventory suppresses duplicates even on the first direct encounter.
        Receipts still confirm actual retention and drive replication accounting.
        """
        return {
            "type": "summary",
            "node": self.node,
            "epoch": self._router_epoch,
            "inventory_version": self.store.remove_version,
            "inventory_mode": "exact_inventory_v1",
            "ids": sorted(local_ids),
            "store_count": len(local_ids),
            "summary_complete": True,
            "routing": self.summary_metadata(),
        }

    def _observe_peer_inventory(self, peer_node: str, summary: dict) -> Set[str]:
        """Reset receipt history if the peer restarted or removed any bundle."""
        epoch = str(summary.get("epoch", "legacy"))
        ids = {str(bundle_id) for bundle_id in summary.get("ids", [])}
        version = summary.get("inventory_version")
        with self._inventory_mu:
            old_version = self._peer_inventory_versions.get(peer_node)
            if (self._peer_epochs.get(peer_node) == epoch and isinstance(version, int)
                    and isinstance(old_version, int) and version < old_version):
                return set(self._peer_known_ids.get(peer_node, ()))
            if (self._peer_epochs.get(peer_node) != epoch
                    or old_version != version or version is None):
                self._peer_epochs[peer_node] = epoch
                self._peer_inventory_versions[peer_node] = version
                self._peer_known_ids[peer_node] = set()
            known = self._peer_known_ids.setdefault(peer_node, set())
            if summary.get("summary_complete") is True:
                # A complete inventory supersedes earlier possession hints.
                known.clear()
            known.update(ids)
            # Clean history only when local storage actually loses bundles.
            local_generation = self.store.remove_version
            if local_generation != self._history_local_remove_version:
                local_ids = self.store.ids()
                for cached in self._peer_known_ids.values():
                    cached.intersection_update(local_ids)
                self._history_local_remove_version = local_generation
            return set(known)

    def _remember_peer_has(self, peer_node: str, bundle_ids, receipt: dict | None = None) -> None:
        with self._inventory_mu:
            if receipt is not None and "inventory_version" in receipt:
                epoch, version = receipt.get("epoch"), receipt["inventory_version"]
                old_version = self._peer_inventory_versions.get(peer_node)
                if (self._peer_epochs.get(peer_node) == epoch and isinstance(version, int)
                        and isinstance(old_version, int) and version < old_version):
                    return
                self._observe_peer_inventory(peer_node, receipt)
            self._peer_known_ids.setdefault(peer_node, set()).update(
                str(bundle_id) for bundle_id in bundle_ids if bundle_id
            )

    def _retained_batch_receipt(self, batch_data: dict) -> tuple[list[str], dict]:
        version, ids = self.store.retained_receipt(self._batch_bundle_ids(batch_data))
        from meshpay.telemetry.tcp_diagnostics import enabled, observe
        if enabled(self):
            observe(self, "batch_receipt", exchange_id=batch_data.get("observation_exchange_id"),
                    offered_ids=self._batch_bundle_ids(batch_data), retained_ids=ids)
        return ids, {"epoch": self._router_epoch, "inventory_version": version}

    @staticmethod
    def _batch_bundle_ids(batch_data: dict) -> List[str]:
        return [
            str(bundle.get("bundle_id"))
            for bundle in batch_data.get("bundles", [])
            if isinstance(bundle, dict) and bundle.get("bundle_id")
        ]

    def received_bundle_metadata(self, bundle_data: dict) -> dict:
        meta = bundle_data.get("_routing")
        return meta if isinstance(meta, dict) else {}

    # ------------------------------------------------------------------
    # Routing hooks (overridden by subclasses)
    # ------------------------------------------------------------------

    def summary_metadata(self) -> dict:
        """Protocol-specific metadata sent with summary vectors."""
        return {}

    def observe_peer_summary(self, peer_node: str, summary: dict) -> None:
        """Called when a peer summary is received; subclasses learn here."""

    def select_bundles_for_peer(
        self,
        peer_ids: Set[str],
        peer_node: str,
        local_snapshot: Optional[List[Bundle]] = None,
    ) -> List[Bundle]:
        """Routing-policy hook.

        Subclasses implement the actual DTN forwarding policy.  The base router
        only handles discovery, TCP exchange, bundle decoding, and backoff.
        """
        return []

    def on_bundle_received(
        self,
        bundle: Bundle,
        peer_node: str,
        metadata: dict,
        stored: bool,
    ) -> None:
        """Called after each individual bundle is received and stored."""

    def exchange_completed(
        self,
        peer_node: str,
        sent_bundles: List[Bundle],
        received_count: int,
        sent_count: int = 0,
    ) -> None:
        """Called after a full TCP exchange completes.

        *sent_count* and *received_count* are both provided so subclasses can
        make work-aware decisions (e.g. adaptive backoff).
        """

    # ------------------------------------------------------------------
    # Bundle store helpers
    # ------------------------------------------------------------------

    def remember_bundle(self, bundle: Bundle) -> bool:
        """Store a received bundle if it is new and not yet expired."""
        if bundle.expired():
            if self.trace is not None:
                self.record_event({"event": "bundle_expired", "bundle_id": bundle.bundle_id,
                                   "src": bundle.src, "dst": bundle.dst, "created_at": bundle.created_at,
                                   "ttl": bundle.ttl, "reason": "expired_on_arrival"})
            return False

        if self.store.has(bundle.bundle_id):
            if self.trace is not None:
                self.record_event({"event": "bundle_dropped", "bundle_id": bundle.bundle_id,
                                   "reason": "duplicate_bundle"})
            return False

        bundle.add_hop(self.node)
        if not self.store.save(bundle):
            return False

        self.record_event({
            "event":      "received",
            "bundle_id":  bundle.bundle_id,
            "src":        bundle.src,
            "dst":        bundle.dst,
            "hops":       bundle.hops,
            "size_bytes": bundle.size_bytes,
        })
        if self.is_local_destination(bundle):
            if self.store.mark_delivered(bundle, self.node):
                if hasattr(self, "delivered"):
                    self.delivered(bundle)
                self._emit_delivery_event(bundle)

        return True

    def _process_incoming_batch(self, batch_data: dict, peer_node: str) -> int:
        """Decode and store every bundle in a batch message.

        Returns the number of bundles successfully stored.
        """
        received_count = 0
        for bundle_data in batch_data.get("bundles", []):
            try:
                metadata = self.received_bundle_metadata(bundle_data)
                bundle   = Bundle.from_dict(bundle_data)
                decision = self.relay_fault.decision(bundle)
                if self.relay_fault.active and self.relay_fault.transit(bundle):
                    self.record_event({"event": "relay_bundle_considered", "policy": self.relay_fault.config.policy,
                                       "bundle_id": bundle.bundle_id, "peer": peer_node,
                                       "payload_type": payload_kind(bundle), "action": decision,
                                       "src": bundle.src, "dst": bundle.dst, "transit": True})
                if decision == "drop":
                    self.record_event({"event": "relay_bundle_suppressed", "policy": self.relay_fault.config.policy,
                                       "bundle_id": bundle.bundle_id, "src": bundle.src, "dst": bundle.dst,
                                       "peer": peer_node, "payload_type": payload_kind(bundle),
                                       "transit": True, "action": "drop"})
                    continue
                if decision == "hold":
                    self.record_event({"event": "relay_bundle_delayed", "policy": "delay",
                                       "bundle_id": bundle.bundle_id, "src": bundle.src, "dst": bundle.dst,
                                       "peer": peer_node, "transit": True,
                                       "release_at": self.relay_fault._held_until[bundle.bundle_id]})
                stored   = self.remember_bundle(bundle)
                if stored:
                    received_count += 1
                self.on_bundle_received(
                    bundle=bundle,
                    peer_node=peer_node,
                    metadata=metadata,
                    stored=stored,
                )
            except Exception as exc:
                self.log(f"error decoding bundle from {peer_node}: {exc!r}")
        return received_count

    def _remember_control_bundle(self, bundle: Bundle, source: str = "control_socket") -> bool:
        """Store a locally-created bundle received from the Unix control socket."""
        stored = self.remember_bundle(bundle)
        self.record_event({
            "event": "created" if stored else "inject_duplicate",
            "bundle_id": bundle.bundle_id,
            "src": bundle.src,
            "dst": bundle.dst,
            "size_bytes": bundle.size_bytes,
            "payload": bundle.payload,
            "source": source,
        })
        return stored

    def _control_socket_server(self) -> None:
        """Unix-domain control socket for high-rate in-memory injection.

        The benchmark process and router daemons share the filesystem even
        though the daemons run inside Mininet network namespaces.  A Unix
        socket therefore avoids node.cmd(), avoids TCP reachability assumptions
        from the root namespace, and avoids polling inbox files.
        """
        if self.control_socket is None:
            return

        sock_path = str(self.control_socket)
        try:
            self.control_socket.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.unlink(sock_path)
            except FileNotFoundError:
                pass

            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(sock_path)
            server.listen(256)
            server.settimeout(1.0)
        except Exception as exc:
            self.log(f"could not start control socket {sock_path}: {exc!r}")
            return

        self.log(f"control socket listening {sock_path}")

        while self.running:
            try:
                conn, _addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            except Exception as exc:
                self.log(f"control socket accept error: {exc!r}")
                continue

            threading.Thread(
                target=self._handle_control_socket_conn,
                args=(conn,),
                daemon=True,
            ).start()

        try:
            server.close()
        except Exception:
            pass
        try:
            os.unlink(sock_path)
        except Exception:
            pass

    def _handle_control_socket_conn(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(self.socket_timeout)
            reader = conn.makefile("r")
            writer = conn.makefile("w")
            while self.running:
                request, _n = self._recv(reader)
                if not request:
                    return

                if request.get("type") == "inject":
                    bundle = Bundle.from_dict(request["bundle"])
                    stored = self._remember_control_bundle(bundle)
                    self._send(writer, {
                        "type": "inject_ack",
                        "stored": stored,
                        "bundle_id": bundle.bundle_id,
                    })
                    writer.flush()
                    continue

                if request.get("type") == "inject_batch":
                    stored_count = 0
                    bundle_ids: list[str] = []
                    for bundle_data in request.get("bundles", []):
                        bundle = Bundle.from_dict(bundle_data)
                        if self._remember_control_bundle(bundle, source="control_socket_batch"):
                            stored_count += 1
                        bundle_ids.append(bundle.bundle_id)
                    self._send(writer, {
                        "type": "inject_batch_ack",
                        "stored": stored_count,
                        "received": len(bundle_ids),
                        "bundle_ids": bundle_ids,
                    })
                    writer.flush()
                    continue

                if request.get("type") == "relay_policy_update":
                    try:
                        policy = RelayPolicyConfig(**request["config"])
                        active = request.get("active") is True
                        self.relay_fault.configure(policy, active)
                        self.record_event({"event": "relay_policy_active" if active else "relay_policy_inactive",
                                           "policy": policy.policy, "probability": policy.probability,
                                           "delay_s": policy.delay_s, "seed": policy.seed})
                        self._send(writer, {"type": "relay_policy_ack", "active": active, "policy": policy.policy})
                    except (KeyError, TypeError, ValueError) as exc:
                        self._send(writer, {"type": "error", "error": str(exc)})
                    writer.flush()
                    continue

                if request.get("type") == "contact_budget_update":
                    try:
                        enabled = request.get("active") is True
                        budget = ContactBudgetConfig(**request["config"]) if enabled else None
                        self.contact_budget.configure(budget)
                        self.record_event({"event": "contact_budget_configured", "active": enabled,
                                           "config": request.get("config") if enabled else None})
                        self._send(writer, {"type": "contact_budget_ack", "active": enabled})
                    except (KeyError, TypeError, ValueError) as exc:
                        self._send(writer, {"type": "error", "error": str(exc)})
                    writer.flush()
                    continue

                if request.get("type") == "contact_budget_status":
                    self._send(writer, {"type": "contact_budget_status", **self.contact_budget.snapshot()})
                    writer.flush()
                    continue

                self._send(writer, {"type": "error", "error": "unsupported control message"})
                writer.flush()
        except socket.timeout:
            self.record_event({"event": "control_socket_idle_closed"})
        except Exception as exc:
            try:
                writer = conn.makefile("w")
                self._send(writer, {"type": "error", "error": repr(exc)})
                writer.flush()
            except Exception:
                pass
            self.record_event({"event": "control_socket_error", "error": repr(exc)})
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _emit_delivery_event(self, bundle: Bundle) -> None:
        """Send a delivery event over a reusable Unix-domain connection."""
        if self.delivery_socket is None:
            return
        if not isinstance(bundle.payload, dict):
            return

        event = {
            "type": "delivered_bundle",
            "time": time.time(),
            "node": self.node,
            "bundle_id": bundle.bundle_id,
            "src": bundle.src,
            "dst": bundle.dst,
            "hops": bundle.hops,
            "size_bytes": bundle.size_bytes,
            "latency_ms": (time.time() - bundle.created_at) * 1000.0,
            "payload": bundle.payload,
        }
        wire = (json.dumps(event, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")
        with self._delivery_mu:
            for attempt in range(2):
                try:
                    if self._delivery_conn is None:
                        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                        conn.settimeout(2.0)
                        conn.connect(str(self.delivery_socket))
                        self._delivery_conn = conn
                    self._delivery_conn.sendall(wire)
                    self.record_event({
                        "event": "delivery_event_sent",
                        "bundle_id": bundle.bundle_id,
                        "delivery_socket": str(self.delivery_socket),
                        "persistent": True,
                    })
                    return
                except Exception as exc:
                    try:
                        if self._delivery_conn is not None:
                            self._delivery_conn.close()
                    except Exception:
                        pass
                    self._delivery_conn = None
                    if attempt == 1:
                        self.record_event({
                            "event": "delivery_event_failed",
                            "bundle_id": bundle.bundle_id,
                            "delivery_socket": str(self.delivery_socket),
                            "error": repr(exc),
                        })

    # ------------------------------------------------------------------
    # Exchange backoff
    # ------------------------------------------------------------------




    # ------------------------------------------------------------------
    # TCP exchange server
    # ------------------------------------------------------------------




    # ------------------------------------------------------------------
    # TCP exchange client
    # ------------------------------------------------------------------







    # ------------------------------------------------------------------
    # New-bundle push
    # ------------------------------------------------------------------



    # ------------------------------------------------------------------
    # UDP discovery — shared helpers
    # ------------------------------------------------------------------








    # ------------------------------------------------------------------
    # adhoc discovery loop
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # Mesh discovery loop
    # ------------------------------------------------------------------











    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    def run(self) -> None:
        threading.Thread(target=self.tcp_server, daemon=True).start()
        threading.Thread(target=self._transport_stats_loop, daemon=True).start()
        if self.control_socket is not None:
            threading.Thread(target=self._control_socket_server, daemon=True).start()
        self.log(f"discovery_mode={self.discovery_mode}")
        if self.discovery_mode == "mesh":
            self._mesh_discovery_loop()
        else:
            self._adhoc_discovery_loop()


# ---------------------------------------------------------------------------
# CLI helpers
# ---------------------------------------------------------------------------

def inject_bundle(args: argparse.Namespace) -> None:
    """Inject one bundle into the running local DTN daemon.

    With the lightweight in-memory store, a separate --inject process cannot
    write a file that the daemon later discovers.  Instead, it sends the bundle
    as a localhost TCP control message to the daemon's exchange port.
    """
    if args.payload_json is not None:
        try:
            payload = json.loads(args.payload_json)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"invalid --payload-json: {exc}") from exc
    else:
        payload = {"app": "meshpay.demo", "type": "text", "message": args.payload}

    bundle = Bundle.create(src=args.node, dst=args.dst, payload=payload, ttl=args.ttl)

    try:
        conn = socket.create_connection(("127.0.0.1", args.exchange_port), timeout=args.connect_timeout)
        conn.settimeout(args.socket_timeout)
        reader = conn.makefile("r")
        writer = conn.makefile("w")
        writer.write(_encode_message({"type": "inject", "bundle": bundle.to_dict()}))
        writer.flush()
        response = _decode_message(reader.readline())
        conn.close()
    except Exception as exc:
        raise SystemExit(
            f"could not inject into running DTN daemon on tcp/{args.exchange_port}: {exc!r}"
        ) from exc

    if not response or response.get("type") != "inject_ack":
        raise SystemExit(f"invalid inject response: {response!r}")
    if not response.get("stored"):
        error = response.get("error")
        if error:
            raise SystemExit(f"bundle injection failed: {error}")

    print(f"Injected bundle={bundle.bundle_id} src={bundle.src} dst={bundle.dst}")

def parse_peer(peer: str) -> Tuple[str, str, str | None]:
    """Parse a ``--peer name=ip[,mac]`` CLI argument."""
    if "=" not in peer:
        raise argparse.ArgumentTypeError(f"Invalid peer format: {peer!r}. Expected name=ip[,mac]")
    name, value = peer.split("=", 1)
    parts = value.split(",", 1)
    ip  = parts[0].strip()
    mac = parts[1].strip() if len(parts) == 2 else None
    if not name or not ip:
        raise argparse.ArgumentTypeError(f"Invalid peer format: {peer!r}. Expected name=ip[,mac]")
    return name.strip(), ip, mac


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="MeshPay DTN router with medium-specific neighbour discovery"
    )
    parser.add_argument("--node",  required=True)
    parser.add_argument("--store", required=True)
    parser.add_argument(
        "--peer", action="append", type=parse_peer, default=[],
        help="Known peer entry name=ip[,mac]. Mesh mode uses MACs to map station dump output.",
    )
    parser.add_argument("--discovery-mode",   choices=["adhoc", "mesh"], default="adhoc")
    parser.add_argument("--wireless-iface",   help="Wireless interface for mesh mode. Defaults to <node>-wlan0.")
    parser.add_argument("--discovery-port",   type=int,   default=DEFAULT_DISCOVERY_PORT)
    parser.add_argument("--exchange-port",    type=int,   default=DEFAULT_EXCHANGE_PORT)
    parser.add_argument("--discovery-interval",       type=float, default=config.DEFAULT_DISCOVERY_INTERVAL)
    parser.add_argument("--connect-timeout",          type=float, default=config.DEFAULT_CONNECT_TIMEOUT)
    parser.add_argument("--socket-timeout",           type=float, default=config.DEFAULT_SOCKET_TIMEOUT)
    parser.add_argument("--max-backoff",              type=float, default=config.DEFAULT_MAX_BACKOFF)
    parser.add_argument("--max-parallel-exchanges",   type=int,   default=config.DEFAULT_MAX_PARALLEL_EXCHANGES)
    parser.add_argument("--max-bundles-per-exchange", type=int, default=config.DEFAULT_MAX_BUNDLES_PER_EXCHANGE)
    parser.add_argument("--max-bytes-per-exchange", type=int, default=config.DEFAULT_MAX_BYTES_PER_EXCHANGE)
    parser.add_argument("--max-store-bundles", type=int, default=0)
    parser.add_argument("--max-store-bytes", type=int, default=0)
    parser.add_argument("--max-summary-ids", type=int, default=config.DEFAULT_MAX_SUMMARY_IDS)
    parser.add_argument("--max-inbound-exchanges", type=int, default=config.DEFAULT_MAX_INBOUND_EXCHANGES)
    parser.add_argument("--contact-miss-log-interval",type=float, default=config.DEFAULT_CONTACT_MISS_LOG_INTERVAL)
    parser.add_argument("--success-cooldown",         type=float, default=config.DEFAULT_SUCCESS_COOLDOWN)
    parser.add_argument("--control-socket", help="Unix-domain socket for runtime -> daemon bundle injection.")
    parser.add_argument("--delivery-socket", help="Unix-domain socket for daemon -> runtime delivered payload events.")
    parser.add_argument("--trace-file", default=None)
    parser.add_argument("--trace-seed", type=int, default=0)
    parser.add_argument("--trace-scenario", default="preflight")
    parser.add_argument("--trace-role", choices=["user", "authority", "relay", "unknown"], default="unknown")
    parser.add_argument("--inject",       action="store_true")
    parser.add_argument("--dst")
    parser.add_argument("--payload")
    parser.add_argument("--payload-json")
    parser.add_argument("--ttl", type=float, default=config.DEFAULT_BUNDLE_TTL)
    parser.add_argument(
        "--endpoint-group",
        action="append",
        default=[],
        help="BPv7 group/multicast endpoint ID(s) subscribed by this router.",
    )
    parser.add_argument(
        "--quorum-policy",
        choices=["off", "deadline_only", "unauth_vaccine", "merge", "merge_prune", "full"],
        default="off",
        help="Optional QAE quorum-aware forwarding and buffer policy.",
    )
    parser.add_argument(
        "--quorum-deadline",
        type=float,
        default=60.0,
        help="Validation deadline D in seconds for QAE slack calculation.",
    )
    return parser.parse_args()


def run_router(router: DTNRouter) -> None:
    """Use the same bounded, trace-closing signal path for every routing policy."""
    previous = signal.getsignal(signal.SIGTERM)
    def stop_on_term(_signum, _frame) -> None:
        router.running = False
    signal.signal(signal.SIGTERM, stop_on_term)
    try:
        router.run()
    finally:
        router.running = False
        try:
            if os.environ.get("MESHPAY_RADIO_SIDECAR_DIR"):
                from meshpay.telemetry.radio_trace import close_all
                close_all()
        finally:
            if router.trace is not None:
                router.trace.writer.emit({"event": "trace_ended", "reason": "router_shutdown"})
                router.trace.writer.close()
            signal.signal(signal.SIGTERM, previous)


def main() -> None:
    args = parse_args()

    if args.inject:
        if not args.dst:
            raise SystemExit("--inject requires --dst")
        if args.payload is None and args.payload_json is None:
            raise SystemExit("--inject requires --payload or --payload-json")
        inject_bundle(args)
        return

    router = DTNRouter(
        node=args.node,
        store_path=args.store,
        discovery_port=args.discovery_port,
        exchange_port=args.exchange_port,
        discovery_interval=args.discovery_interval,
        connect_timeout=args.connect_timeout,
        socket_timeout=args.socket_timeout,
        max_backoff=args.max_backoff,
        max_parallel_exchanges=args.max_parallel_exchanges,
        max_bundles_per_exchange=args.max_bundles_per_exchange,
        max_bytes_per_exchange=args.max_bytes_per_exchange,
        max_store_bundles=args.max_store_bundles,
        max_store_bytes=args.max_store_bytes,
        contact_miss_log_interval=args.contact_miss_log_interval,
        success_cooldown=args.success_cooldown,
        discovery_mode=args.discovery_mode,
        wireless_iface=args.wireless_iface,
        static_peers=args.peer,
        control_socket=args.control_socket,
        delivery_socket=args.delivery_socket,
        trace_file=args.trace_file, trace_seed=args.trace_seed,
        trace_scenario=args.trace_scenario, trace_role=args.trace_role,
        endpoint_groups=args.endpoint_group,
        quorum_policy=args.quorum_policy,
        quorum_deadline=args.quorum_deadline,
    )
    run_router(router)


if __name__ == "__main__":
    main()
