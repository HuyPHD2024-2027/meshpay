#!/usr/bin/env python3

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import os
import random
import socket
import subprocess
import threading
import time
import uuid
import zlib
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from dtn import config
from dtn.bundle import Bundle
from dtn.contact_budget import ContactBudget, ContactBudgetConfig
from dtn.store import BundleStore
from dtn.observations import normalize_router_event
from attacks.relay_policy import RelayFaultPolicy, RelayPolicyConfig, payload_kind


# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

DEFAULT_DISCOVERY_PORT: int = config.DEFAULT_DISCOVERY_PORT
DEFAULT_EXCHANGE_PORT:  int = config.DEFAULT_EXCHANGE_PORT

# Wire encoding mode:
# - "compact_json" (default): unified deterministic single-line JSON with
#   minimal separators, matching the analytical airtime model byte-for-byte.
# - "legacy": historical thresholded plain-JSON / base64(zlib) hybrid encoding.
WIRE_ENCODING_ENV = "MESHPAY_WIRE_ENCODING"
DEFAULT_WIRE_ENCODING = "compact_json"

# Compress only when raw JSON exceeds this size (legacy encoding mode).
_COMPRESS_THRESHOLD_BYTES: int = 512

# Only use the compressed form when it is meaningfully smaller (legacy mode).
_COMPRESS_MIN_RATIO: float = 0.90

# Hard cap on the seen-nonces dict.
_NONCE_DICT_MAX:     int = 1_000
_NONCE_DICT_EVICT_TO: int = 500


# ---------------------------------------------------------------------------
# Wire helpers (module-level — no self needed)
# ---------------------------------------------------------------------------

def active_wire_encoding(wire_encoding: str | None = None) -> str:
    """Return active DTN wire encoding ('compact_json' or 'legacy')."""
    mode = (wire_encoding or os.environ.get(WIRE_ENCODING_ENV) or DEFAULT_WIRE_ENCODING).strip().lower()
    if mode not in {"compact_json", "legacy"}:
        raise ValueError(f"unsupported wire encoding: {mode!r}")
    return mode


def _encode_message(msg: dict, wire_encoding: str | None = None) -> str:
    """Serialise *msg* to a single newline-terminated wire line.

    Under the default ``compact_json`` mode, all control vectors and bundle
    batches use deterministic compact JSON (``separators=(',', ':')``) so
    wire lengths follow exact analytical byte equations. Under ``legacy`` mode,
    messages exceeding 512 bytes use ``base64(zlib(raw))`` when smaller.
    """
    mode = active_wire_encoding(wire_encoding)
    if mode == "compact_json":
        return json.dumps(msg, separators=(",", ":")) + "\n"

    raw = json.dumps(msg).encode("utf-8")
    if len(raw) > _COMPRESS_THRESHOLD_BYTES:
        compressed = zlib.compress(raw, level=1)
        if len(compressed) < len(raw) * _COMPRESS_MIN_RATIO:
            return base64.b64encode(compressed).decode("ascii") + "\n"
    return raw.decode("utf-8") + "\n"


def _decode_message(line: str) -> dict:
    """Deserialise one wire line produced by :func:`_encode_message`."""
    line = line.strip()
    if not line:
        return {}
    if line.startswith("{"):
        try:
            return json.loads(line)
        except Exception:
            return {}
    try:
        return json.loads(zlib.decompress(base64.b64decode(line.encode("ascii"))).decode("utf-8"))
    except Exception:
        try:
            return json.loads(line)
        except Exception:
            return {}


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

