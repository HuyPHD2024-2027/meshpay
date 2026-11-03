"""Pcap parser fixtures; these packets are test data, not measurements."""

from __future__ import annotations

import json
import struct
from types import SimpleNamespace

from dtn.tracing import EventWriter, TraceContext
from meshpay.benchmark.frame_capture import RadioFrameCapture, derive_run_frame_service_slots, review_frame_capture


def write_pcap(path, *, source: str, destination: str, timestamp: float) -> None:
    """Create one complete Ethernet packet in classic little-endian pcap."""
    packet = (bytes.fromhex(destination.replace(":", ""))
              + bytes.fromhex(source.replace(":", "")) + b"\x08\x00" + b"fixture")
    seconds = int(timestamp)
    micros = round((timestamp - seconds) * 1_000_000)
    path.write_bytes(struct.pack("<IHHIIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 1)
                     + struct.pack("<IIII", seconds, micros, len(packet), len(packet)) + packet)


def test_inbound_pcap_service_slots_are_directional(tmp_path):
    macs = {"sta1": "02:00:00:00:00:01", "auth1": "02:00:00:00:00:02"}
    write_pcap(tmp_path / "frames-auth1.pcap", source=macs["sta1"],
               destination=macs["auth1"], timestamp=11.2)
    write_pcap(tmp_path / "frames-sta1.pcap", source=macs["auth1"],
               destination=macs["sta1"], timestamp=11.4)
    for name in macs:
        (tmp_path / f"frames-{name}.stderr").write_text("1 packets captured\n0 packets dropped by kernel\n")
    result = review_frame_capture(tmp_path, set(macs), macs, started_at=10, ended_at=20)
    assert result["status"] == "PASS"
    assert result["directed_pairs_with_frames"] == 2
    assert result["observed_service_slots"] == 2
    assert {tuple((s["source"], s["destination"])) for s in result["slots"]} == {
        ("sta1", "auth1"), ("auth1", "sta1")}
    assert all(s["contact_continuity_proven"] is False for s in result["slots"])


def test_missing_or_corrupt_pcap_is_invalid(tmp_path):
    macs = {"sta1": "02:00:00:00:00:01", "auth1": "02:00:00:00:00:02"}
    result = review_frame_capture(tmp_path, set(macs), macs, started_at=10, ended_at=20)
    assert result["status"] == "INVALID"
    assert result["checks"]["capture_files_present"] is False
    for name in macs:
        (tmp_path / f"frames-{name}.pcap").write_bytes(b"broken pcap" * 4)
    result = review_frame_capture(tmp_path, set(macs), macs, started_at=10, ended_at=20)
    assert result["status"] == "INVALID"
    assert result["checks"]["capture_parseable"] is False


def test_truncated_packet_is_invalid(tmp_path):
    macs = {"sta1": "02:00:00:00:00:01", "auth1": "02:00:00:00:00:02"}
    write_pcap(tmp_path / "frames-auth1.pcap", source=macs["sta1"],
               destination=macs["auth1"], timestamp=11.2)
    with (tmp_path / "frames-auth1.pcap").open("ab") as stream:
        stream.write(b"\x00" * 8)
    write_pcap(tmp_path / "frames-sta1.pcap", source=macs["auth1"],
               destination=macs["sta1"], timestamp=11.4)
    for name in macs:
        (tmp_path / f"frames-{name}.stderr").write_text("0 packets dropped by kernel\n")
    result = review_frame_capture(tmp_path, set(macs), macs, started_at=10, ended_at=20)
    assert result["status"] == "INVALID"
    assert "truncated pcap record header" in result["parse_errors"][0]


def test_capture_command_includes_both_directions(tmp_path, monkeypatch):
    commands = []

    class Child:
        returncode = None

        def poll(self):
            return None

        def send_signal(self, _signal):
            self.returncode = 0

        def wait(self, timeout):
            return 0

    class Node:
        name = "sta1"
        wintfs = {"sta1-wlan0": SimpleNamespace(name="sta1-wlan0")}

        def popen(self, command, **_kwargs):
            commands.append(command)
            return Child()

    monkeypatch.setattr("meshpay.benchmark.frame_capture.time.sleep", lambda _seconds: None)
    capture = RadioFrameCapture([Node()], tmp_path)
    capture.start()
    capture.stop(allow_empty=True)
    assert len(commands) == 1
    assert commands[0][:4] == ["tcpdump", "-i", "sta1-wlan0", "-p"]
    assert "-Q" not in commands[0]


def test_derived_slots_match_raw_pcap_and_station_identities(tmp_path):
    traces = tmp_path / "traces"
    traces.mkdir()
    macs = {"sta1": "02:00:00:00:00:01", "auth1": "02:00:00:00:00:02"}
    (tmp_path / "benchmark_config.json").write_text(json.dumps({"clients": 1, "authorities": 1}))
    (tmp_path / "benchmark.json").write_text(json.dumps({"timing": {
        "started_at": 10, "traffic_ended_at": 20}}))
    writer = EventWriter(traces / "kernel_radio.jsonl",
                         TraceContext("fixture", 1, "sampler", "coordinator", "kernel"))
    for name, mac in macs.items():
        writer.emit({"event": "kernel_radio_observed", "query": "info", "status": "ok",
                     "node": name, "parsed": {"mac": mac}})
    writer.close()
    write_pcap(traces / "frames-auth1.pcap", source=macs["sta1"],
               destination=macs["auth1"], timestamp=11.2)
    write_pcap(traces / "frames-sta1.pcap", source=macs["auth1"],
               destination=macs["sta1"], timestamp=11.4)
    for name in macs:
        (traces / f"frames-{name}.stderr").write_text("1 packets captured\n0 packets dropped by kernel\n")
    report = derive_run_frame_service_slots(tmp_path)
    assert report["status"] == "PASS"
    rows = [json.loads(line) for line in (traces / "frame_service_slots.jsonl").read_text().splitlines()]
    rereview = review_frame_capture(traces, set(macs), macs, started_at=10, ended_at=20)
    assert rows == rereview["slots"]
    assert all(row["first_frame_index"] == 0 for row in rows)
