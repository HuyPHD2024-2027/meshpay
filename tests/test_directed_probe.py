"""Active probe review fixtures; these are not measured wireless results."""

from __future__ import annotations

import copy
from types import SimpleNamespace

from meshpay.benchmark.directed_probe import direct_route, review_directed_probes


def probe_event():
    return {"event": "directed_probe_result", "node": "sta1", "peer": "auth1",
            "time": 11.2, "started_at": 11.0, "ended_at": 11.1, "elapsed_s": 0.1,
            "medium": "adhoc", "ip_ttl": 1, "interface": "sta1-wlan0",
            "route": {"dev": "sta1-wlan0", "dst": "10.0.0.2"},
            "direct_route_verified": True, "payload_bytes": 4096,
            "continuous_contact_proven": False, "residual_capacity_proven": False,
            "success": True}


def review(row):
    return review_directed_probes([row, {"event": "directed_probe_trace_ended", "failure": None}],
                                  {"sta1", "auth1"}, measurement_started_at=10,
                                  expected_size_bytes=4096)


def test_success_is_sampled_only():
    result = review(probe_event())
    assert result["status"] == "PASS"
    assert result["physical_feasibility_status"] == "SAMPLED_ONE_HOP_IP_ONLY"
    assert result["successful_directed_pairs"] == [{"source": "sta1", "destination": "auth1"}]
    assert result["traffic_window_observed_service_bytes"] is None


def test_traffic_window_service_rate_is_derived_from_delivered_payload():
    result = review_directed_probes(
        [probe_event(), {"event": "directed_probe_trace_ended", "failure": None}],
        {"sta1", "auth1"}, measurement_started_at=10,
        expected_size_bytes=4096, traffic_ended_at=12)
    assert result["traffic_window_observed_service_bytes"] == 4096
    assert result["traffic_window_observed_service_seconds"] == 0.1
    assert result["traffic_window_achieved_probe_payload_bytes_per_second"] == 40960
    assert result["physical_feasibility_status"] == "SAMPLED_ONE_HOP_IP_ONLY"


def test_service_window_must_fit_entirely_inside_payment_traffic():
    row = probe_event()
    row.update(started_at=9.9, ended_at=10.1, elapsed_s=0.2, time=10.2)
    result = review_directed_probes(
        [row, {"event": "directed_probe_trace_ended", "failure": None}],
        {"sta1", "auth1"}, measurement_started_at=10,
        expected_size_bytes=4096, traffic_ended_at=12)
    assert result["traffic_window_successful_attempts"] == 1
    assert result["traffic_window_contained_service_probes"] == 0
    assert result["traffic_window_achieved_probe_payload_bytes_per_second"] is None


def test_traffic_window_is_separate_from_settle_evidence():
    row = probe_event()
    result = review_directed_probes([row, {"event": "directed_probe_trace_ended", "failure": None}],
                                    {"sta1", "auth1"}, measurement_started_at=10,
                                    expected_size_bytes=4096, traffic_ended_at=11.0)
    assert result["status"] == "INVALID"
    assert result["traffic_window_attempts"] == 0
    assert result["successful_attempts"] == 1


def test_no_success_cannot_pass():
    row = probe_event()
    row.update(success=False, error="TimeoutError", direct_route_verified=True)
    result = review(row)
    assert result["status"] == "INVALID"
    assert result["checks"]["successful_directed_probe_observed"] is False


def test_false_physical_claim_and_wrong_route_are_rejected():
    for field, value in (("continuous_contact_proven", True), ("residual_capacity_proven", True),
                         ("ip_ttl", 2), ("direct_route_verified", False),
                         ("route", {"dev": "eth0"}), ("elapsed_s", 4.0),
                         ("started_at", 12.0), ("payload_bytes", 128)):
        row = copy.deepcopy(probe_event())
        row[field] = value
        result = review(row)
        assert result["status"] == "INVALID", field
        assert result["checks"]["probe_rows_well_formed"] is False


def test_route_must_have_expected_interface_and_no_gateway(monkeypatch):
    node = SimpleNamespace(name="sta1")
    monkeypatch.setattr("meshpay.benchmark.directed_probe.safe_node_cmd",
                        lambda *_args, **_kwargs: '[{"dev":"sta1-wlan0","dst":"10.0.0.2"}]')
    assert direct_route(node, "10.0.0.2", "sta1-wlan0")[0] is True
    monkeypatch.setattr("meshpay.benchmark.directed_probe.safe_node_cmd",
                        lambda *_args, **_kwargs: '[{"dev":"sta1-wlan0","gateway":"10.0.0.3"}]')
    assert direct_route(node, "10.0.0.2", "sta1-wlan0")[0] is False
