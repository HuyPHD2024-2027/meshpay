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
from typing import Any, Dict, List, Optional, Set, Tuple

from meshpay.dtn import config
from meshpay.dtn.bundle import Bundle
from meshpay.dtn.contact_budget import ContactBudget, ContactBudgetConfig
from meshpay.dtn.store import BundleStore
from meshpay.telemetry.observations import normalize_router_event
from meshpay.telemetry.tcp_diagnostics import enabled as diag_enabled, observe as diag, snapshot as tcp_snapshot, socket_endpoints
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

class TCPExchangeMixin:
    """Extracted router responsibilities; operates on the router-owned state."""

    def _send(self, writer, msg: dict) -> int:
        line = _encode_message(msg)
        writer.write(line)
        size = len(line.encode("utf-8"))
        if msg.get("type") == "summary" and self.store.max_bytes and self.trace:
            self.trace.record_event(dict(event="summary_sent", size_bytes=size,
                routing_bytes=len(_encode_message(msg["routing"]).encode()) if msg.get("routing") else 0))
        radio_session = getattr(writer, "radio_session", None)
        if radio_session is not None:
            radio_session.message("send", msg, size)
            if msg.get("type") == "bundle_batch":
                for item in msg["bundles"]:
                    if item.get("direct_only"):
                        self.record_event({"event": "direct_batch_written",
                                           "bundle_id": item["bundle_id"],
                                           "batch_bytes": size,
                                           "session_round": radio_session.ordinal})
        return size

    def _recv(self, reader) -> Tuple[dict, int]:
        line = reader.readline()
        if not line:
            return {}, 0
        message, size = _decode_message(line), len(line.encode("utf-8"))
        radio_session = getattr(reader, "radio_session", None)
        if radio_session is not None:
            radio_session.message("receive", message, size)
        return message, size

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
                self._failed_peers.discard(key)
                self._adhoc_unicast_verified_at[peer_node] = time.time()
                work_done = sent_count + received_count
                if work_done > 0:
                    # Productive — come back quickly for more bundles.
                    self._backoff[key] = 0.0 + random.uniform(0.0, 0.05)
                else:
                    # Empty — back off to avoid idle hammering.
                    self._backoff[key] = self.empty_sync_cooldown + random.uniform(0.0, 0.5)
            elif not deferred:
                self._failed_peers.add(key)
                self._backoff[key] = min(current * 2.0, self.max_backoff)
                self._last_attempt[key] = time.time()
                if self.discovery_mode == "adhoc":
                    self.peers.pop(peer_node, None)
                    self._adhoc_peer_last_seen.pop(peer_node, None)
                    self._adhoc_unicast_verified_at.pop(peer_node, None)
            else:
                self._last_attempt[key] = time.time() + random.uniform(0.1, 0.3)

    def _reset_peer_backoff(
        self,
        peer_node: str,
        peer_ip: str,
        peer_port: int,
        *,
        clear_failure: bool = False,
    ) -> None:
        """Clear backoff immediately when new bundles arrive (unless peer is failing)."""
        key = (peer_node, peer_ip, peer_port)
        with self._exchange_mu:
            if clear_failure:
                self._failed_peers.discard(key)
            if key not in self._active_exchanges and key not in self._failed_peers:
                self._backoff[key] = 0.0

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
            if diag_enabled(self):
                diag(self, "inbound_admitted", socket_id=id(conn), peer_ip=addr[0])
            try:
                threading.Thread(
                    target=self._handle_incoming_exchange,
                    args=(conn, addr),
                    daemon=True,
                ).start()
            except Exception as exc:
                self._close_exchange_resources(conn)
                self._incoming_exchange_slots.release()
                if diag_enabled(self):
                    diag(self, "inbound_released", socket_id=id(conn), peer_ip=addr[0],
                         phase="worker_start_failed")
                self.log(f"inbound exchange worker start failed: {exc!r}")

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
        diagnostic = diag_enabled(self)
        inbound_phase = "setup"
        completed_rounds = 0
        reader = writer = None
        try:
            self._enable_tcp_nodelay(conn)
            conn.settimeout(self.socket_timeout)
            from meshpay.telemetry.radio_trace import makefiles
            reader, writer = makefiles(conn, self.node, initiator=False)
            while self.running:
                sent_bytes = received_bytes = 0
                inbound_phase = "idle_or_summary"
                if diagnostic:
                    diag(self, "inbound_wait", socket_id=id(conn), peer=peer_node, peer_ip=addr[0], completed_rounds=completed_rounds)
                request, n = self._recv(reader)
                inbound_phase = "processing_summary"
                if diagnostic:
                    diag(self, "inbound_read", socket_id=id(conn), peer=peer_node, peer_ip=addr[0], message_type=request.get("type"), tcp_info=tcp_snapshot(conn))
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
                if not request.get("contact_continuation") or hasattr(self,"opportunity"):
                    self.observe_peer_summary(peer_node, request)

                # Retain all stored/delivered bundle IDs in local_ids so the peer
                # does not re-transmit already-delivered bundles on subsequent contacts
                # or continuous-contact rounds, while keeping local_bundles filtered
                # to relay-visible bundles for outbound forwarding.
                local_bundles, local_ids = self.store.snapshot()
                local_bundles = self._relay_visible_bundles(local_bundles, peer_node)
                opening = self._summary_message(peer_node, local_bundles, local_ids)
                bundles_for_peer = self._bounded_bundles(
                    self.select_bundles_for_peer(
                        peer_ids, peer_node, local_snapshot=local_bundles
                    ), len(_encode_message(opening).encode()) if self.store.max_bytes else 0
                )

                sent_bytes += self._send(
                    writer,
                    opening,
                )
                sent_bytes += self._send(
                    writer,
                    self._bundles_to_batch(bundles_for_peer, peer_node),
                )
                writer.flush()

                inbound_phase = "batch_recv"
                batch_data, n = self._recv(reader)
                inbound_phase = "batch_process"
                received_bytes += n
                if not batch_data:
                    return
                sent_ids = {b.bundle_id for b in bundles_for_peer}
                acknowledged = sorted(sent_ids.intersection(batch_data.get("ack_ids", [])))
                self._remember_peer_has(peer_node, acknowledged, batch_data.get("ack_inventory"))
                if self.trace is not None:
                    self.trace.acknowledge(peer_node, batch_data.get("observation_ack_exchange_id"), acknowledged)
                received_count = self._process_incoming_batch(batch_data, peer_node)
                received_ids, receipt = self._retained_batch_receipt(batch_data)

                sent_bytes += self._send(writer, {
                    "type": "exchange_ack",
                    "ids": received_ids,
                    **receipt,
                    **({"observation_exchange_id": batch_data.get("observation_exchange_id")} if self.trace is not None else {}),
                })
                writer.flush()
                inbound_phase = "completed"
                completed_rounds += 1
                if diagnostic:
                    diag(self, "inbound_round_complete", socket_id=id(conn), peer=peer_node, peer_ip=addr[0], tcp_info=tcp_snapshot(conn))

                sent_count = len(bundles_for_peer)
                self.exchange_completed(
                    peer_node=peer_node,
                    sent_bundles=[b for b in bundles_for_peer if b.bundle_id in acknowledged],
                    received_count=received_count,
                    sent_count=sent_count,
                )
                if sent_count == 0 and not batch_data.get("bundles"):
                    with self._sync_state_mu:
                        peer_digest = self._peer_state_digest.get(peer_node)
                    if peer_digest is not None:
                        self._mark_peer_synced(peer_node, self._local_state_digest(), peer_digest)
                else:
                    self._clear_peer_synced(peer_node)
                if self.discovery_mode == "adhoc":
                    now_ts = time.time()
                    self.peers[peer_node] = addr[0]
                    self._adhoc_peer_last_seen[peer_node] = now_ts
                    self._adhoc_unicast_verified_at[peer_node] = now_ts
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
            if diagnostic:
                diag(self, "inbound_error", socket_id=id(conn), peer=peer_node, peer_ip=addr[0], phase=inbound_phase, error=repr(exc), tcp_info=tcp_snapshot(conn))
            if peer_node is not None and inbound_phase == "idle_or_summary":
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
            if diagnostic:
                diag(self, "inbound_error", socket_id=id(conn), peer=peer_node, peer_ip=addr[0], phase=inbound_phase, error=repr(exc), tcp_info=tcp_snapshot(conn))
            if self._is_expected_contact_failure(exc):
                self.record_event({
                    "event":   "incoming_contact_missed",
                    "peer_ip": addr[0] if addr else None,
                    "error":   repr(exc),
                })
            else:
                self.log(f"incoming exchange error: {exc!r}")
        finally:
            self._close_exchange_resources(conn, reader, writer)
            try:
                self._incoming_exchange_slots.release()
            except Exception:
                pass
            else:
                if diagnostic:
                    diag(self, "inbound_released", socket_id=id(conn), peer=peer_node,
                         peer_ip=addr[0], phase=inbound_phase)

    @staticmethod
    def _close_exchange_resources(conn, reader=None, writer=None):
        """Close the socket and both makefile references, even after partial setup."""
        # Abort pending I/O before closing buffered wrappers; do not flush a
        # partially failed protocol round onto a live connection.
        try:
            conn.shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):
            pass
        for resource in (writer, reader, conn):
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    pass

    @staticmethod
    def _cached_socket_closed(conn):
        """Detect only observable terminal TCP state/EOF; never probe the wire."""
        if not isinstance(conn, socket.socket):
            return False
        if conn.fileno() < 0:
            return True
        # TCP_CLOSE, TCP_CLOSE_WAIT, TCP_LAST_ACK. No read, probe or timeout change.
        info = tcp_snapshot(conn)
        return info is not None and info.get("state") in {7, 8, 9}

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
        if existing is not None and self._cached_socket_closed(existing[0]):
            with self._session_mu:
                if self._peer_sessions.get(key) is existing:
                    self._peer_sessions.pop(key)
                else:
                    existing = None
            if existing is not None:
                diag(self, "stale_session_evicted", peer=peer_node, peer_ip=peer_ip)
                self._close_exchange_resources(*existing)
            with self._session_mu:
                existing = self._peer_sessions.get(key)
        if existing is not None:
            if diag_enabled(self):
                diag(self, "session_reused", peer=peer_node, peer_ip=peer_ip, socket_id=id(existing[0]), tcp_info=tcp_snapshot(existing[0]))
            return existing
        # Connecting may take seconds. Holding the global session lock here
        # serializes unrelated peers and occupies all outbound exchange slots.
        diagnostic = diag_enabled(self)
        if diagnostic:
            diag(self, "connect_start", peer=peer_node, peer_ip=peer_ip, peer_port=peer_port)
        connect_begin_wall = time.time() if diagnostic else None
        connect_begin_ns = time.monotonic_ns()
        try:
            conn = socket.create_connection((peer_ip, peer_port), timeout=self.connect_timeout)
        except Exception as exc:
            if diagnostic:
                diag(self, "connect_end", peer=peer_node, peer_ip=peer_ip, begin_ns=connect_begin_ns, end_ns=time.monotonic_ns(), begin_wall=connect_begin_wall, end_wall=time.time(), peer_port=peer_port, success=False, error=repr(exc))
            raise
        connect_end_ns = time.monotonic_ns()
        if diagnostic:
            diag(self, "connect_end", peer=peer_node, peer_ip=peer_ip, begin_ns=connect_begin_ns, end_ns=connect_end_ns, begin_wall=connect_begin_wall, end_wall=time.time(), peer_port=peer_port, success=True, socket_id=id(conn), tcp_info=tcp_snapshot(conn), endpoints=socket_endpoints(conn))
        reader = writer = None
        try:
            self._enable_tcp_nodelay(conn)
            conn.settimeout(self.socket_timeout)
            from meshpay.telemetry.radio_trace import makefiles
            reader, writer = makefiles(conn, self.node, initiator=True)
            radio_session = getattr(writer, "radio_session", None)
            if radio_session is not None:
                radio_session.emit("connect_timing", begin_ns=connect_begin_ns, end_ns=connect_end_ns)
            session = (conn, reader, writer)
            with self._session_mu:
                existing = self._peer_sessions.get(key)
                if existing is None:
                    self._peer_sessions[key] = session
                    return session
        except BaseException:
            self._close_exchange_resources(conn, reader, writer)
            raise
        self._close_exchange_resources(conn, reader, writer)
        return existing

    def _drop_peer_session(self, peer_node: str, peer_ip: str, peer_port: int) -> None:
        key = (peer_node, peer_ip, peer_port)
        with self._session_mu:
            session = self._peer_sessions.pop(key, None)
        if session is None:
            return
        conn, reader, writer = session
        if diag_enabled(self):
            diag(self, "session_dropped", peer=peer_node, peer_ip=peer_ip, socket_id=id(conn), tcp_info=tcp_snapshot(conn))
        self._close_exchange_resources(conn, reader, writer)

    def exchange_with_peer(
        self,
        peer_node: str,
        peer_ip: str,
        peer_port: int,
        force: bool = False,
    ) -> None:
        """Drain productive bounded exchanges on a persistent TCP contact when enabled.

        Protocol:
            client → opening_summary
            server → opening_summary + bundle_batch
            client → bundle_batch          ← selected AFTER receiving server batch
        """
        if peer_node == self.node:
            return
        if not self._should_attempt_exchange(peer_node, peer_ip, peer_port, force=force):
            diag(self, "attempt_skipped", peer=peer_node, peer_ip=peer_ip, reason="active_or_backoff")
            return

        conn: Optional[socket.socket] = None
        slot_acquired = False
        success       = False
        sent_count    = 0
        received_count = 0
        phase = "connect"
        radio_attempt_id = None
        radio_started_ns = None
        diagnostic = diag_enabled(self)
        diagnostic_id = uuid.uuid4().hex if diagnostic else None
        diagnostic_start = time.monotonic_ns() if diagnostic else None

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

            if diagnostic:
                diag(self, "attempt_admitted", attempt_id=diagnostic_id, peer=peer_node, peer_ip=peer_ip, begin_ns=diagnostic_start)
            if os.environ.get("MESHPAY_RADIO_SIDECAR_DIR"):
                radio_attempt_id = uuid.uuid4().hex
                radio_started_ns = time.monotonic_ns()
                self.record_event({"event": "radio_exchange_started", "attempt_id": radio_attempt_id,
                                   "peer": peer_node, "started_ns": radio_started_ns})
            t_conn_start = time.perf_counter()
            conn, reader, writer = self._peer_session(peer_node, peer_ip, peer_port)
            if diagnostic:
                diag(self, "attempt_session_ready", attempt_id=diagnostic_id, peer=peer_node,
                     socket_id=id(conn), tcp_info=tcp_snapshot(conn), endpoints=socket_endpoints(conn))
            continuous = os.environ.get("MESHPAY_DTN_CONTINUOUS_CONTACT", "0") == "1"
            contact_started = time.monotonic()
            round_index = 0
            total_sent = total_received = 0
            # A cooperative time slice releases the outbound slot to other
            # peers; the persistent TCP session remains reusable.
            while self.running:
                sent_count = received_count = 0
                t_ex_start = time.perf_counter()
                connect_ms = (t_ex_start - t_conn_start) * 1000.0 if round_index == 0 else 0.0
                sent_bytes = received_bytes = 0

                # 1. Snapshot for our id list (used in the opening summary).
                local_bundles, local_ids = self.store.snapshot()

                # 2. Send opening summary immediately (don't wait for server reply).
                phase = "sv_send"
                t_p0 = time.perf_counter()
                opening = self._summary_message(peer_node, local_bundles, local_ids)
                if round_index:
                    opening["contact_continuation"] = True
                sent_bytes += self._send(writer, opening)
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
                if round_index == 0 or hasattr(self,"opportunity"):
                    if round_index:
                        response["contact_continuation"] = True
                    self.observe_peer_summary(peer_node, response)

                # 4. Receive server bundle batch.
                phase = "batch_recv"
                batch_data, n = self._recv(reader)
                t_p3 = time.perf_counter()
                received_bytes += n
                received_count = self._process_incoming_batch(batch_data, peer_node)
                # Do not echo a just-received bundle back to the same sender.
                peer_ids.update(self._batch_bundle_ids(batch_data))

                # 5. Select bundles WITHOUT local_snapshot so the store is rescanned
                #    and bundles received in step 4 are visible for forwarding here.
                local_bundles, _ = self.store.snapshot()
                bundles_for_peer = self._bounded_bundles(
                    self.select_bundles_for_peer(peer_ids, peer_node,
                        local_snapshot=self._relay_visible_bundles(local_bundles, peer_node)),
                    len(_encode_message(opening).encode()) if self.store.max_bytes else 0
                )
                outgoing_batch = self._bundles_to_batch(bundles_for_peer, peer_node)
                outgoing_batch["ack_ids"], outgoing_batch["ack_inventory"] = self._retained_batch_receipt(batch_data)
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
                acknowledged = sorted({b.bundle_id for b in bundles_for_peer}.intersection(ack.get("ids", [])))
                self._remember_peer_has(peer_node, acknowledged, ack)
                if self.trace is not None:
                    self.trace.acknowledge(peer_node, ack.get("observation_exchange_id"), acknowledged)

                sent_count = len(bundles_for_peer)
                if sent_count == 0 and not batch_data.get("bundles"):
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
                    sent_bundles=[b for b in bundles_for_peer if b.bundle_id in acknowledged],
                    received_count=received_count,
                    sent_count=sent_count,
                )
                exchange_duration_ms = (t_p5 - t_ex_start) * 1000.0
                self.record_event({
                    "event":          "exchange",
                    "contact_round": round_index + 1,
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
                total_sent += sent_count
                total_received += received_count
                round_index += 1
                if (not continuous or not (acknowledged or received_count)
                        or time.monotonic() - contact_started >= 2.0):
                    break
            sent_count, received_count = total_sent, total_received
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
            if diagnostic:
                diag(self, "attempt_finished", attempt_id=diagnostic_id, peer=peer_node, peer_ip=peer_ip, begin_ns=diagnostic_start, end_ns=time.monotonic_ns(), admitted=slot_acquired, success=success, phase=phase, socket_id=id(conn) if conn is not None else None, tcp_info=tcp_snapshot(conn))
            if radio_attempt_id is not None:
                self.record_event({"event": "radio_exchange_finished", "attempt_id": radio_attempt_id,
                    "peer": peer_node, "started_ns": radio_started_ns, "success": success,
                    "phase": phase, "duration_us": (time.monotonic_ns()-radio_started_ns)/1000})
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

        diagnostic = diag_enabled(self)
        scheduled_ns = time.monotonic_ns() if diagnostic else None
        def run() -> None:
            if diagnostic:
                diag(self, "worker_started", peer=peer_node, peer_ip=peer_ip, scheduled_ns=scheduled_ns, started_ns=time.monotonic_ns())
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

