"""Scientific contact-gate fixtures; no fixture is experimental data."""

from __future__ import annotations

import json

from meshpay.benchmark.scientific_validation import (_claim_eligibility,
                                                     _physical_contact_evidence_valid,
                                                     _same_host_acceptance_valid)


def test_observed_outcomes_can_pass_without_claiming_continuous_contact_or_spare_capacity():
    checks = {name: True for name in (
        "complete_artifacts", "output_hashes", "manifest_request",
        "configuration_fidelity", "raw_logs_present", "process_completed",
        "protocol_and_quorum_trace", "same_host_certificate_accepted", "benign_fault_control",
        "sampled_one_hop_service_capacity", "sampled_mac_service_slots",
        "raw_receiver_frame_capture", "frame_service_slot_provenance")}
    checks["continuous_physical_contacts"] = False
    result = _claim_eligibility(checks)
    assert result == {
        "observed_payment_outcomes": "PASS",
        "sampled_one_hop_service": "PASS",
        "continuous_contact_and_modeled_capacity": "UNSUPPORTED",
        "unused_residual_payment_capacity": "UNSUPPORTED"}
    checks["output_hashes"] = False
    assert _claim_eligibility(checks)["observed_payment_outcomes"] == "INVALID"


def test_same_host_certificate_without_acceptance_invalidates_observed_outcome():
    events = [{"event": "payment_created", "order_id": "local", "sender_host": "sta3",
               "recipient_host": "sta3"},
              {"event": "confirmation_created", "order_id": "local"}]
    assert not _same_host_acceptance_valid(events)
    events.append({"event": "payment_accepted", "order_id": "local"})
    assert _same_host_acceptance_valid(events)


def test_contact_summary_requires_declared_hashed_raw_link_events(tmp_path):
    traces = tmp_path / "traces"
    traces.mkdir()
    (traces / "physical_link_events.jsonl").write_text(
        json.dumps({"event_id": "start"}) + "\n" +
        json.dumps({"event_id": "end"}) + "\n")
    (tmp_path / "physical_contact_intervals.jsonl").write_text(json.dumps({
        "measurement_basis": "emulator_link_events_v1", "source": "sta1",
        "destination": "auth1", "started_at": 11, "ended_at": 12,
        "capacity_bytes": 4096, "source_event_ids": ["start", "end"]}) + "\n")
    config = {"clients": 1, "authorities": 1}
    report = {"timing": {"started_at": 10, "ended_at": 20}}
    hashes = {"physical_contact_intervals.jsonl": "hash", "traces/physical_link_events.jsonl": "hash"}
    instrument = {"physical_contact_source": "emulator_link_events_v1"}
    assert _physical_contact_evidence_valid(tmp_path, config, report, hashes, instrument)
    assert not _physical_contact_evidence_valid(tmp_path, config, report, hashes, {})
    assert not _physical_contact_evidence_valid(tmp_path, config, report,
                                                {"physical_contact_intervals.jsonl": "hash"}, instrument)
    (tmp_path / "physical_contact_intervals.jsonl").write_text(json.dumps({
        "measurement_basis": "emulator_link_events_v1", "source": "sta1",
        "destination": "auth1", "started_at": 11, "ended_at": 12,
        "capacity_bytes": 4096, "source_event_ids": ["start", "missing"]}) + "\n")
    assert not _physical_contact_evidence_valid(tmp_path, config, report, hashes, instrument)
