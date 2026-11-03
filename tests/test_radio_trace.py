"""Kernel output unit fixtures, not measured radio/experimental results."""
from __future__ import annotations

import json
import copy
import subprocess
from types import SimpleNamespace

import pytest

from dtn.tracing import read_traces
from meshpay.benchmark.radio_trace import KernelRadioObserver, parse_radio_info, parse_station_dump, review_kernel_radio
from meshpay.benchmark.trace_validation import review_trace
from meshpay.mininet_cmd import safe_node_cmd
from test_trace_validation import trace_run as trace_run_fixture

trace_run = trace_run_fixture


INFO = """Interface sta1-mp0
    addr 02:00:00:00:00:01
    type mesh point
    channel 5 (2432 MHz), width: 40 MHz, center1: 2442 MHz
    txpower 17.00 dBm
"""
STATIONS = """Station 02:00:00:00:00:02 (on sta1-mp0)
    rx bytes: 123
    tx bytes: 456
    tx bitrate: 54.0 MBit/s
    mesh plink: ESTAB
"""


def test_parse_raw_radio_without_promoting_bitrate_to_capacity():
    parsed = parse_radio_info(INFO)
    assert parsed == {"interface": "sta1-mp0", "mac": "02:00:00:00:00:01", "interface_type": "mesh point",
                      "channel": 5, "frequency_mhz": 2432, "txpower_dbm": 17}
    assert "ssid" not in parsed
    peers = parse_station_dump(STATIONS)
    assert peers[0]["fields"]["tx bitrate"] == "54.0 MBit/s"
    assert parse_station_dump("") == []
    assert parse_radio_info("command not found") == {}


def test_bounded_node_queries_preserve_legacy_default():
    calls = []
    node = SimpleNamespace(cmd=lambda command: calls.append(command) or "legacy")
    assert safe_node_cmd(node, "old command") == "legacy"
    process = SimpleNamespace(returncode=0, communicate=lambda timeout: ("kernel", ""))
    node.popen = lambda args, **kwargs: calls.append(args) or process
    assert safe_node_cmd(node, "iw dev 'name with spaces' info", timeout=1) == "kernel"
    assert calls[-1] == ["iw", "dev", "name with spaces", "info"]


def test_timeout_kills_only_query_child():
    class Process:
        killed = False
        def communicate(self, timeout):
            if not self.killed:
                raise subprocess.TimeoutExpired("iw", timeout)
            return "", ""
        def kill(self):
            self.killed = True
    process = Process()
    node = SimpleNamespace(popen=lambda *args, **kwargs: process)
    with pytest.raises(subprocess.TimeoutExpired):
        safe_node_cmd(node, "iw dev sta1-mp0 info", timeout=1)
    assert process.killed


def test_failed_bounded_command_preserves_return_code_and_stderr():
    process = SimpleNamespace(returncode=19, communicate=lambda timeout: ("partial", "query failed"))
    node = SimpleNamespace(popen=lambda *args, **kwargs: process)
    with pytest.raises(subprocess.CalledProcessError) as error:
        safe_node_cmd(node, "iw dev sta1-mp0 info", timeout=1)
    assert error.value.returncode == 19 and error.value.stderr == "query failed"


def observe(directory, monkeypatch, *, failure=False):
    def query(node, command, **kwargs):
        if failure:
            raise subprocess.CalledProcessError(1, command, "", "no interface")
        if command.endswith(" info"):
            return INFO
        return STATIONS if command.endswith("station dump") else "DEST ADDR NEXT HOP\n"
    monkeypatch.setattr("meshpay.benchmark.radio_trace.safe_node_cmd", query)
    observer = KernelRadioObserver(directory, seed=20, scenario_id="unit-fixture", roles={"sta1": "user"})
    observer.observe(SimpleNamespace(name="sta1"), "sta1-mp0")
    observer.close()
    return read_traces([directory / "kernel_radio.jsonl"])


def test_applied_radio_and_query_coverage(monkeypatch, tmp_path):
    events = observe(tmp_path, monkeypatch)
    result = review_kernel_radio(events, {"sta1"}, "mesh")
    assert result["status"] == "PASS"
    assert result["physical_feasibility_status"] == "UNSUPPORTED"
    assert events[0]["raw"] == INFO


