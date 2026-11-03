"""In-memory unit fixtures only: these are not experimental measurements."""
from dataclasses import asdict
import json
from types import SimpleNamespace
import time

import pytest

from dtn.bundle import Bundle
from dtn.tracing import TraceContext
from dtn.transport_trace import TransportTrace
from meshpay.benchmark.protocol_trace import ProtocolTrace
from meshpay.benchmark.state_trace import NodeStateCollector
from meshpay.benchmark.trace_validation import review_trace
from meshpay.types.transaction import ConfirmationOrder
from test_protocol_trace import approval, signed_order_fixture


@pytest.fixture
def trace_run(tmp_path):
    order, snapshot = signed_order_fixture(4)
    roles = {**{f"sta{i}": "user" for i in (1, 2)},
             **{f"auth{i}": "authority" for i in range(1, 5)}}
    directory = tmp_path / "traces"
    trace = ProtocolTrace(directory, scenario_id="unit-fixture", seed=20, roles=roles)
    registry = SimpleNamespace(snapshot_for_epoch=lambda _: snapshot)
    payer = SimpleNamespace(name="sta1", weight_registry=registry)
    trace.protocol("payment_created", payer, order)
    bundle = Bundle.create("sta1", "auth1", order.to_dtn_payload())
    trace.injection(bundle, stored=True)
    trace.emit({"event": "bundle_application_delivery", "bundle_id": bundle.bundle_id}, "auth1")
    votes = []
    for authority in snapshot.committee[:3]:
        node = SimpleNamespace(name=authority, weight_registry=registry)
        trace.emit({"event": "transfer_order_delivered_to_authority", "order_id": str(order.order_id),
                    "hops": ["sta1", authority]}, authority)
        signed = approval(order, snapshot, authority)
        trace.protocol("authority_signed_transfer", node, signed)
        trace.protocol("signed_transfer_order_delivered_to_collector", payer, signed,
                       accepted_by_collector=True, hops=[authority, "sta1"])
        votes.append(signed.authority_vote)
    cert = ConfirmationOrder(order.order_id, order, votes, time.time(), snapshot.epoch,
                             snapshot.total_weight_units, snapshot.committee_digest)
    trace.protocol("confirmation_created", payer, cert)
    trace.close()
    for name, role in roles.items():
        transport = TransportTrace(directory / f"router-{name}.jsonl",
                                   TraceContext("unit-fixture", 20, name, role, "router"))
        if name == "sta1":
            exchange = transport.begin_batch("auth1", [bundle])
            transport.acknowledge("auth1", exchange, [bundle.bundle_id])
        transport.writer.close()
    nodes = [SimpleNamespace(name=name, position=[1, 1, 0], wintfs={0: SimpleNamespace(
        name=f"{name}-wlan0", range=40.0, channel=5, ssid="meshpayOfflineBenchMesh", mode="g")})
        for name in roles]
    collector = NodeStateCollector(nodes, directory, seed=20, scenario_id="unit-fixture", roles=roles)
    collector.stop()
    documents = {
        "benchmark_config.json": {"clients": 2, "authorities": 4, "seed": 20,
                                  "area_width": 200, "area_height": 200,
                                  "node_range": 40.0, "medium": "mesh", "no_mobility": True},
        "instrumentation_config.json": {"enabled": True, "scenario_id": "unit-fixture",
                                        "transport_payload_goodput_schema_version": 1,
                                        "protocol_hop_trace_schema_version": 1},
        "benchmark.json": {"payment_metrics": {"summary": {"payments_created": 1, "payments_confirmed": 1}},
                           "timing": {"ended_at": time.time() + 121}},
        "weighted_quorum_state.json": {"snapshots": {"0": asdict(snapshot)}},
    }
    for name, data in documents.items():
        (tmp_path / name).write_text(json.dumps(data))
    return tmp_path


def mutate_payment(path, transform):
    target = path / "traces/payments.jsonl"
    events = [json.loads(line) for line in target.read_text().splitlines()]
    transform(events)
    target.write_text("".join(json.dumps(event) + "\n" for event in events))


