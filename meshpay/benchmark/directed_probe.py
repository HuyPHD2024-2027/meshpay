"""Bounded, opt-in directed IP probes for ad-hoc radio diagnostics.

Successful probes establish a sampled one-hop IP transfer in the configured
IBSS. They do not establish continuous contacts or residual radio capacity.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

from dtn.tracing import EventWriter, TraceContext
from meshpay.mininet_cmd import safe_node_cmd

PORT = 18773
MAX_BYTES = 65536


def _receive_exact(sock: socket.socket, count: int) -> bytes:
    data = bytearray()
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise EOFError("probe stream ended early")
        data.extend(chunk)
    return bytes(data)


def serve(port: int = PORT) -> None:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("0.0.0.0", port))
    listener.listen(8)
    listener.settimeout(0.5)
    while True:
        try:
            connection, _ = listener.accept()
        except socket.timeout:
            continue
        with connection:
            try:
                connection.settimeout(2)
                connection.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
                count = int.from_bytes(_receive_exact(connection, 4), "big")
                if not 0 < count <= MAX_BYTES:
                    continue
                digest = hashlib.sha256(_receive_exact(connection, count)).digest()
                connection.sendall(digest)
            except (OSError, EOFError):
                continue


def probe(address: str, interface: str, *, port: int = PORT, size_bytes: int = 4096,
          timeout_s: float = 2) -> dict:
    if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or not 0 < size_bytes <= MAX_BYTES:
        raise ValueError("invalid probe payload size")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("invalid probe timeout")
    payload = b"\x5a" * size_bytes
    started = time.time()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout_s)
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode() + b"\0")
        connection.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
        connection.connect((address, port))
        connection.sendall(size_bytes.to_bytes(4, "big") + payload)
        accepted = _receive_exact(connection, 32)
        ended = time.time()
    if accepted != hashlib.sha256(payload).digest():
        raise ValueError("probe receiver digest mismatch")
    return {"started_at": started, "ended_at": ended, "payload_bytes": size_bytes,
            "elapsed_s": ended - started, "ip_ttl": 1, "interface": interface}


def direct_route(node, address: str, interface: str) -> tuple[bool, dict | str]:
    try:
        raw = safe_node_cmd(node, f"ip -j route get {address}", timeout=1)
        routes = json.loads(raw)
        route = routes[0] if isinstance(routes, list) and len(routes) == 1 else {}
        return (route.get("dev") == interface and not route.get("gateway")
                and route.get("type", "unicast") == "unicast"), route
    except (OSError, ValueError, subprocess.SubprocessError, IndexError) as exc:
        return False, f"{type(exc).__name__}: {exc}"


class DirectedProbeCollector(threading.Thread):
    def __init__(self, nodes, directory: Path, *, seed: int, scenario_id: str, roles: dict,
                 interval_s: float = 15, size_bytes: int = 4096, timeout_s: float = 2):
        super().__init__(name="MeshPayDirectedProbe", daemon=True)
        if not math.isfinite(interval_s) or interval_s <= 0:
            raise ValueError("invalid probe interval")
        self.nodes = list(nodes)
        self.roles = dict(roles)
        self.interval_s, self.size_bytes, self.timeout_s = interval_s, size_bytes, timeout_s
        self.stop_event = threading.Event()
        self.servers = []
        self.failure = None
        self.writer = EventWriter(Path(directory) / "directed_probes.jsonl",
                                  TraceContext(scenario_id, seed, "probe", "coordinator", "active_one_hop_ip_probe"))

    @staticmethod
    def interface(node) -> str:
        interfaces = getattr(node, "wintfs", {})
        interfaces = list(interfaces.values()) if isinstance(interfaces, dict) else list(interfaces)
        if len(interfaces) != 1 or not getattr(interfaces[0], "name", None):
            raise ValueError(f"expected one wireless interface on {node.name}")
        return interfaces[0].name

    def run(self):
        try:
            for node in self.nodes:
                process = node.popen([sys.executable, "-m", "meshpay.benchmark.directed_probe", "server"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.servers.append(process)
            if self.stop_event.wait(0.5):
                return
            while not self.stop_event.is_set():
                sweep_started = time.monotonic()
                for source in self.nodes:
                    for destination in self.nodes:
                        if source is destination or self.stop_event.is_set():
                            continue
                        interface = self.interface(source)
                        address = destination.IP()
                        route_ok, route = direct_route(source, address, interface)
                        record = {"event": "directed_probe_result", "node": source.name,
                                  "node_role": self.roles[source.name], "peer": destination.name,
                                  "peer_role": self.roles[destination.name], "peer_ip": address,
                                  "interface": interface, "route": route,
                                  "direct_route_verified": route_ok, "ip_ttl": 1,
                                  "payload_bytes": self.size_bytes, "medium": "adhoc",
                                  "probe_effect": "active_measurement_traffic",
                                  "continuous_contact_proven": False,
                                  "residual_capacity_proven": False}
                        if route_ok:
                            child = source.popen([sys.executable, "-m", "meshpay.benchmark.directed_probe",
                                                  "client", "--address", address, "--interface", interface,
                                                  "--size-bytes", str(self.size_bytes), "--timeout-s", str(self.timeout_s)],
                                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                            try:
                                output, error = child.communicate(timeout=self.timeout_s + 1)
                                if child.returncode == 0:
                                    record.update(json.loads(output))
                                    record["success"] = True
                                else:
                                    record.update(success=False, error=error[-500:])
                            except (subprocess.TimeoutExpired, ValueError) as exc:
                                child.kill()
                                child.communicate()
                                record.update(success=False, error=f"{type(exc).__name__}: {exc}")
                        else:
                            record.update(success=False, error="direct route unavailable")
                        record["time"] = time.time()
                        self.writer.emit(record)
                self.stop_event.wait(max(0, self.interval_s - (time.monotonic() - sweep_started)))
        except Exception as exc:
            self.failure = f"{type(exc).__name__}: {exc}"
        finally:
            for process in self.servers:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2)
            self.writer.emit({"event": "directed_probe_trace_ended", "failure": self.failure})
            self.writer.close()

    def stop(self):
        self.stop_event.set()
        if self.ident is not None:
            self.join(timeout=self.timeout_s + 5)
        if self.is_alive():
            raise RuntimeError("directed probe collector did not stop")
        if self.failure:
            raise RuntimeError(f"directed probe collector failed: {self.failure}")


def review_directed_probes(events: list[dict], nodes: set[str], *,
                           measurement_started_at: float, expected_size_bytes: int,
                           traffic_ended_at: float | None = None) -> dict:
    """Validate active probe evidence without extending samples into contact intervals."""
    rows = [e for e in events if e["event"] == "directed_probe_result"]
    finished = [e for e in events if e["event"] == "directed_probe_trace_ended"]
    measured = [e for e in rows if e["time"] >= measurement_started_at]
    successful = [e for e in measured if e.get("success") is True]
    traffic = [e for e in measured if traffic_ended_at is not None and e["time"] <= traffic_ended_at]
    traffic_successful = [e for e in traffic if e.get("success") is True]
    contained_service = [e for e in traffic_successful
                         if isinstance(e.get("started_at"), (int, float))
                         and isinstance(e.get("ended_at"), (int, float))
                         and e["started_at"] >= measurement_started_at
                         and e["ended_at"] <= traffic_ended_at]
    def valid(row):
        if (row.get("node") not in nodes or row.get("peer") not in nodes
                or row["node"] == row["peer"] or row.get("medium") != "adhoc"
                or row.get("ip_ttl") != 1 or row.get("payload_bytes") != expected_size_bytes
                or row.get("continuous_contact_proven") is not False
                or row.get("residual_capacity_proven") is not False):
            return False
        if row.get("success") is True:
            start, end = row.get("started_at"), row.get("ended_at")
            elapsed = row.get("elapsed_s")
            return (row.get("direct_route_verified") is True
                    and isinstance(row.get("route"), dict)
                    and row["route"].get("dev") == row.get("interface")
                    and not row["route"].get("gateway")
                    and isinstance(start, (int, float)) and isinstance(end, (int, float))
                    and not isinstance(start, bool) and not isinstance(end, bool)
                    and math.isfinite(start) and math.isfinite(end)
                    and start <= end <= row["time"]
                    and isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool)
                    and math.isfinite(elapsed) and elapsed >= 0
                    and math.isclose(elapsed, end - start, rel_tol=0, abs_tol=0.01))
        return row.get("success") is False and isinstance(row.get("error"), str)
    checks = {"probe_trace_complete": len(finished) == 1 and finished[0].get("failure") is None,
              "probe_rows_present_during_measurement": bool(measured),
              "probe_rows_present_during_traffic": traffic_ended_at is None or bool(traffic),
              "probe_rows_well_formed": all(valid(e) for e in rows),
              "successful_directed_probe_observed": bool(successful)}
    pairs = sorted({(e["node"], e["peer"]) for e in successful})
    # The receiver digest establishes delivered probe payload. Its elapsed
    # time is an observed service window, not a continuously open radio link
    # or capacity left over for payment bundles.
    valid_service = [e for e in contained_service if valid(e)]
    service_seconds = sum(e["elapsed_s"] for e in valid_service)
    service_bytes = sum(e["payload_bytes"] for e in valid_service)
    return {"status": "PASS" if all(checks.values()) else "INVALID", "checks": checks,
            "attempts": len(measured), "successful_attempts": len(successful),
            "traffic_window_attempts": len(traffic) if traffic_ended_at is not None else None,
            "traffic_window_successful_attempts": len(traffic_successful) if traffic_ended_at is not None else None,
            "traffic_window_contained_service_probes": len(valid_service) if traffic_ended_at is not None else None,
            "traffic_window_observed_service_bytes": service_bytes if traffic_ended_at is not None and len(valid_service) == len(contained_service) else None,
            "traffic_window_observed_service_seconds": service_seconds if traffic_ended_at is not None and len(valid_service) == len(contained_service) else None,
            "traffic_window_achieved_probe_payload_bytes_per_second": (
                service_bytes / service_seconds if traffic_ended_at is not None
                and len(valid_service) == len(contained_service) and service_seconds > 0 else None),
            "service_measurement_basis": "receiver_digest_verified_payload_over_successful_probe_windows",
            "traffic_window_attempted_pairs": (
                len({(e["node"], e["peer"]) for e in traffic}) if traffic_ended_at is not None else None),
            "traffic_window_successful_pairs": (
                [{"source": a, "destination": b} for a, b in sorted({(e["node"], e["peer"]) for e in traffic_successful})]
                if traffic_ended_at is not None else None),
            "successful_directed_pairs": [{"source": a, "destination": b} for a, b in pairs],
            "physical_feasibility_status": "SAMPLED_ONE_HOP_IP_ONLY" if successful else "UNSUPPORTED",
            "limitations": ["A successful TTL=1 direct-route probe shows a sampled transfer, not continuous contact.",
                            "Probe throughput is not residual capacity available to payment traffic.",
                            "TCP success also requires a reverse acknowledgement and can miss asymmetric links."]}


def main():
    parser = argparse.ArgumentParser()
    source = parser.add_subparsers(dest="mode", required=True)
    server = source.add_parser("server")
    server.add_argument("--port", type=int, default=PORT)
    client = source.add_parser("client")
    client.add_argument("--address", required=True)
    client.add_argument("--interface", required=True)
    client.add_argument("--size-bytes", type=int, default=4096)
    client.add_argument("--timeout-s", type=float, default=2)
    args = parser.parse_args()
    if args.mode == "server":
        serve(args.port)
    else:
        print(json.dumps(probe(args.address, args.interface, size_bytes=args.size_bytes,
                               timeout_s=args.timeout_s)), flush=True)


if __name__ == "__main__":
    main()
