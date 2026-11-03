"""Opt-in raw receiver-side wireless frame capture for contact evidence.

Capture is non-promiscuous. The reviewer excludes frames sourced by the
receiving station. Each pcap is raw evidence of observed frames, not a binary
continuous-link or spare-capacity trace.
"""

from __future__ import annotations

from pathlib import Path
import json
import signal
import struct
import subprocess
import time
from collections import defaultdict
import math
import re


class RadioFrameCapture:
    def __init__(self, nodes, directory: Path):
        self.nodes = list(nodes)
        self.directory = Path(directory)
        self.processes: list[tuple[object, object, Path]] = []

    def start(self) -> None:
        if self.processes:
            raise RuntimeError("radio frame capture already started")
        try:
            for node in self.nodes:
                interfaces = getattr(node, "wintfs", {})
                interfaces = list(interfaces.values()) if isinstance(interfaces, dict) else list(interfaces)
                if len(interfaces) != 1 or not getattr(interfaces[0], "name", None):
                    raise ValueError(f"expected one wireless interface on {node.name}")
                path = self.directory / f"frames-{node.name}.pcap"
                stderr = (self.directory / f"frames-{node.name}.stderr").open("x")
                try:
                    child = node.popen(["tcpdump", "-i", interfaces[0].name,
                                        "-p", "-s", "0", "-U", "-w", str(path)],
                                       stdout=subprocess.DEVNULL, stderr=stderr)
                except Exception:
                    stderr.close()
                    raise
                self.processes.append((child, stderr, path))
            time.sleep(0.25)
            for child, _stderr, path in self.processes:
                if child.poll() is not None:
                    raise RuntimeError(f"tcpdump failed to start for {path.name}: exit={child.returncode}")
        except Exception:
            self.stop(allow_empty=True)
            raise

    def stop(self, *, allow_empty: bool = False) -> None:
        failures = []
        for child, stderr, path in self.processes:
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)
                    failures.append(f"{path.name}: forced termination")
            stderr.close()
            if child.returncode not in (0, 130, -signal.SIGINT):
                failures.append(f"{path.name}: exit={child.returncode}")
            if not allow_empty and (not path.is_file() or path.stat().st_size < 24):
                failures.append(f"{path.name}: missing pcap header")
        self.processes.clear()
        if failures:
            raise RuntimeError("radio frame capture failed: " + "; ".join(failures))


def _ethernet_pcap_records(path: Path):
    """Read complete classic Ethernet pcap records using only the stdlib."""
    formats = {b"\xd4\xc3\xb2\xa1": ("<", 1_000_000),
               b"\xa1\xb2\xc3\xd4": (">", 1_000_000),
               b"\x4d\x3c\xb2\xa1": ("<", 1_000_000_000),
               b"\xa1\xb2\x3c\x4d": (">", 1_000_000_000)}
    with Path(path).open("rb") as stream:
        header = stream.read(24)
        if len(header) != 24 or header[:4] not in formats:
            raise ValueError("invalid classic pcap header")
        endian, ticks_per_second = formats[header[:4]]
        major, minor = struct.unpack(endian + "HH", header[4:8])
        snaplen, linktype = struct.unpack(endian + "II", header[16:24])
        if (major, minor) != (2, 4) or not 14 <= snaplen <= 262144 or linktype != 1:
            raise ValueError("expected complete Ethernet pcap (linktype 1)")
        index = 0
        while True:
            record_header = stream.read(16)
            if not record_header:
                break
            if len(record_header) != 16:
                raise ValueError("truncated pcap record header")
            seconds, ticks, captured, original = struct.unpack(endian + "IIII", record_header)
            if ticks >= ticks_per_second or not 14 <= captured <= snaplen or original != captured:
                raise ValueError("invalid or truncated Ethernet frame")
            packet = stream.read(captured)
            if len(packet) != captured:
                raise ValueError("truncated pcap frame")
            yield index, seconds + ticks / ticks_per_second, packet[6:12].hex(":"), captured
            index += 1


