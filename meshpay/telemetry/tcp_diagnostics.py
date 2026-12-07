"""Opt-in Linux TCP observations; never change socket options or routing policy."""
from __future__ import annotations

import json
import math
import os
import socket
import signal
import subprocess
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


class HandshakeCapture:
    """Optional narrow namespace packet-header capture, without payload dumps."""
    FILTER = "arp or (tcp and (tcp[tcpflags] & (tcp-syn|tcp-rst) != 0))"

    def __init__(self, directory):
        self.directory = directory
        self.processes = {}
        self.status = {}

    def start(self, nodes):
        self.directory.mkdir(parents=True, exist_ok=False)
        try:
            for node in nodes:
                with (self.directory / (node.name + ".txt")).open("x") as out, \
                        (self.directory / (node.name + ".stderr")).open("x") as err:
                    self.processes[node.name] = node.popen(
                        ["tcpdump", "-i", "any", "-nn", "-tt", "-l", "-e",
                         "-s", "96", self.FILTER], stdout=out, stderr=err)
            # All captures launch concurrently; allow listeners to initialize.
            time.sleep(.25)
            failed = [name for name, proc in self.processes.items() if proc.poll() is not None]
            if failed:
                raise RuntimeError("handshake capture failed on " + ", ".join(failed))
        except BaseException:
            self.stop()
            raise

    def stop(self):
        for proc in self.processes.values():
            if proc.poll() is None:
                try:
                    proc.send_signal(signal.SIGINT)
                except ProcessLookupError:
                    pass
        for name, proc in self.processes.items():
            forced = False
            try:
                code = proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                forced = True
                proc.kill()
                code = proc.wait()
            self.status[name] = dict(exit_code=code, forced_stop=forced)
        if self.directory.is_dir():
            (self.directory / "status.json").write_text(json.dumps(self.status, indent=2) + "\n")
        self.processes.clear()
