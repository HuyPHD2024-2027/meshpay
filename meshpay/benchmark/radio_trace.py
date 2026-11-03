"""Read-only kernel radio observations. Peer presence is not usable capacity.

Counters/bitrates and mesh next hops are sampled state, not continuous directed
contact intervals. Raw command output is retained to audit parser assumptions.
"""
from __future__ import annotations

from pathlib import Path
import math
import re
import shlex
import time

from dtn.tracing import EventWriter, TraceContext
from meshpay.mininet_cmd import safe_node_cmd


def parse_radio_info(raw: str) -> dict:
    fields = {}
    for line in raw.splitlines():
        text = line.strip()
        for prefix, key in (("Interface ", "interface"), ("addr ", "mac"),
                            ("type ", "interface_type"), ("ssid ", "ssid"), ("mesh id ", "mesh_id")):
            if text.startswith(prefix):
                fields[key] = text[len(prefix):]
        match = re.match(r"channel (\d+) \((\d+) MHz\)", text)
        if match:
            fields.update(channel=int(match[1]), frequency_mhz=int(match[2]))
        match = re.match(r"txpower (-?[\d.]+) dBm", text)
        if match:
            fields["txpower_dbm"] = float(match[1])
    return fields


def parse_station_dump(raw: str) -> list[dict]:
    peers = []
    for line in raw.splitlines():
        match = re.match(r"Station ([0-9a-fA-F:]{17}) \(on (.+)\)", line.strip())
        if match:
            peers.append({"mac": match[1].lower(), "interface": match[2], "fields": {}})
        elif peers and ":" in line:
            key, value = line.strip().split(":", 1)
            peers[-1]["fields"][key] = value.strip()
    return peers


def parse_mesh_paths(raw):
    """Parse Linux mesh paths without equating next-hop and destination."""
    rows = []
    for line in raw.splitlines():
        fields = line.split()
        if not fields or fields[0] == "DEST":
            continue
        if len(fields) < 11 or len(fields[0].split(":")) != 6 or len(fields[1].split(":")) != 6:
            raise ValueError("malformed mesh path row")
        rows.append({"destination_mac": fields[0].lower(), "next_hop_mac": fields[1].lower(),
                     "interface": fields[2], "flags": int(fields[9], 0),
                     "hop_count": int(fields[10]), "direct": fields[0].lower() == fields[1].lower()})
    return rows


class KernelRadioObserver:
    def __init__(self, directory: Path, *, seed: int, scenario_id: str, roles: dict):
        self.roles = roles
        self.writer = EventWriter(directory / "kernel_radio.jsonl",
                                  TraceContext(scenario_id, seed, "sampler", "coordinator", "linux_wireless_state"))

    def observe(self, node, interface: str, *, stop_requested=lambda: False, context=None):
        mesh_interface = False
        for query, suffix in (("info", "info"), ("stations", "station dump"), ("mesh_paths", "mpath dump")):
            if stop_requested():
                break
            if query == "mesh_paths" and not mesh_interface:
                continue
            command = f"iw dev {shlex.quote(interface)} {suffix}"
            started = time.time()
            record = {"event": "kernel_radio_observed", "node": node.name,
                      "node_role": self.roles.get(node.name, "unknown"), "interface": interface,
                      "query": query, "command": command, "query_started_at": started,
                      "physical_contact_proven": False, "capacity_bytes_per_second": None,
                      "measurement_basis": "sampled_linux_wireless_state"}
            if context:
                record.update(context)
            try:
                raw = safe_node_cmd(node, command, timeout=1)
                record.update(status="ok", raw=raw)
                if query == "info":
                    record["parsed"] = parse_radio_info(raw)
                    mesh_interface = record["parsed"].get("interface_type") == "mesh point"
                elif query == "stations":
                    record["peers"] = parse_station_dump(raw)
            except Exception as exc:
                record.update(status="error", error=f"{type(exc).__name__}: {exc}",
                              raw=getattr(exc, "stdout", None), stderr=getattr(exc, "stderr", None))
            record["query_ended_at"] = time.time()
            self.writer.emit(record)

    def close(self):
        self.writer.emit({"event": "kernel_radio_trace_ended"})
        self.writer.close()


