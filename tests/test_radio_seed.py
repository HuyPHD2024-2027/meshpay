"""Regression fixtures for reproducible applied radio power, not measurements."""

from __future__ import annotations

import json
from types import SimpleNamespace

from dtn.tracing import EventWriter, TraceContext
from meshpay.benchmark.preflight import applied_radio_snapshot, traffic_probe_support
from mn_wifi.propagationModels import GetPowerGivenRange, PropagationModel


def test_inverse_shadowing_is_stable_per_interface_and_seed(monkeypatch):
    import mn_wifi.wmediumdConnector as connector

    monkeypatch.setattr(connector, "wmediumd_mode", 0)
    interface = SimpleNamespace(name="auth1-wlan0", range=80, freq=2.4, antennaGain=0)
    inverse = GetPowerGivenRange.__new__(GetPowerGivenRange)
    monkeypatch.setattr(GetPowerGivenRange, "shadowing_seed", 20)
    first = inverse.logNormalShadowing(interface)
    first_noise = PropagationModel.gRandom
    # A repeated run cannot depend on unrelated global RNG draws.
    for _ in range(50):
        __import__("random").gauss(0, 2)
    assert inverse.logNormalShadowing(interface) == first
    assert PropagationModel.gRandom == first_noise
    interface.name = "auth2-wlan0"
    assert inverse.logNormalShadowing(interface) != first


def test_applied_radio_snapshot_catches_power_mismatch(tmp_path):
    def run(name, power):
        directory = tmp_path / name
        (directory / "traces").mkdir(parents=True)
        (directory / "benchmark_config.json").write_text(json.dumps({"clients": 1, "authorities": 1}))
        (directory / "benchmark.json").write_text(json.dumps({"timing": {"started_at": 10}}))
        writer = EventWriter(directory / "traces/node_state.jsonl",
                             TraceContext(name, 20, "sampler", "coordinator", "emulator_state"))
        for node, txpower in (("sta1", 1), ("auth1", power)):
            writer.emit({"event": "node_state_observed", "time": 11, "node": node,
                         "interfaces": [{"name": node + "-wlan0", "range": 80, "channel": 5,
                                         "ssid": "meshpayOfflineBench", "txpower": txpower, "mode": "g"}]})
        writer.close()
        return directory

    first, repeat = run("first", 1), run("repeat", 2)
    assert applied_radio_snapshot(first)["auth1"]["txpower"] == 1
    assert applied_radio_snapshot(repeat)["auth1"]["txpower"] == 2
    assert applied_radio_snapshot(first) != applied_radio_snapshot(repeat)


def test_traffic_probe_support_requires_all_directions_sampled(tmp_path):
    def run(name, success, include_reverse=True):
        directory = tmp_path / name
        (directory / "traces").mkdir(parents=True)
        (directory / "benchmark_config.json").write_text(json.dumps({"clients": 1, "authorities": 1}))
        (directory / "benchmark.json").write_text(json.dumps({"timing": {
            "started_at": 10, "traffic_ended_at": 20}}))
        writer = EventWriter(directory / "traces/directed_probes.jsonl",
                             TraceContext(name, 20, "probe", "coordinator", "active_one_hop_ip_probe"))
        writer.emit({"event": "directed_probe_result", "time": 11, "node": "sta1", "peer": "auth1",
                     "success": success})
        if include_reverse:
            writer.emit({"event": "directed_probe_result", "time": 12, "node": "auth1", "peer": "sta1",
                         "success": False})
        writer.close()
        return directory

    first = run("first_support", True)
    changed = run("changed_support", False)
    incomplete = run("incomplete_support", True, include_reverse=False)
    assert traffic_probe_support(first) == frozenset({("sta1", "auth1")})
    assert traffic_probe_support(changed) == frozenset()
    assert traffic_probe_support(incomplete) is None