def test_pretraffic_radio_setup_is_reported_without_invalidating_measured_state(monkeypatch, tmp_path):
    events = observe(tmp_path, monkeypatch)
    active_start = max(e["query_ended_at"] for e in events if e["event"] == "kernel_radio_observed") - 1
    early = copy.deepcopy(next(e for e in events if e.get("query") == "info"))
    early["raw"] = "Interface sta1-mp0\naddr 02:00:00:00:00:01\ntype mesh point\ntxpower 20.00 dBm\n"
    early["parsed"] = parse_radio_info(early["raw"])
    early["query_started_at"] = active_start - 10
    early["query_ended_at"] = active_start - 9
    before = review_kernel_radio([early, *events], {"sta1"}, "mesh", measurement_started_at=active_start)
    assert before["status"] == "PASS", before
    assert len(before["pre_measurement_radio_anomalies"]) == 1
    early["query_started_at"] = active_start + 1
    early["query_ended_at"] = active_start + 2
    during = review_kernel_radio([early, *events], {"sta1"}, "mesh", measurement_started_at=active_start)
    assert during["status"] == "FAIL"
    assert during["checks"]["kernel_radio_identity"] is False


def test_measured_txpower_must_match_emulator_state(monkeypatch, tmp_path):
    events = observe(tmp_path, monkeypatch)
    start = min(e["query_ended_at"] for e in events if e["event"] == "kernel_radio_observed")
    matched = review_kernel_radio(events, {"sta1"}, "mesh", measurement_started_at=start,
                                  expected_txpower_dbm_by_node={"sta1": 17})
    assert matched["status"] == "PASS"
    mismatched = review_kernel_radio(events, {"sta1"}, "mesh", measurement_started_at=start,
                                     expected_txpower_dbm_by_node={"sta1": 1})
    assert mismatched["status"] == "FAIL"
    assert mismatched["checks"]["kernel_txpower_matches_emulator_state"] is False
    missing = review_kernel_radio(events, {"sta1"}, "mesh", measurement_started_at=start,
                                  expected_txpower_dbm_by_node={"sta1": None})
    assert missing["status"] == "FAIL"


@pytest.mark.parametrize("fault", ["channel", "missing_query", "false_contact", "negative_time"])
def test_radio_fidelity_failures(monkeypatch, tmp_path, fault):
    events = observe(tmp_path, monkeypatch)
    if fault == "channel":
        events[0]["parsed"]["channel"] = 11
    elif fault == "missing_query":
        events.pop(1)
    elif fault == "false_contact":
        events[0]["physical_contact_proven"] = True
    else:
        events[0]["query_ended_at"] = 0
    assert review_kernel_radio(events, {"sta1"}, "mesh")["status"] == "FAIL"


def test_failed_query_preserves_errors_and_fails_review(monkeypatch, tmp_path):
    events = observe(tmp_path, monkeypatch, failure=True)
    assert events[0]["status"] == "error" and events[0]["stderr"] == "no interface"
    assert review_kernel_radio(events, {"sta1"}, "mesh")["status"] == "FAIL"


def test_stop_prevents_launching_new_radio_queries(monkeypatch, tmp_path):
    monkeypatch.setattr("meshpay.benchmark.radio_trace.safe_node_cmd",
                        lambda *args, **kwargs: pytest.fail("query launched after stop"))
    observer = KernelRadioObserver(tmp_path, seed=20, scenario_id="unit-fixture", roles={})
    observer.observe(SimpleNamespace(name="sta1"), "sta1-mp0", stop_requested=lambda: True)
    observer.close()
    events = read_traces([tmp_path / "kernel_radio.jsonl"])
    assert [e["event"] for e in events] == ["kernel_radio_trace_ended"]


def test_node_state_kernel_observation_is_explicitly_opt_in(monkeypatch, tmp_path):
    from meshpay.benchmark.state_trace import NodeStateCollector

    calls = []
    def query(node, command, **kwargs):
        calls.append(command)
        return INFO if command.endswith(" info") else ""
    monkeypatch.setattr("meshpay.benchmark.radio_trace.safe_node_cmd", query)
    node = SimpleNamespace(name="sta1", position=[1, 2, 0], wintfs={0: SimpleNamespace(name="sta1-mp0")})
    options = dict(seed=20, scenario_id="unit-fixture", roles={"sta1": "user"})
    plain = NodeStateCollector([node], tmp_path / "plain", **options)
    plain.collect_once()
    plain.stop()
    assert calls == []
    traced = NodeStateCollector([node], tmp_path / "enabled", kernel_radio=True, **options)
    traced.collect_once()
    traced.stop()
    assert len(calls) == 3  # final state snapshot does not start queries after stop
    assert (tmp_path / "enabled/kernel_radio.jsonl").is_file()


def test_requested_radio_trace_cannot_be_absent(trace_run):
    path = trace_run / "instrumentation_config.json"
    config = json.loads(path.read_text())
    config["kernel_radio_enabled"] = True
    path.write_text(json.dumps(config))
    assert review_trace(trace_run)["trace_status"] == "INVALID"