def review_kernel_radio(events: list[dict], nodes: set[str], medium: str,
                        *, measurement_started_at: float | None = None,
                        expected_txpower_dbm_by_node: dict[str, float] | None = None) -> dict:
    """Validate radio state during traffic; retain earlier setup anomalies."""
    if measurement_started_at is not None and (isinstance(measurement_started_at, bool)
            or not isinstance(measurement_started_at, (int, float))
            or not math.isfinite(measurement_started_at)):
        raise ValueError("measurement start must be finite")
    rows = [e for e in events if e["event"] == "kernel_radio_observed"]
    measured_rows = [e for e in rows if measurement_started_at is None
                     or e["query_ended_at"] >= measurement_started_at]
    required = {"info", "stations", "mesh_paths"} if medium == "mesh" else {"info", "stations"}
    coverage = {node: {e["query"] for e in measured_rows if e["node"] == node and e["status"] == "ok"} for node in nodes}
    info = [e for e in rows if e["query"] == "info" and e["status"] == "ok"]
    measured_info = [e for e in measured_rows if e["query"] == "info" and e["status"] == "ok"]
    expected_type = "mesh point" if medium == "mesh" else "IBSS"
    def identity_valid(event):
        return (event["parsed"].get("interface") == event["interface"]
                and event["parsed"].get("interface_type") == expected_type
                and event["parsed"].get("channel") == 5 and bool(event["parsed"].get("mac")))
    startup_anomalies = [{"node": e["node"], "interface": e["interface"],
                          "query_ended_at": e["query_ended_at"], "parsed": e["parsed"]}
                         for e in info if measurement_started_at is not None
                         and e["query_ended_at"] < measurement_started_at and not identity_valid(e)]
    checks = {
        "kernel_query_coverage": bool(measured_rows) and all(required <= coverage[node] for node in nodes),
        "kernel_query_success": all(e["status"] == "ok" for e in rows),
        "kernel_raw_parser_agreement": all(
            e.get("parsed") == parse_radio_info(e["raw"]) for e in info)
            and all(e.get("peers") == parse_station_dump(e["raw"])
                    for e in rows if e["query"] == "stations" and e["status"] == "ok"),
        "kernel_radio_identity": bool(measured_info) and all(identity_valid(e) for e in measured_info),
        "kernel_txpower_matches_emulator_state": (
            expected_txpower_dbm_by_node is None or
            (set(expected_txpower_dbm_by_node) == nodes and bool(measured_info)
             and all(isinstance(power, (int, float)) and not isinstance(power, bool)
                     and math.isfinite(power) for power in expected_txpower_dbm_by_node.values())
             and all(isinstance(e["parsed"].get("txpower_dbm"), (int, float))
                     and not isinstance(e["parsed"]["txpower_dbm"], bool)
                     and e["node"] in expected_txpower_dbm_by_node
                     and math.isclose(e["parsed"]["txpower_dbm"],
                                      expected_txpower_dbm_by_node[e["node"]], rel_tol=0, abs_tol=0.5)
                     for e in measured_info))),
        "kernel_query_timing": all(e["query_ended_at"] >= e["query_started_at"] for e in rows),
        "kernel_evidence_labels": all(e.get("physical_contact_proven") is False
                                     and e.get("capacity_bytes_per_second") is None for e in rows),
    }
    mpaths = [path for e in rows if e["query"] == "mesh_paths" and e["status"] == "ok"
              for path in parse_mesh_paths(e["raw"])]
    return {"checks": checks, "status": "PASS" if all(checks.values()) else "FAIL",
            "query_observations": len(rows), "physical_feasibility_status": "UNSUPPORTED",
            "measurement_started_at": measurement_started_at,
            "pre_measurement_radio_anomalies": startup_anomalies,
            "sampled_mesh_path_entries": len(mpaths),
            "sampled_direct_path_entries": sum(p["direct"] for p in mpaths),
            "sampled_mesh_relay_path_entries": sum(not p["direct"] for p in mpaths),
            "limitations": ["Sampled peers/mesh paths do not prove continuous usable directed contacts.",
                            "Radio bitrate is not measured residual application capacity.",
                            "Kernel radio state does not establish wmediumd operation or range.",
                            "SSID/mesh ID is unverified if absent from kernel info output."]}