class DTNRouter:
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
    ) -> None:
        if discovery_mode not in {"adhoc", "mesh"}:
            raise ValueError("discovery_mode must be one of: adhoc, mesh")

        self.node             = node
        self.store            = BundleStore(
            store_path,
            max_bundles=max_store_bundles,
            max_bytes=max_store_bytes,
        )
        self.relay_fault = RelayFaultPolicy(node)
        self.contact_budget = ContactBudget()
        self.trace = None
        if trace_file is not None:
            from dtn.transport_trace import TransportTrace
            from dtn.tracing import TraceContext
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

        # Incremental exact peer inventories. Summaries advertise a bounded
        # delta; bundle acknowledgements make the knowledge authoritative.
        self._inventory_mu = threading.RLock()
        self._router_epoch = uuid.uuid4().hex
        self._peer_epochs: Dict[str, str] = {}
        self._peer_known_ids: Dict[str, Set[str]] = {}
        self._announced_local_ids: Dict[str, Set[str]] = {}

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
                               "stored_bundles": len(self.store.ids()),
                               "capacity_drops": self.store.diagnostics.get("capacity_drops", 0),
                               "buffer_model": (
                                   "bounded_in_memory_store"
                                   if (self.store.max_bundles > 0 or self.store.max_bytes > 0)
                                   else "unbounded_in_memory_store"
                               )})

    # ------------------------------------------------------------------
    # Wire I/O
    # ------------------------------------------------------------------

    def _send(self, writer, msg: dict) -> int:
        line = _encode_message(msg)
        writer.write(line)
        return len(line.encode("utf-8"))

    def _recv(self, reader) -> Tuple[dict, int]:
        line = reader.readline()
        if not line:
            return {}, 0
        return _decode_message(line), len(line.encode("utf-8"))

    # ------------------------------------------------------------------
    # Bundle serialisation
    # ------------------------------------------------------------------

    def bundle_to_wire(self, bundle: Bundle, peer_node: str) -> dict:
        """Serialise a bundle for transmission (override in subclasses)."""
        return bundle.to_dict()

    def _bundles_to_batch(self, bundles: List[Bundle], peer_node: str) -> dict:
        """Pack bundles unchanged; optional metadata correlates trace receipts."""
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

    def _bounded_bundles(self, bundles: List[Bundle]) -> List[Bundle]:
        """Apply both bundle-count and approximate wire-byte contact budgets."""
        selected: List[Bundle] = []
        used = 0
        for bundle in bundles[: self.max_bundles_per_exchange]:
            estimated = max(1, int(bundle.size_bytes)) + 512
            if selected and used + estimated > self.max_bytes_per_exchange:
                break
            selected.append(bundle)
            used += estimated
        return selected

    def _local_state_digest(self) -> Optional[str]:
        """Return a monotonic store add-version digest, or None to disable digest skipping."""
        return f"{self._router_epoch}:{self.store.add_version}"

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
        """Build a bounded incremental inventory summary for one peer."""
        with self._inventory_mu:
            announced = self._announced_local_ids.setdefault(peer_node, set())
            candidates = [b for b in local_bundles if b.bundle_id not in announced]
            candidates.sort(key=lambda bundle: bundle.created_at, reverse=True)
            ids = [b.bundle_id for b in candidates[: self.max_summary_ids]]
            announced.update(ids)
            # Do not retain IDs already pruned from the local store forever.
            if len(announced) > max(len(local_ids) * 2, self.max_summary_ids * 2):
                announced.intersection_update(local_ids)
        return {
            "type": "summary",
            "node": self.node,
            "epoch": self._router_epoch,
            "ids": ids,
            "store_count": len(local_ids),
            "summary_complete": len(local_ids) <= len(ids),
            "routing": self.summary_metadata(),
        }

    def _observe_peer_inventory(self, peer_node: str, summary: dict) -> Set[str]:
        """Merge a peer's bounded summary and return cumulative exact knowledge."""
        epoch = str(summary.get("epoch", "legacy"))
        ids = {str(bundle_id) for bundle_id in summary.get("ids", [])}
        with self._inventory_mu:
            if self._peer_epochs.get(peer_node) != epoch:
                self._peer_epochs[peer_node] = epoch
                self._peer_known_ids[peer_node] = set()
                self._announced_local_ids[peer_node] = set()
            known = self._peer_known_ids.setdefault(peer_node, set())
            known.update(ids)
            return set(known)

    def _remember_peer_has(self, peer_node: str, bundle_ids) -> None:
        with self._inventory_mu:
            self._peer_known_ids.setdefault(peer_node, set()).update(
                str(bundle_id) for bundle_id in bundle_ids if bundle_id
            )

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

        # Vaccine pruning: drop superseded transfer/signed bundles.
        if isinstance(bundle.payload, dict):
            ptype = bundle.payload.get("type")
            if ptype in {"transfer_order", "signed_transfer_order"}:
                order_id = (
                    bundle.payload.get("data", {}).get("order_id")
                    or bundle.payload.get("data", {}).get("i")
                )
                if order_id and order_id in self.store.confirmed_order_ids:
                    if self.trace is not None:
                        self.record_event({"event": "bundle_dropped", "bundle_id": bundle.bundle_id,
                                           "reason": "superseded_by_confirmation"})
                    return False

        if self.store.has(bundle.bundle_id):
            if self.trace is not None:
                self.record_event({"event": "bundle_dropped", "bundle_id": bundle.bundle_id,
                                   "reason": "duplicate_bundle"})
            return False

        bundle.add_hop(self.node)
        self.store.save(bundle)

        self.record_event({
            "event":      "received",
            "bundle_id":  bundle.bundle_id,
            "src":        bundle.src,
            "dst":        bundle.dst,
            "hops":       bundle.hops,
            "size_bytes": bundle.size_bytes,
        })
        if bundle.is_delivered_to(self.node):
            if self.store.mark_delivered(bundle, self.node):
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

    def _should_attempt_exchange(
        self,
        peer_node: str,
        peer_ip: str,
        peer_port: int,
        force: bool = False,
    ) -> bool:
        key = (peer_node, peer_ip, peer_port)
        now = time.time()
        with self._exchange_mu:
            if key in self._active_exchanges:
                return False
            last    = self._last_attempt.get(key, 0.0)
            backoff = self._backoff.get(key, self.discovery_interval)
            if not force and now - last < backoff:
                return False
            self._active_exchanges.add(key)
            self._last_attempt[key] = now
        return True

    def _finish_exchange_attempt(
        self,
        peer_node: str,
        peer_ip: str,
        peer_port: int,
        success: bool,
        sent_count: int = 0,
        received_count: int = 0,
        deferred: bool = False,
    ) -> None:
        """Update per-peer backoff after an exchange attempt.

        Work-aware policy:
          - Productive exchange (sent or received ≥ 1 bundle): short cooldown
            (0.1 s + jitter) so nodes come back quickly for the next batch.
          - Empty exchange (nothing moved): longer cooldown (empty_sync_cooldown)
            to avoid hammering peers that have nothing new.
          - Failed / deferred exchange: exponential backoff up to max_backoff.
        """
        key = (peer_node, peer_ip, peer_port)
        with self._exchange_mu:
            self._active_exchanges.discard(key)
            current = self._backoff.get(key, self.discovery_interval)

            if success:
                work_done = sent_count + received_count
                if work_done > 0:
                    # Productive — come back quickly for more bundles.
                    self._backoff[key] = 0.0 + random.uniform(0.0, 0.05)
                else:
                    # Empty — back off to avoid idle hammering.
                    self._backoff[key] = self.empty_sync_cooldown + random.uniform(0.0, 0.5)
            elif not deferred:
                self._backoff[key] = min(current * 2.0, self.max_backoff)
                self._last_attempt[key] = time.time()
            else:
                self._last_attempt[key] = time.time() + random.uniform(0.1, 0.3)

    def _reset_peer_backoff(self, peer_node: str, peer_ip: str, peer_port: int) -> None:
        """Clear backoff immediately (called when new bundles arrive)."""
        key = (peer_node, peer_ip, peer_port)
        with self._exchange_mu:
            if key not in self._active_exchanges:
                self._backoff[key] = 0.0

    # ------------------------------------------------------------------
    # TCP exchange server
    # ------------------------------------------------------------------

    def tcp_server(self) -> None:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            # 256-entry backlog: under benchmark load, authority nodes receive
            # up to 12 clients × 8 parallel slots = 96 simultaneous connects.
            # listen(32) silently dropped connections and caused backoff storms.
            server.bind(("0.0.0.0", self.exchange_port))
            server.listen(256)
            server.settimeout(1.0)
        except Exception as exc:
            self.log(f"could not start exchange server: {exc!r}")
            return

        self.log(f"exchange server listening tcp/{self.exchange_port}")

        while self.running:
            try:
                conn, addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            except Exception as exc:
                self.log(f"exchange server accept error: {exc!r}")
                continue

            if not self._incoming_exchange_slots.acquire(blocking=False):
                self.record_event({
                    "event": "incoming_exchange_deferred",
                    "peer_ip": addr[0] if addr else None,
                    "reason": "max_inbound_exchanges_reached",
                })
                conn.close()
                continue
            threading.Thread(
                target=self._handle_incoming_exchange,
                args=(conn, addr),
                daemon=True,
            ).start()

        try:
            server.close()
        except Exception:
            pass

    @staticmethod
    def _enable_tcp_nodelay(conn: Any) -> None:
        """Disable Nagle buffering on TCP sockets while tolerating test doubles."""
        if not hasattr(conn, "setsockopt"):
            return
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

    def _handle_incoming_exchange(self, conn: socket.socket, addr) -> None:
        """Server-side pipelined exchange.

        One TCP contact can carry many exchanges. Protocol per exchange:
            client → opening_summary  (ids + routing metadata)
            server → opening_summary  (ids + routing metadata) + bundle_batch
            client → bundle_batch (+ acknowledgement for server batch)
            server → acknowledgement for client batch
        """
        peer_node: str | None = None
        try:
            self._enable_tcp_nodelay(conn)
            conn.settimeout(self.socket_timeout)
            reader = conn.makefile("r")
            writer = conn.makefile("w")
            while self.running:
                sent_bytes = received_bytes = 0
                request, n = self._recv(reader)
                received_bytes += n
                if not request:
                    return

                # Backward-compatible localhost injection path.
                if request.get("type") == "inject":
                    try:
                        bundle = Bundle.from_dict(request["bundle"])
                        stored = self.remember_bundle(bundle)
                        sent_bytes += self._send(writer, {"type": "inject_ack", "stored": stored})
                        writer.flush()
                    except Exception as exc:
                        sent_bytes += self._send(writer, {"type": "inject_ack", "stored": False, "error": repr(exc)})
                        writer.flush()
                    return

                if request.get("type") != "summary":
                    return

                peer_node = str(request["node"])
                peer_ids = self._observe_peer_inventory(peer_node, request)
                self.observe_peer_summary(peer_node, request)

                local_bundles, local_ids = self.store.snapshot()
                local_bundles = self._relay_visible_bundles(local_bundles, peer_node)
                local_ids = {b.bundle_id for b in local_bundles}
                bundles_for_peer = self._bounded_bundles(
                    self.select_bundles_for_peer(
                        peer_ids, peer_node, local_snapshot=local_bundles
                    )
                )

                sent_bytes += self._send(
                    writer,
                    self._summary_message(peer_node, local_bundles, local_ids),
                )
                sent_bytes += self._send(
                    writer,
                    self._bundles_to_batch(bundles_for_peer, peer_node),
                )
                writer.flush()

                batch_data, n = self._recv(reader)
                received_bytes += n
                if not batch_data:
                    return
                self._remember_peer_has(peer_node, batch_data.get("ack_ids", []))
                if self.trace is not None:
                    self.trace.acknowledge(peer_node, batch_data.get("observation_ack_exchange_id"), batch_data.get("ack_ids", []))
                received_count = self._process_incoming_batch(batch_data, peer_node)
                received_ids = self._batch_bundle_ids(batch_data)

                sent_bytes += self._send(writer, {
                    "type": "exchange_ack",
                    "ids": received_ids,
                    **({"observation_exchange_id": batch_data.get("observation_exchange_id")} if self.trace is not None else {}),
                })
                writer.flush()

                sent_count = len(bundles_for_peer)
                self.exchange_completed(
                    peer_node=peer_node,
                    sent_bundles=bundles_for_peer,
                    received_count=received_count,
                    sent_count=sent_count,
                )
                if sent_count == 0 and received_count < self.max_bundles_per_exchange:
                    with self._sync_state_mu:
                        peer_digest = self._peer_state_digest.get(peer_node)
                    if peer_digest is not None:
                        self._mark_peer_synced(peer_node, self._local_state_digest(), peer_digest)
                else:
                    self._clear_peer_synced(peer_node)
                self.record_event({
                    "event": "incoming_exchange",
                    "peer": peer_node,
                    "peer_ip": addr[0],
                    "sent": sent_count,
                    "received": received_count,
                    "sent_bytes": sent_bytes,
                    "received_bytes": received_bytes,
                    "local_bundle_count": len(local_bundles),
                    "local_id_count": len(local_ids),
                    "peer_id_count": len(peer_ids),
                    "persistent": True,
                    "store_diagnostics": dict(self.store.diagnostics),
                })

        except socket.timeout as exc:
            if peer_node is not None:
                self.record_event({
                    "event": "incoming_session_idle_closed",
                    "peer": peer_node,
                    "peer_ip": addr[0] if addr else None,
                })
            else:
                self.record_event({
                    "event": "incoming_contact_missed",
                    "peer_ip": addr[0] if addr else None,
                    "error": repr(exc),
                })
        except Exception as exc:
            if self._is_expected_contact_failure(exc):
                self.record_event({
                    "event":   "incoming_contact_missed",
                    "peer_ip": addr[0] if addr else None,
                    "error":   repr(exc),
                })
            else:
                self.log(f"incoming exchange error: {exc!r}")
        finally:
            try:
                conn.close()
            except Exception:
                pass
            try:
                self._incoming_exchange_slots.release()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # TCP exchange client
    # ------------------------------------------------------------------

    @staticmethod
    def _is_expected_contact_failure(exc: Exception) -> bool:
        if isinstance(exc, (TimeoutError, socket.timeout)):
            return True
        if isinstance(exc, OSError) and getattr(exc, "errno", None) in {101, 113}:
            return True  # 101: Network unreachable  113: No route to host
        return False

    def _peer_session(self, peer_node: str, peer_ip: str, peer_port: int):
        key = (peer_node, peer_ip, peer_port)
        with self._session_mu:
            existing = self._peer_sessions.get(key)
            if existing is not None:
                return existing
        # Connecting may take seconds. Holding the global session lock here
        # serializes unrelated peers and occupies all outbound exchange slots.
        conn = socket.create_connection((peer_ip, peer_port), timeout=self.connect_timeout)
        reader = writer = None
        try:
            self._enable_tcp_nodelay(conn)
            conn.settimeout(self.socket_timeout)
            reader, writer = conn.makefile("r"), conn.makefile("w")
            session = (conn, reader, writer)
            with self._session_mu:
                existing = self._peer_sessions.get(key)
                if existing is None:
                    self._peer_sessions[key] = session
                    return session
        except BaseException:
            for resource in (writer, reader, conn):
                if resource is not None:
                    resource.close()
            raise
        for resource in (writer, reader, conn):
            resource.close()
        return existing

    def _drop_peer_session(self, peer_node: str, peer_ip: str, peer_port: int) -> None:
        key = (peer_node, peer_ip, peer_port)
        with self._session_mu:
            session = self._peer_sessions.pop(key, None)
        if session is None:
            return
        conn, reader, writer = session
        for resource in (writer, reader, conn):
            try:
                resource.close()
            except Exception:
                pass

    def exchange_with_peer(
        self,
        peer_node: str,
        peer_ip: str,
        peer_port: int,
        force: bool = False,
    ) -> None:
        """Attempt one pipelined TCP summary-vector bundle exchange.

        Protocol:
            client → opening_summary
            server → opening_summary + bundle_batch
            client → bundle_batch          ← selected AFTER receiving server batch
        """
        if peer_node == self.node:
            return
        if not self._should_attempt_exchange(peer_node, peer_ip, peer_port, force=force):
            return

        conn: Optional[socket.socket] = None
        slot_acquired = False
        success       = False
        sent_count    = 0
        received_count = 0
        phase = "connect"

        try:
            slot_acquired = self._exchange_slots.acquire(blocking=False)
            if not slot_acquired:
                self.record_event({
                    "event":     "exchange_deferred",
                    "peer":      peer_node,
                    "peer_ip":   peer_ip,
                    "peer_port": peer_port,
                    "reason":    "max_parallel_exchanges_reached",
                })
                return

            t_conn_start = time.perf_counter()
            conn, reader, writer = self._peer_session(peer_node, peer_ip, peer_port)
            t_ex_start = time.perf_counter()
            connect_ms = (t_ex_start - t_conn_start) * 1000.0
            sent_bytes = received_bytes = 0

            # 1. Snapshot for our id list (used in the opening summary).
            local_bundles, local_ids = self.store.snapshot()

            # 2. Send opening summary immediately (don't wait for server reply).
            phase = "sv_send"
            t_p0 = time.perf_counter()
            sent_bytes += self._send(
                writer,
                self._summary_message(peer_node, local_bundles, local_ids),
            )
            writer.flush()
            t_p1 = time.perf_counter()

            # 3. Receive server opening summary.
            phase = "sv_recv"
            response, n = self._recv(reader)
            t_p2 = time.perf_counter()
            received_bytes += n
            if not response:
                raise ConnectionError("peer closed persistent exchange session")

            peer_ids = self._observe_peer_inventory(peer_node, response)
            self.observe_peer_summary(peer_node, response)

            # 4. Receive server bundle batch.
            phase = "batch_recv"
            batch_data, n = self._recv(reader)
            t_p3 = time.perf_counter()
            received_bytes += n
            received_count = self._process_incoming_batch(batch_data, peer_node)

            # 5. Select bundles WITHOUT local_snapshot so the store is rescanned
            #    and bundles received in step 4 are visible for forwarding here.
            local_bundles, _ = self.store.snapshot()
            bundles_for_peer = self._bounded_bundles(
                self.select_bundles_for_peer(peer_ids, peer_node,
                    local_snapshot=self._relay_visible_bundles(local_bundles, peer_node))
            )
            outgoing_batch = self._bundles_to_batch(bundles_for_peer, peer_node)
            outgoing_batch["ack_ids"] = self._batch_bundle_ids(batch_data)
            if self.trace is not None:
                outgoing_batch["observation_ack_exchange_id"] = batch_data.get("observation_exchange_id")
            t_p4_start = time.perf_counter()
            phase = "batch_send"
            sent_bytes += self._send(writer, outgoing_batch)
            writer.flush()
            t_p4 = time.perf_counter()

            phase = "ack_recv"
            ack, n = self._recv(reader)
            t_p5 = time.perf_counter()
            received_bytes += n
            if ack.get("type") != "exchange_ack":
                raise ConnectionError(f"invalid exchange acknowledgement: {ack!r}")
            self._remember_peer_has(peer_node, ack.get("ids", []))
            if self.trace is not None:
                self.trace.acknowledge(peer_node, ack.get("observation_exchange_id"), ack.get("ids", []))

            sent_count = len(bundles_for_peer)
            if sent_count == 0 and received_count < self.max_bundles_per_exchange:
                with self._sync_state_mu:
                    peer_digest = self._peer_state_digest.get(peer_node)
                if peer_digest is not None:
                    self._mark_peer_synced(peer_node, self._local_state_digest(), peer_digest)
            else:
                self._clear_peer_synced(peer_node)

            if self.discovery_mode == "mesh":
                self._note_mesh_exchange_work(peer_node, peer_ip, peer_port, sent_count, received_count)

            self.exchange_completed(
                peer_node=peer_node,
                sent_bundles=bundles_for_peer,
                received_count=received_count,
                sent_count=sent_count,
            )
            exchange_duration_ms = (t_p5 - t_ex_start) * 1000.0
            self.record_event({
                "event":          "exchange",
                "peer":           peer_node,
                "peer_ip":        peer_ip,
                "peer_port":      peer_port,
                "sent":           sent_count,
                "received":       received_count,
                "sent_bytes":     sent_bytes,
                "received_bytes": received_bytes,
                "local_id_count": len(local_ids),
                "peer_id_count": len(peer_ids),
                "wire_encoding": active_wire_encoding(),
                "exchange_duration_ms": round(exchange_duration_ms, 4),
                "phase_timings_ms": {
                    "connect_ms": round(connect_ms, 4),
                    "sv_send_ms": round((t_p1 - t_p0) * 1000.0, 4),
                    "sv_recv_ms": round((t_p2 - t_p1) * 1000.0, 4),
                    "batch_recv_ms": round((t_p3 - t_p2) * 1000.0, 4),
                    "batch_send_ms": round((t_p4 - t_p4_start) * 1000.0, 4),
                    "ack_recv_ms": round((t_p5 - t_p4) * 1000.0, 4),
                },
                "store_diagnostics": dict(self.store.diagnostics),
            })
            success = True

        except ConnectionError as exc:
            if str(exc) == "peer closed persistent exchange session":
                self.record_event({
                    "event": "peer_session_closed",
                    "peer": peer_node,
                    "peer_ip": peer_ip,
                    "peer_port": peer_port,
                })
            else:
                self.record_event({
                    "event": "exchange_failed",
                    "peer": peer_node,
                    "peer_ip": peer_ip,
                    "peer_port": peer_port,
                    "error": repr(exc),
                    "phase": phase,
                })
                self.log(f"exchange_failed peer={peer_node} ip={peer_ip} error={exc!r}")
        except Exception as exc:
            if self._is_expected_contact_failure(exc):
                self.record_event({
                    "event":     "contact_missed",
                    "peer":      peer_node,
                    "peer_ip":   peer_ip,
                    "peer_port": peer_port,
                    "error":     repr(exc),
                    "phase":     phase,
                })
                self._maybe_log_contact_miss(peer_node, peer_ip, peer_port, exc)
            else:
                self.record_event({
                    "event":     "exchange_failed",
                    "peer":      peer_node,
                    "peer_ip":   peer_ip,
                    "peer_port": peer_port,
                    "error":     repr(exc),
                    "phase":     phase,
                })
                self.log(f"exchange_failed peer={peer_node} ip={peer_ip} error={exc!r}")

        finally:
            if not success and conn is not None:
                self._drop_peer_session(peer_node, peer_ip, peer_port)
            self._finish_exchange_attempt(
                peer_node, peer_ip, peer_port,
                success=success,
                sent_count=sent_count,
                received_count=received_count,
                deferred=not slot_acquired,
            )
            if slot_acquired:
                try:
                    self._exchange_slots.release()
                except Exception:
                    pass

    def _maybe_log_contact_miss(
        self,
        peer_node: str,
        peer_ip: str,
        peer_port: int,
        exc: Exception,
    ) -> None:
        key = (peer_node, peer_ip, peer_port)
        now = time.time()
        if now - self._last_contact_miss_log.get(key, 0.0) < self.contact_miss_log_interval:
            return
        self._last_contact_miss_log[key] = now
        self.log(f"contact_missed peer={peer_node} ip={peer_ip} error={exc!r}")

    def _start_exchange_thread(
        self,
        peer_node: str,
        peer_ip: str,
        peer_port: int,
        force: bool = False,
    ) -> bool:
        key = (peer_node, peer_ip, peer_port)
        with self._scheduled_mu:
            if key in self._scheduled_peers:
                return False
            if not self._schedule_slots.acquire(blocking=False):
                full = True
            else:
                full = False
                self._scheduled_peers.add(key)
        if full:
            self.record_event({"event": "exchange_deferred", "peer": peer_node,
                               "peer_ip": peer_ip, "peer_port": peer_port,
                               "reason": "max_scheduled_workers_reached"})
            return False

        def run() -> None:
            try:
                self.exchange_with_peer(peer_node, peer_ip, peer_port, force=force)
            finally:
                with self._scheduled_mu:
                    self._scheduled_peers.discard(key)
                    self._schedule_slots.release()

        try:
            threading.Thread(target=run, daemon=True).start()
        except BaseException:
            with self._scheduled_mu:
                self._scheduled_peers.discard(key)
                self._schedule_slots.release()
            raise
        return True

    # ------------------------------------------------------------------
    # New-bundle push
    # ------------------------------------------------------------------

    def _push_new_bundle_to_peers(self, peers: Dict[str, str]) -> None:
        """Offer current peers fairly without creating an unbounded thread burst."""
        if not peers:
            self._adhoc_push_pending = False
            return
        unsynced = {node: ip for node, ip in peers.items() if not self._is_peer_in_sync(node)}
        if not unsynced:
            self._adhoc_push_pending = False
            return
        now = time.monotonic()
        if now - self._adhoc_last_push_mono < self._adhoc_push_coalesce_s:
            self._adhoc_push_pending = True
            return
        with self._scheduled_mu:
            slot_available = self._schedule_slots.acquire(blocking=False)
            if slot_available:
                self._schedule_slots.release()
        if not slot_available:
            self._adhoc_push_pending = True
            return
        self._adhoc_last_push_mono = now
        self._adhoc_push_pending = False
        direct = {bundle.dst for bundle in self.store.all()}
        preferred = sorted(node for node in unsynced if node in direct)
        ordinary = sorted(node for node in unsynced if node not in direct and self.node < node)
        if preferred:
            offset = self._adhoc_direct_cursor % len(preferred)
            preferred = preferred[offset:] + preferred[:offset]
            self._adhoc_direct_cursor += 1
        if ordinary:
            offset = self._adhoc_push_cursor % len(ordinary)
            ordinary = ordinary[offset:] + ordinary[:offset]
            self._adhoc_push_cursor += 1
        # Reserve one candidate for relay work when both classes are present.
        # Otherwise a crowded set of direct destinations could starve peers
        # that provide the only multihop path to other destinations.
        direct_quota = max(1, self.max_parallel_exchanges - 1) if ordinary else len(preferred)
        order = preferred[:direct_quota] + ordinary[:1] + preferred[direct_quota:] + ordinary[1:]
        for peer_node in order:
            with self._scheduled_mu:
                slot_available = self._schedule_slots.acquire(blocking=False)
                if slot_available:
                    self._schedule_slots.release()
            if not slot_available:
                self._adhoc_push_pending = True
                break
            self._start_exchange_thread(peer_node, peers[peer_node], self.exchange_port, force=False)

    def _fresh_adhoc_peers(self, now: float | None = None) -> Dict[str, str]:
        """Only a recent unicast discovery reply proves an ad-hoc contact."""
        now = time.time() if now is None else now
        for peer_node, last_seen in list(self._adhoc_peer_last_seen.items()):
            if now - last_seen > self.adhoc_peer_ttl:
                self._adhoc_peer_last_seen.pop(peer_node, None)
                self.peers.pop(peer_node, None)
                self.record_event({"event": "adhoc_peer_expired", "peer": peer_node,
                                   "age_s": round(now - last_seen, 3)})
        return dict(self.peers)

    # ------------------------------------------------------------------
    # UDP discovery — shared helpers
    # ------------------------------------------------------------------

    def _local_broadcast_addresses(self) -> List[str]:
        broadcasts: Set[str] = set()
        try:
            output = subprocess.check_output(
                ["ip", "-o", "-4", "addr", "show", "scope", "global"], text=True
            )
            for line in output.splitlines():
                parts = line.split()
                if "inet" not in parts:
                    continue
                cidr  = parts[parts.index("inet") + 1]
                iface = ipaddress.ip_interface(cidr)
                broadcasts.add(str(iface.network.broadcast_address))
        except Exception as exc:
            self.log(f"could not detect broadcast addresses: {exc!r}")
        if not broadcasts:
            broadcasts.add("255.255.255.255")
        return sorted(broadcasts)

    def _cap_nonce_dict(self) -> None:
        if len(self._seen_discovery_nonces) < _NONCE_DICT_MAX:
            return
        oldest = sorted(self._seen_discovery_nonces, key=self._seen_discovery_nonces.__getitem__)
        for k in oldest[: len(oldest) - _NONCE_DICT_EVICT_TO]:
            del self._seen_discovery_nonces[k]

    def _prune_seen_discovery_nonces(self) -> None:
        now = time.time()
        ttl = max(self.discovery_interval * 5.0, 10.0)
        for n in [n for n, t in self._seen_discovery_nonces.items() if now - t > ttl]:
            del self._seen_discovery_nonces[n]

    def _send_discovery_request(self, send_sock: socket.socket, targets: List[str]) -> None:
        nonce   = str(uuid.uuid4())
        message = {
            "type":           "discover",
            "node":           self.node,
            "exchange_port":  self.exchange_port,
            "nonce":          nonce,
            "time":           time.time(),
            "discovery_mode": self.discovery_mode,
        }
        encoded = json.dumps(message).encode("utf-8")
        sent = failed = 0
        for target in targets:
            try:
                send_sock.sendto(encoded, (target, self.discovery_port))
                sent += 1
            except Exception as exc:
                failed += 1
                self.record_event({"event": "discovery_request_failed", "target": target, "nonce": nonce, "error": repr(exc)})
        self.record_event({"event": "discovery_request_sent", "targets": targets, "sent": sent, "failed": failed, "nonce": nonce})

    def _send_peer_reply(self, send_sock: socket.socket, dst_ip: str, nonce: str | None) -> None:
        message = {
            "type":          "peer",
            "node":          self.node,
            "exchange_port": self.exchange_port,
            "nonce":         nonce,
            "time":          time.time(),
        }
        try:
            send_sock.sendto(json.dumps(message).encode("utf-8"), (dst_ip, self.discovery_port))
            self.record_event({"event": "peer_reply_sent", "dst_ip": dst_ip, "nonce": nonce})
        except Exception as exc:
            self.record_event({"event": "peer_reply_failed", "dst_ip": dst_ip, "nonce": nonce, "error": repr(exc)})

    def _send_adhoc_beacon(self, send_sock: socket.socket, targets: List[str]) -> None:
        now = time.time()
        for peer_node, seen in list(self._adhoc_heard_peers.items()):
            if now - seen > self.adhoc_peer_ttl:
                self._adhoc_heard_peers.pop(peer_node, None)
        heard = sorted(self._adhoc_heard_peers)
        message = {
            "type":          "beacon",
            "node":          self.node,
            "exchange_port": self.exchange_port,
            "store_digest":  self._local_state_digest(),
            "store_empty":   self.store.is_empty(),
            "heard":         heard,
            "time":          now,
        }
        encoded = json.dumps(message).encode("utf-8")
        sent = failed = 0
        for target in targets:
            try:
                send_sock.sendto(encoded, (target, self.discovery_port))
                sent += 1
            except Exception as exc:
                failed += 1
                self.record_event({"event": "beacon_failed", "target": target, "error": repr(exc)})
        self.record_event({"event": "beacon_sent", "targets": targets, "sent": sent, "failed": failed, "heard_count": len(heard)})

    def _handle_discovery_message(
        self,
        message: dict,
        addr,
        send_sock: socket.socket,
    ) -> None:
        msg_type  = message.get("type")
        peer_node = message.get("node")
        if not peer_node or peer_node == self.node:
            return

        peer_ip   = addr[0]
        peer_port = int(message.get("exchange_port", self.exchange_port))
        nonce     = message.get("nonce")

        if msg_type == "discover":
            if nonce:
                if nonce in self._seen_discovery_nonces:
                    return
                self._cap_nonce_dict()
                self._seen_discovery_nonces[nonce] = time.time()
            self.record_event({
                "event": "discovery_request_received",
                "peer": peer_node, "peer_ip": peer_ip,
                "peer_port": peer_port, "nonce": nonce,
            })
            # Reply only — do NOT record as a usable peer yet.
            # A broadcast packet only proves one-way reachability.
            self._send_peer_reply(send_sock, peer_ip, nonce)
            return

        if msg_type == "peer":
            self.record_event({
                "event": "peer_reply_received",
                "peer": peer_node, "peer_ip": peer_ip,
                "peer_port": peer_port, "nonce": nonce,
            })
            if self.discovery_mode == "mesh":
                self._remember_mesh_reachable_peer(peer_node, peer_ip, peer_port, source="peer_reply")
                return

            # adhoc: a unicast reply proves bidirectional reachability.
            self.peers[peer_node] = peer_ip
            self._adhoc_peer_last_seen[peer_node] = time.time()
            digest_changed = self._record_peer_digest(
                peer_node,
                message.get("store_digest"),
                message.get("store_empty"),
            )
            if digest_changed:
                self._reset_peer_backoff(peer_node, peer_ip, peer_port)

            # Only the lexicographically smaller node initiates to avoid
            # simultaneous duplicate connections.
            # Respect peer backoff and active exchanges (force=False).
            if self.node < peer_node:
                if self._is_peer_in_sync(peer_node):
                    self.record_event({
                        "event": "peer_reply_exchange_skipped_in_sync",
                        "peer": peer_node, "peer_ip": peer_ip, "peer_port": peer_port,
                    })
                    return
                self.record_event({
                    "event": "peer_reply_exchange_initiated",
                    "peer": peer_node, "peer_ip": peer_ip, "peer_port": peer_port,
                })
                self._start_exchange_thread(peer_node, peer_ip, peer_port, force=False)
            else:
                self.record_event({
                    "event": "peer_reply_exchange_skipped_symmetry",
                    "peer": peer_node, "peer_ip": peer_ip, "peer_port": peer_port,
                })
            return

        if msg_type == "beacon":
            now = time.time()
            self._adhoc_heard_peers[peer_node] = now
            digest_changed = self._record_peer_digest(
                peer_node,
                message.get("store_digest"),
                message.get("store_empty"),
            )
            if digest_changed:
                self._reset_peer_backoff(peer_node, peer_ip, peer_port)
            heard = message.get("heard") or []
            bidirectional = self.node in heard
            self.record_event({
                "event": "beacon_received",
                "peer": peer_node, "peer_ip": peer_ip,
                "peer_port": peer_port, "bidirectional": bidirectional,
            })
            if not bidirectional:
                return
            if self.discovery_mode == "mesh":
                self._remember_mesh_reachable_peer(peer_node, peer_ip, peer_port, source="beacon")
                return

            self.peers[peer_node] = peer_ip
            self._adhoc_peer_last_seen[peer_node] = now
            if not (self.node < peer_node):
                self.record_event({
                    "event": "beacon_exchange_skipped_symmetry",
                    "peer": peer_node, "peer_ip": peer_ip, "peer_port": peer_port,
                })
                return
            if self._is_peer_in_sync(peer_node):
                self.record_event({
                    "event": "beacon_exchange_skipped_in_sync",
                    "peer": peer_node, "peer_ip": peer_ip, "peer_port": peer_port,
                })
                return
            self.record_event({
                "event": "beacon_exchange_initiated",
                "peer": peer_node, "peer_ip": peer_ip, "peer_port": peer_port,
            })
            self._start_exchange_thread(peer_node, peer_ip, peer_port, force=False)

    # ------------------------------------------------------------------
    # adhoc discovery loop
    # ------------------------------------------------------------------

    def _adhoc_discovery_loop(self) -> None:
        recv_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        recv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            recv_sock.bind(("0.0.0.0", self.discovery_port))
        except Exception as exc:
            self.log(f"could not bind UDP discovery socket: {exc!r}")
            return
        recv_sock.settimeout(1.0)

        send_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        send_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        broadcasts = self._local_broadcast_addresses()

        self.log(f"UDP neighbour discovery active udp/{self.discovery_port}")
        self.log(f"broadcast targets={broadcasts}")
        self.log(
            f"discovery_interval={self.discovery_interval}s "
            f"connect_timeout={self.connect_timeout}s "
            f"socket_timeout={self.socket_timeout}s "
            f"max_parallel_exchanges={self.max_parallel_exchanges}"
        )

        next_discovery = time.time() + random.uniform(0.0, self.discovery_interval)

        while self.running:
            now = time.time()
            if self._adhoc_push_pending and time.monotonic() - self._adhoc_last_push_mono >= self._adhoc_push_coalesce_s:
                self._push_new_bundle_to_peers(self._fresh_adhoc_peers(now))

            if now >= next_discovery:
                self._prune_seen_discovery_nonces()
                self._fresh_adhoc_peers(now)
                all_static = [
                    ip for node, (ip, _mac) in self.static_peers.items()
                    if node != self.node
                ]
                # Passive periodic broadcast beacon replaces broadcast+unicast-reply
                # implosion. Only fall back to unicast static probing if no subnet
                # broadcast address exists.
                probe_targets = list(broadcasts)
                if not broadcasts and all_static:
                    window = min(2, len(all_static))
                    for i in range(window):
                        probe_targets.append(all_static[(self._adhoc_probe_cursor + i) % len(all_static)])
                    self._adhoc_probe_cursor = (self._adhoc_probe_cursor + window) % len(all_static)
                self._send_adhoc_beacon(send_sock, list(dict.fromkeys(probe_targets)))
                next_discovery = now + self.discovery_interval + random.uniform(0.0, self.discovery_interval * 0.25)

            # Check for new bundles BEFORE blocking on recvfrom so the push
            # fires regardless of whether a UDP packet arrived this iteration.
            if self.store.new_bundle_event.is_set():
                self.store.new_bundle_event.clear()
                self._push_new_bundle_to_peers(self._fresh_adhoc_peers(now))

            try:
                recv_sock.settimeout(self._adhoc_push_coalesce_s if self._adhoc_push_pending else 0.25)
                data, addr = recv_sock.recvfrom(4096)
                self._handle_discovery_message(json.loads(data.decode("utf-8")), addr, send_sock)
            except socket.timeout:
                pass
            except Exception:
                continue

        for sock in (recv_sock, send_sock):
            try:
                sock.close()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Mesh discovery loop
    # ------------------------------------------------------------------

    def _mesh_neighbor_macs(self) -> Set[str]:
        try:
            output = subprocess.check_output(
                ["iw", "dev", self.wireless_iface, "station", "dump"],
                text=True, stderr=subprocess.STDOUT, timeout=15.0,
            )
        except FileNotFoundError:
            self.log("mesh discovery requires the `iw` command")
            return set()
        except Exception as exc:
            self.record_event({"event": "mesh_neighbor_scan_failed", "iface": self.wireless_iface, "error": repr(exc)})
            return set()

        macs: Set[str] = set()
        for line in output.splitlines():
            line = line.strip()
            if not line.startswith("Station "):
                continue
            parts = line.split()
            if len(parts) >= 2:
                mac = self._normalize_mac(parts[1])
                if mac:
                    macs.add(mac)
        return macs

    def _remember_mesh_reachable_peer(
        self,
        peer_node: str,
        peer_ip: str,
        peer_port: int,
        source: str,
    ) -> None:
        now = time.time()
        self.peers[peer_node] = peer_ip
        self.mesh_reachable_peers[peer_node] = (peer_ip, peer_port, now)

        if now - self._last_mesh_reachable_log.get(peer_node, 0.0) >= max(self.discovery_interval * 5.0, 5.0):
            self._last_mesh_reachable_log[peer_node] = now
            self.record_event({
                "event": "mesh_peer_reachable",
                "peer": peer_node, "peer_ip": peer_ip,
                "peer_port": peer_port, "source": source,
            })

    def _prune_mesh_reachable_peers(self) -> None:
        now     = time.time()
        expired = [n for n, (_ip, _port, seen) in self.mesh_reachable_peers.items()
                   if now - seen > self.mesh_peer_ttl]
        for n in expired:
            del self.mesh_reachable_peers[n]

    def _select_mesh_probe_peers(self, station_peers: Set[str]) -> List[str]:
        """Paced probe list prioritising recently-reachable peers."""
        now = time.time()
        recently_reachable = {
            node for node, (_ip, _port, seen) in self.mesh_reachable_peers.items()
            if now - seen < self.mesh_peer_ttl
        }
        priority = (set(station_peers) | recently_reachable) & set(self.static_peers)
        selected = [n for n in sorted(priority) if n != self.node]

        all_known = sorted(self.static_peers)
        target    = max(self.mesh_probe_peers_per_round, len(selected))
        attempts  = 0
        while len(selected) < target and attempts < len(all_known):
            peer_node = all_known[self._mesh_probe_cursor % len(all_known)]
            self._mesh_probe_cursor += 1
            attempts += 1
            if peer_node not in selected and peer_node != self.node:
                selected.append(peer_node)
        return selected

    def _note_mesh_exchange_work(
        self,
        peer_node: str,
        peer_ip: str,
        peer_port: int,
        sent_count: int,
        received_count: int,
    ) -> None:
        key = (peer_node, peer_ip, peer_port)
        if sent_count == 0 and received_count == 0:
            jitter   = random.uniform(0.0, 0.2)
            cooldown = max(self.empty_sync_cooldown + jitter, min(self.discovery_interval, 0.25))
            self._mesh_empty_sync[key] = (time.time() + cooldown, len(self.store.ids()))
        else:
            self._mesh_empty_sync.pop(key, None)

    def _mesh_empty_sync_remaining(self, peer_node: str, peer_ip: str, peer_port: int) -> float:
        key   = (peer_node, peer_ip, peer_port)
        entry = self._mesh_empty_sync.get(key)
        if entry is None:
            return 0.0
        until, bundle_count = entry
        remaining = until - time.time()
        if remaining <= 0.0 or len(self.store.ids()) > bundle_count:
            self._mesh_empty_sync.pop(key, None)
            # New bundles arrived since the empty-sync was recorded: mark this
            # peer so _schedule_mesh_exchanges can bypass the symmetry guard
            # and initiate an exchange even if self.node >= peer_node.
            self._mesh_bypass_symmetry.add(peer_node)
            return 0.0
        return remaining

    def _mesh_exchange_backoff_remaining(self, peer_node: str, peer_ip: str, peer_port: int) -> float:
        key = (peer_node, peer_ip, peer_port)
        now = time.time()
        with self._exchange_mu:
            if key in self._active_exchanges:
                return self.max_backoff
            last    = self._last_attempt.get(key, 0.0)
            backoff = self._backoff.get(key, self.discovery_interval)
            return max(0.0, backoff - (now - last))

    def _mesh_direct_destination_peers(self) -> Set[str]:
        """Return reachable peers that are final destinations of local bundles."""
        reachable = set(self.mesh_reachable_peers)
        with self._inventory_mu:
            known_by_peer = {
                peer: set(self._peer_known_ids.get(peer, set()))
                for peer in reachable
            }
        return {
            bundle.dst
            for bundle in self.store.all()
            if bundle.dst in reachable
            and bundle.bundle_id not in known_by_peer.get(bundle.dst, set())
        }

    def _schedule_mesh_exchanges(self) -> None:
        self._prune_mesh_reachable_peers()
        direct_peers = self._mesh_direct_destination_peers()
        ordinary = sorted(set(self.mesh_reachable_peers) - direct_peers)
        candidates = sorted(direct_peers) + ordinary
        if direct_peers:
            # Direct work is intentionally reconsidered from the head on every
            # wake-up; ordinary peers retain round-robin behavior otherwise.
            self._mesh_exchange_cursor = 0
        if not candidates:
            return

        scheduled = inspected = 0
        while scheduled < self.mesh_exchange_peers_per_tick and inspected < len(candidates):
            peer_node = candidates[self._mesh_exchange_cursor % len(candidates)]
            self._mesh_exchange_cursor += 1
            inspected += 1

            peer_ip, peer_port, _ = self.mesh_reachable_peers[peer_node]
            direct = peer_node in direct_peers

            # Check empty-sync status first — this may set the symmetry bypass
            # flag if new bundles have arrived since the last empty exchange.
            empty_remaining = self._mesh_empty_sync_remaining(peer_node, peer_ip, peer_port)

            bypass_symmetry = peer_node in self._mesh_bypass_symmetry
            if bypass_symmetry:
                self._mesh_bypass_symmetry.discard(peer_node)

            if self.node >= peer_node and not bypass_symmetry and not direct:
                self.record_event({"event": "mesh_exchange_skipped_symmetry", "peer": peer_node, "peer_ip": peer_ip, "peer_port": peer_port})
                continue

            if not direct and self._mesh_exchange_backoff_remaining(peer_node, peer_ip, peer_port) > 0.0:
                self.record_event({"event": "mesh_exchange_skipped_backoff", "peer": peer_node, "peer_ip": peer_ip, "peer_port": peer_port})
                continue

            if empty_remaining > 0.0 and not direct:
                self.record_event({"event": "mesh_exchange_skipped_no_work", "peer": peer_node, "peer_ip": peer_ip, "peer_port": peer_port})
                continue

            self.record_event({
                "event": "mesh_exchange_scheduled_direct" if direct else "mesh_exchange_scheduled",
                "peer": peer_node,
                "peer_ip": peer_ip,
                "peer_port": peer_port,
                "bypass_symmetry": bypass_symmetry,
                "direct_destination": direct,
            })
            jitter = random.uniform(0.0, 0.5)
            threading.Timer(jitter, self._start_exchange_thread, args=(peer_node, peer_ip, peer_port, False)).start()
            scheduled += 1

        if scheduled == 0:
            self.record_event({"event": "mesh_exchange_skipped_no_budget", "reachable_peers": len(candidates)})

    def _mesh_discovery_loop(self) -> None:
        recv_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        recv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            recv_sock.bind(("0.0.0.0", self.discovery_port))
        except Exception as exc:
            self.log(f"could not bind mesh UDP discovery socket: {exc!r}")
            return
        recv_sock.settimeout(0.25)

        send_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        send_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        broadcasts = self._local_broadcast_addresses()

        self.log(
            f"mesh neighbour discovery active iface={self.wireless_iface} "
            f"known_peers={len(self.static_peers)} mac_peers={len(self.peers_by_mac)}"
        )
        self.log(
            f"discovery_interval={self.discovery_interval}s "
            f"connect_timeout={self.connect_timeout}s "
            f"socket_timeout={self.socket_timeout}s "
            f"max_parallel_exchanges={self.max_parallel_exchanges}"
        )

        next_scan = time.time() + random.uniform(0.0, self.discovery_interval)

        while self.running:
            now = time.time()

            if now >= next_scan:
                neighbor_macs = self._mesh_neighbor_macs()
                if not neighbor_macs:
                    self.record_event({"event": "mesh_station_scan_empty", "iface": self.wireless_iface})
                    self._send_discovery_request(send_sock, broadcasts)

                station_peers: Set[str] = set()
                for mac in sorted(neighbor_macs):
                    peer = self.peers_by_mac.get(mac)
                    if peer is None:
                        if now - self._last_mesh_unknown_log.get(mac, 0.0) >= max(self.discovery_interval * 10.0, 10.0):
                            self._last_mesh_unknown_log[mac] = now
                            self.record_event({"event": "mesh_neighbor_unknown_mac", "iface": self.wireless_iface, "peer_mac": mac})
                        continue

                    peer_node, peer_ip = peer
                    station_peers.add(peer_node)
                    self._remember_mesh_reachable_peer(peer_node, peer_ip, self.exchange_port, source="station_dump")

                    if now - self._last_mesh_neighbor_log.get(peer_node, 0.0) >= max(self.discovery_interval * 5.0, 5.0):
                        self._last_mesh_neighbor_log[peer_node] = now
                        self.record_event({
                            "event": "mesh_neighbor_seen",
                            "iface": self.wireless_iface,
                            "peer": peer_node, "peer_ip": peer_ip,
                            "peer_mac": mac, "peer_port": self.exchange_port,
                        })

                probe_peers = self._select_mesh_probe_peers(station_peers)
                probe_ips   = [self.static_peers[n][0] for n in probe_peers if n in self.static_peers]
                self._prune_seen_discovery_nonces()
                self._send_discovery_request(send_sock, probe_ips)
                self._schedule_mesh_exchanges()
                next_scan = now + self.discovery_interval + random.uniform(0.0, self.discovery_interval * 0.25)

            # Check for new bundles BEFORE blocking on recvfrom so the push
            # fires regardless of whether a UDP packet arrived this iteration.
            if self.store.new_bundle_event.is_set():
                self.store.new_bundle_event.clear()
                # Reset backoff for ALL reachable peers, not just scheduled ones
                for peer_node, (peer_ip, peer_port, _) in list(self.mesh_reachable_peers.items()):
                    self._reset_peer_backoff(peer_node, peer_ip, peer_port)
                self._schedule_mesh_exchanges()

            try:
                data, addr = recv_sock.recvfrom(4096)
                self._handle_discovery_message(json.loads(data.decode("utf-8")), addr, send_sock)
            except socket.timeout:
                pass
            except Exception:
                continue

        for sock in (recv_sock, send_sock):
            try:
                sock.close()
            except Exception:
                pass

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
    return parser.parse_args()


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
    )
    router.run()


if __name__ == "__main__":
    main()