def test_benign_trace_pass_does_not_grant_scientific_eligibility(trace_run):
    result = review_trace(trace_run)
    assert result["trace_status"] == "PASS", result
    assert result["scientific_eligibility"] == "INVALID"
    assert result["physical_feasibility_status"] == "UNSUPPORTED"
    assert result["observations"]["certification_probability"] == 1


@pytest.mark.parametrize("fault", ["signature", "duplicate_signer", "causality", "deadline", "progress_weight"])
def test_reject_protocol_or_measurement_fault(trace_run, fault):
    def change(events):
        certificate = next(e for e in events if e["event"] == "confirmation_created")
        if fault == "signature":
            certificate["object"]["authority_votes"][0]["signature"] = "corrupt"
        elif fault == "duplicate_signer":
            certificate["object"]["authority_votes"][1] = certificate["object"]["authority_votes"][0]
        elif fault == "causality":
            certificate["time"] = 1
        elif fault == "progress_weight":
            next(e for e in events if e["event"] == "quorum_progress")["collected_weight_units"] = 10000
    mutate_payment(trace_run, change)
    if fault == "deadline":
        path = trace_run / "benchmark.json"
        report = json.loads(path.read_text())
        report["timing"]["ended_at"] = time.time()
        path.write_text(json.dumps(report))
    result = review_trace(trace_run)
    assert result["trace_status"] == "FAIL", result
    if fault == "deadline":
        assert result["observations"]["certification_probability"] is None


@pytest.mark.parametrize("fault", ["missing_file", "missing_record", "truncated_record"])
def test_incomplete_trace_is_invalid(trace_run, fault):
    path = trace_run / "traces/payments.jsonl"
    if fault == "missing_file":
        path.unlink()
    elif fault == "missing_record":
        mutate_payment(trace_run, lambda events: events.pop(1))
    else:
        path.write_text(path.read_text().rstrip("\n"))
    assert review_trace(trace_run)["trace_status"] == "INVALID"


@pytest.mark.parametrize("fault", ["ack_identity", "ack_time", "contact_identity"])
def test_transport_observation_requires_matching_causal_evidence(trace_run, fault):
    path = trace_run / "traces/router-sta1.jsonl"
    events = [json.loads(line) for line in path.read_text().splitlines()]
    if fault.startswith("ack"):
        event = next(e for e in events if e["event"] == "bundle_forward_succeeded")
        if fault == "ack_identity":
            event["exchange_id"] = "unrelated-exchange"
        else:
            event["time"] = 1
    else:
        next(e for e in events if e["event"] == "contact_ended")["contact_id"] = "unrelated-contact"
    path.write_text("".join(json.dumps(event) + "\n" for event in events))
    assert review_trace(trace_run)["trace_status"] == "FAIL"


@pytest.mark.parametrize("fault", ["range", "ssid", "static_movement", "mobile_without_movement"])
def test_applied_topology_must_match_declared_control(trace_run, fault):
    if fault == "mobile_without_movement":
        path = trace_run / "benchmark_config.json"
        config = json.loads(path.read_text())
        config["no_mobility"] = False
        path.write_text(json.dumps(config))
    else:
        path = trace_run / "traces/node_state.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        row = next(e for e in rows if e["event"] == "node_state_observed")
        if fault == "range":
            row["interfaces"][0]["range"] = 300
        elif fault == "ssid":
            row["interfaces"][0]["ssid"] = "other-network"
        else:
            duplicate = dict(row, event_id="new-producer:1", producer_id="new-producer",
                             event_sequence=1, position=[10, 1, 0])
            rows.append(duplicate)
        path.write_text("".join(json.dumps(e) + "\n" for e in rows))
    result = review_trace(trace_run)
    assert result["trace_status"] == "FAIL", result


def test_sampled_movement_satisfies_mobile_control(trace_run):
    config_path = trace_run / "benchmark_config.json"
    config = json.loads(config_path.read_text())
    config["no_mobility"] = False
    config_path.write_text(json.dumps(config))
    path = trace_run / "traces/node_state.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    samples = [e for e in rows if e["event"] == "node_state_observed"]
    for index, sample in enumerate(samples):
        producer = f"mobile-producer-{index}"
        rows.append(dict(sample, event_id=f"{producer}:1", producer_id=producer,
                         event_sequence=1, position=[2, 1, 0] if index == 0 else [1, 1, 0]))
    path.write_text("".join(json.dumps(e) + "\n" for e in rows))
    result = review_trace(trace_run)
    assert result["trace_status"] == "PASS", result
    assert result["checks"]["mobility_observed"]