def review_frame_capture(directory: Path, nodes: set[str], mac_by_node: dict[str, str], *,
                         started_at: float, ended_at: float, slot_s: float = 1.0) -> dict:
    """Count actual inbound frames in bounded slots, without filling gaps."""

    if (set(mac_by_node) != nodes or len(set(mac.lower() for mac in mac_by_node.values())) != len(nodes)
            or not all(math.isfinite(v) for v in (started_at, ended_at, slot_s))
            or ended_at <= started_at or slot_s <= 0):
        raise ValueError("invalid frame capture identities or timing")
    by_mac = {mac.lower(): node for node, mac in mac_by_node.items()}
    counts: dict[tuple[str, str, int], list[int]] = defaultdict(lambda: [0, 0, -1, -1])
    files_present = True
    packets_read = 0
    packets_with_mapped_source = 0
    parse_errors = []
    kernel_drops: dict[str, int] = {}
    for destination in sorted(nodes):
        path = Path(directory) / f"frames-{destination}.pcap"
        stderr_path = Path(directory) / f"frames-{destination}.stderr"
        try:
            stderr_text = stderr_path.read_text()
            match = re.search(r"(\d+) packets dropped by kernel", stderr_text)
            if match:
                kernel_drops[destination] = int(match[1])
        except OSError:
            pass
        if not path.is_file() or path.stat().st_size < 24:
            files_present = False
            continue
        try:
            for packet_index, timestamp, source_mac, frame_bytes in _ethernet_pcap_records(path):
                packets_read += 1
                if not math.isfinite(timestamp) or not started_at <= timestamp <= ended_at:
                    continue
                source = by_mac.get(source_mac.lower())
                if source is None or source == destination:
                    continue
                packets_with_mapped_source += 1
                slot = int((timestamp - started_at) // slot_s)
                bucket = counts[(source, destination, slot)]
                bucket[0] += frame_bytes
                bucket[1] += 1
                if bucket[2] < 0:
                    bucket[2] = packet_index
                bucket[3] = packet_index
        except Exception as exc:
            parse_errors.append(f"{path.name}: {type(exc).__name__}: {exc}")
    slots = [{"source": source, "destination": destination,
              "started_at": started_at + slot * slot_s,
              "ended_at": min(started_at + (slot + 1) * slot_s, ended_at),
              "received_frame_bytes": values[0], "received_frames": values[1],
              "capture_file": f"frames-{destination}.pcap",
              "first_frame_index": values[2], "last_frame_index": values[3],
              "measurement_basis": "inbound_receiver_pcap",
              "contact_continuity_proven": False, "residual_capacity_proven": False}
             for (source, destination, slot), values in sorted(counts.items())]
    checks = {"capture_files_present": files_present,
              "capture_parseable": not parse_errors,
              "capture_drop_stats_present": set(kernel_drops) == nodes,
              "no_kernel_capture_drops": set(kernel_drops) == nodes
              and all(count == 0 for count in kernel_drops.values()),
              "mapped_inbound_frames_observed": packets_with_mapped_source > 0}
    return {"status": "PASS" if all(checks.values()) else "INVALID", "checks": checks,
            "raw_packets_read": packets_read,
            "mapped_inbound_frames": packets_with_mapped_source,
            "observed_service_slots": len(slots),
            "directed_pairs_with_frames": len({(s["source"], s["destination"]) for s in slots}),
            "received_frame_bytes": sum(s["received_frame_bytes"] for s in slots),
            "slot_width_s": slot_s, "parse_errors": parse_errors,
            "kernel_capture_drops": kernel_drops,
            "slots": slots,
            "limitations": ["A received frame proves delivery at its timestamp, not continuous link availability in its slot.",
                            "Frame bytes include management, routing, payment, and active probe traffic.",
                            "Observed delivered bytes are not unused payment capacity."]}


def derive_run_frame_service_slots(run_dir: Path) -> dict:
    """Write reproducible interval-censored slots from raw pcaps before hashing."""
    from dtn.tracing import read_traces

    run_dir = Path(run_dir)
    config = json.loads((run_dir / "benchmark_config.json").read_text())
    timing = json.loads((run_dir / "benchmark.json").read_text())["timing"]
    nodes = {f"sta{i}" for i in range(1, config["clients"] + 1)} | {
        f"auth{i}" for i in range(1, config["authorities"] + 1)}
    mac_by_node = {}
    for event in read_traces([run_dir / "traces/kernel_radio.jsonl"]):
        if (event.get("event") == "kernel_radio_observed" and event.get("query") == "info"
                and event.get("status") == "ok" and event.get("node") in nodes):
            mac = event.get("parsed", {}).get("mac")
            if isinstance(mac, str) and mac:
                mac_by_node[event["node"]] = mac
    if set(mac_by_node) != nodes:
        return {"status": "INVALID", "reason": "kernel radio MAC identity coverage incomplete"}
    review = review_frame_capture(run_dir / "traces", nodes, mac_by_node,
                                  started_at=timing["started_at"], ended_at=timing["traffic_ended_at"])
    if review["status"] == "PASS":
        with (run_dir / "traces/frame_service_slots.jsonl").open("x") as stream:
            for slot in review["slots"]:
                stream.write(json.dumps(slot, sort_keys=True, allow_nan=False) + "\n")
    return {key: value for key, value in review.items() if key != "slots"}
