"""Opt-in Linux TCP observations; never change socket options or routing policy."""
from __future__ import annotations

import json
import math
import os
import socket
import struct
import time

# Linux struct tcp_info stable initial ABI (linux/tcp.h); later fields optional.
_FIELDS = ("rto_us", "ato_us", "snd_mss", "rcv_mss", "unacked", "sacked",
           "lost", "retrans", "fackets", "last_data_sent_ms", "last_ack_sent_ms",
           "last_data_recv_ms", "last_ack_recv_ms", "pmtu", "rcv_ssthresh",
           "rtt_us", "rttvar_us", "snd_ssthresh", "snd_cwnd_segments",
           "advmss", "reordering", "rcv_rtt_us", "rcv_space", "total_retrans")


def enabled(router):
    return os.environ.get("MESHPAY_PHASE1_DIAGNOSTICS") == "1" and getattr(router, "trace", None) is not None


def decode_tcp_info(raw):
    if len(raw) < 8:
        return None
    result = dict(state=raw[0], ca_state=raw[1], retransmits=raw[2], probes=raw[3], backoff=raw[4])
    count = min(len(_FIELDS), (len(raw) - 8) // 4)
    result.update(zip(_FIELDS, struct.unpack_from("=" + "I" * count, raw, 8)))
    return result


def snapshot(conn):
    if conn is None or not hasattr(socket, "TCP_INFO"):
        return None
    try:
        return decode_tcp_info(conn.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 104))
    except (OSError, AttributeError, ValueError, TypeError):
        return None


def socket_endpoints(conn):
    try:
        return [list(conn.getsockname()[:2]), list(conn.getpeername()[:2])]
    except (OSError, AttributeError, TypeError):
        return None


def observe(router, event, **fields):
    if enabled(router):
        try:
            router.record_event(dict(event="phase1_" + event, observed_ns=time.monotonic_ns(), **fields))
        except (OSError, ValueError, RuntimeError, TypeError):
            # Diagnostics must not prevent normal exchange or resource cleanup.
            pass


def sample_positions(nodes, path, stop, interval_s=1.0):
    """Sample emulator coordinates, not physical reachability or active probes."""
    with path.open("x", encoding="utf-8") as stream:
        while not stop.is_set():
            positions = {}
            missing = []
            begin = time.monotonic_ns()
            wall = time.time()
            for node in nodes:
                try:
                    raw = node.position
                    if isinstance(raw, str):
                        raw = raw.split(",")
                    xyz = [float(v) for v in raw]
                    if len(xyz) != 3 or not all(math.isfinite(v) for v in xyz):
                        raise ValueError("invalid coordinate")
                    positions[node.name] = xyz
                except (AttributeError, TypeError, ValueError):
                    missing.append(node.name)
            stream.write(json.dumps(dict(time=wall, monotonic_ns=begin,
                                         end_ns=time.monotonic_ns(),
                                         positions=positions, missing=missing)) + "\n")
            stream.flush()
            stop.wait(interval_s)