def test_transit_summary_requires_acknowledged_intermediate_forward(trace_run):
    baseline = review_trace(trace_run)
    assert baseline["observations"]["acknowledged_transit_bundle_forwards"] == 0
    path = trace_run / "traces/router-sta1.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for row in rows:
        if row["event"] in {"contact_started", "contact_ended", "bundle_forward_attempted",
                            "bundle_forward_succeeded"}:
            row["node"] = "sta2"
    path.write_text("".join(json.dumps(e) + "\n" for e in rows))
    result = review_trace(trace_run)
    assert result["trace_status"] == "PASS", result
    assert result["observations"]["acknowledged_transit_bundle_forwards"] == 1
    assert result["observations"]["observed_transit_nodes"] == ["sta2"]


def test_nominal_range_is_not_treated_as_a_hard_contact_cutoff(trace_run):
    path = trace_run / "traces/node_state.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for row in rows:
        if row["event"] == "node_state_observed" and row["node"] == "auth1":
            row["position"] = [100, 1, 0]
    path.write_text("".join(json.dumps(e) + "\n" for e in rows))
    result = review_trace(trace_run)
    assert result["trace_status"] == "PASS", result
    assert result["observations"]["max_acknowledged_transport_endpoint_distance_m"] == 99
    assert result["observations"]["acknowledged_transport_forwards_beyond_requested_range"] == 1


@pytest.mark.parametrize("fault", ["bytes", "rate"])
def test_transport_goodput_recomputed_from_acknowledged_bundles(trace_run, fault):
    path = trace_run / "traces/router-sta1.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    contact = next(e for e in rows if e["event"] == "contact_ended")
    if fault == "bytes":
        contact["acknowledged_payload_bytes"] += 1
    else:
        contact["achieved_payload_goodput_bytes_per_second"] *= 2
    path.write_text("".join(json.dumps(e) + "\n" for e in rows))
    result = review_trace(trace_run)
    assert result["trace_status"] == "FAIL", result
    assert result["checks"]["transport_payload_goodput_arithmetic"] is False


def test_older_transport_trace_remains_reviewable_without_goodput_claim(trace_run):
    config_path = trace_run / "instrumentation_config.json"
    config = json.loads(config_path.read_text())
    config.pop("transport_payload_goodput_schema_version")
    config_path.write_text(json.dumps(config))
    path = trace_run / "traces/router-sta1.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for row in rows:
        if row["event"] == "contact_ended":
            row.pop("acknowledged_payload_bytes")
            row.pop("achieved_payload_goodput_bytes_per_second")
            row.pop("measurement_basis")
    path.write_text("".join(json.dumps(e) + "\n" for e in rows))
    result = review_trace(trace_run)
    assert result["trace_status"] == "PASS", result
    assert result["observations"]["acknowledged_transport_payload_bytes"] is None


def test_counted_certificate_relays_come_from_accepted_signed_return_paths(trace_run):
    path = trace_run / "traces/payments.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    approval = next(e for e in rows if e["event"] == "signed_transfer_order_delivered_to_collector")
    approval["hops"] = [approval["authority"], "sta2", "sta1"]
    path.write_text("".join(json.dumps(e) + "\n" for e in rows))
    result = review_trace(trace_run)
    assert result["trace_status"] == "PASS", result
    assert result["observations"]["certificates_with_relayed_counted_vote"] == 1
    assert result["observations"]["counted_vote_relay_nodes"] == ["sta2"]


def test_malformed_signed_return_path_fails_hop_validation(trace_run):
    path = trace_run / "traces/payments.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    approval = next(e for e in rows if e["event"] == "signed_transfer_order_delivered_to_collector")
    approval["hops"] = ["unknown-relay", "sta1"]
    path.write_text("".join(json.dumps(e) + "\n" for e in rows))
    result = review_trace(trace_run)
    assert result["trace_status"] == "FAIL", result
    assert result["checks"]["signed_return_hop_paths"] is False
