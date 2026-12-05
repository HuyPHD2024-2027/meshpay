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
from typing import Dict, List, Optional, Set, Tuple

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

from meshpay.dtn.wire import active_wire_encoding, _encode_message, _decode_message

_NONCE_DICT_MAX = 1000
_NONCE_DICT_EVICT_TO = 500

class ContactDiscoveryMixin:
    """Extracted router responsibilities; operates on the router-owned state."""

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
                self._adhoc_unicast_verified_at.pop(peer_node, None)
                self.peers.pop(peer_node, None)
                self.record_event({"event": "adhoc_peer_expired", "peer": peer_node,
                                   "age_s": round(now - last_seen, 3)})
        return dict(self.peers)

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
            "store_digest":  self._local_state_digest(),
            "store_empty":   self.store.is_empty(),
            "time":          time.time(),
        }
        try:
            send_sock.sendto(json.dumps(message).encode("utf-8"), (dst_ip, self.discovery_port))
            self.record_event({"event": "peer_reply_sent", "dst_ip": dst_ip, "nonce": nonce})
        except Exception as exc:
            self.record_event({"event": "peer_reply_failed", "dst_ip": dst_ip, "nonce": nonce, "error": repr(exc)})

    def _send_unicast_probe(
        self,
        send_sock: socket.socket,
        peer_node: str,
        peer_ip: str,
        peer_port: int,
    ) -> None:
        """Verify unicast reachability before launching a blocking TCP connect()."""
        now_mono = time.monotonic()
        # One outstanding reachability attempt per peer/discovery interval.
        if now_mono - self._adhoc_last_unicast_probe_at.get(peer_node, 0.0) < max(0.5, self.discovery_interval):
            self.record_event({"event": "unicast_probe_rate_limited", "peer": peer_node})
            return
        self._adhoc_last_unicast_probe_at[peer_node] = now_mono
        nonce = str(uuid.uuid4())
        message = {
            "type":           "discover",
            "node":           self.node,
            "exchange_port":  self.exchange_port,
            "nonce":          nonce,
            "unicast_probe":  True,
            "store_digest":   self._local_state_digest(),
            "store_empty":    self.store.is_empty(),
            "time":           time.time(),
            "discovery_mode": self.discovery_mode,
        }
        try:
            send_sock.sendto(json.dumps(message).encode("utf-8"), (peer_ip, self.discovery_port))
            self.record_event({
                "event": "unicast_probe_sent",
                "peer": peer_node,
                "peer_ip": peer_ip,
                "peer_port": peer_port,
                "nonce": nonce,
            })
        except Exception as exc:
            self.record_event({
                "event": "unicast_probe_failed",
                "peer": peer_node,
                "peer_ip": peer_ip,
                "nonce": nonce,
                "error": repr(exc),
            })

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
                "unicast_probe": bool(message.get("unicast_probe")),
            })
            if message.get("unicast_probe") and self.discovery_mode == "adhoc":
                now = time.time()
                self.peers[peer_node] = peer_ip
                self._adhoc_peer_last_seen[peer_node] = now
                self._adhoc_unicast_verified_at[peer_node] = now
                self._record_peer_digest(
                    peer_node,
                    message.get("store_digest"),
                    message.get("store_empty"),
                )
                self._reset_peer_backoff(peer_node, peer_ip, peer_port, clear_failure=True)
            # Reply only — broadcast discover alone only proves one-way reachability.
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

            # adhoc: a unicast reply proves bidirectional unicast reachability.
            now = time.time()
            self.peers[peer_node] = peer_ip
            self._adhoc_peer_last_seen[peer_node] = now
            self._adhoc_unicast_verified_at[peer_node] = now
            self._record_peer_digest(
                peer_node,
                message.get("store_digest"),
                message.get("store_empty"),
            )
            self._reset_peer_backoff(peer_node, peer_ip, peer_port, clear_failure=True)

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

            if (
                send_sock is not None
                and now - self._adhoc_unicast_verified_at.get(peer_node, 0.0) > self.adhoc_peer_ttl
            ):
                # Broadcast beacons travel at legacy 6 Mb/s BPSK (~3.4x farther than MCS 7
                # unicast). Verify unicast reachability via UDP before adding to self.peers
                # or launching a 3.0 s blocking TCP connect().
                has_direct = any(b.dst == peer_node for b in self.store.all())
                if (self.node < peer_node or has_direct) and not self._is_peer_in_sync(peer_node):
                    self._send_unicast_probe(send_sock, peer_node, peer_ip, peer_port)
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
                # Optional fair periodic sweep: do not depend solely on beacon arrival order.
                if os.environ.get("MESHPAY_DTN_FAIR_SWEEP", "0") == "1":
                    self._push_new_bundle_to_peers(self._fresh_adhoc_peers(now))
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

