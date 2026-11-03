"""Counter-slot audit fixtures; they are not emulated experimental results."""

from __future__ import annotations

from meshpay.benchmark.contact_evidence import review_mac_service_slots


def info(node: str, mac: str) -> dict:
    return {"event": "kernel_radio_observed", "query": "info", "status": "ok",
            "node": node, "parsed": {"mac": mac}}


def peers(time: float, count: int | None) -> dict:
    return {"event": "kernel_radio_observed", "query": "stations", "status": "ok",
            "node": "auth1", "query_ended_at": time,
            "peers": ([] if count is None else [{"mac": "02:00:00:00:00:01",
                                              "fields": {"rx bytes": str(count)}}])}


def test_mac_service_uses_only_adjacent_samples_with_received_byte_growth():
    events = [info("sta1", "02:00:00:00:00:01"), info("auth1", "02:00:00:00:00:02"),
              peers(10, 100), peers(12, 300), peers(14, None), peers(16, 500)]
    result = review_mac_service_slots(events, {"sta1", "auth1"}, started_at=10, ended_at=17)
    assert result["status"] == "PASS"
    assert result["service_slot_count"] == 1
    assert result["observed_interface_rx_bytes"] == 200
    assert result["slots"][0]["achieved_interface_bytes_per_second"] == 100
    assert result["slots"][0]["contact_continuity_proven"] is False


def test_mac_counter_reset_invalidates_audit():
    events = [info("sta1", "02:00:00:00:00:01"), info("auth1", "02:00:00:00:00:02"),
              peers(10, 100), peers(12, 300), peers(14, 50)]
    result = review_mac_service_slots(events, {"sta1", "auth1"}, started_at=10, ended_at=15)
    assert result["status"] == "INVALID"
    assert result["counter_resets"] == 1
    assert result["service_slot_count"] == 1
