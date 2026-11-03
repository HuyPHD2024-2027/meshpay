"""Conservative per-run eligibility review for conditional-liveness studies."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from dtn.tracing import read_traces
from meshpay.benchmark.log_io import read_jsonl_strict
from meshpay.benchmark.trace_validation import review_trace


def _same_host_acceptance_valid(events: list[dict]) -> bool:
    """A locally created certificate must credit its hosted recipient."""
    local = {event["order_id"] for event in events
             if event.get("event") == "payment_created"
             and isinstance(event.get("sender_host"), str)
             and event.get("sender_host") == event.get("recipient_host")}
    confirmed = {event["order_id"] for event in events if event.get("event") == "confirmation_created"}
    accepted = {event["order_id"] for event in events if event.get("event") == "payment_accepted"}
    return local.intersection(confirmed) <= accepted


def _claim_eligibility(checks: dict[str, bool]) -> dict[str, str]:
    """Separate observed outcomes from unmeasured physical assumptions."""
    fault_check = "relay_fault_effective" if "relay_fault_effective" in checks else "benign_fault_control"
    outcome = all(checks.get(name) is True for name in (
        "complete_artifacts", "output_hashes", "manifest_request",
        "configuration_fidelity", "raw_logs_present", "process_completed",
        "protocol_and_quorum_trace", "same_host_certificate_accepted", fault_check))
    if "mobile_alternate_return_paths" in checks:
        outcome = outcome and checks["mobile_alternate_return_paths"] is True
    sampled = outcome and all(checks.get(name) is True for name in (
        "sampled_one_hop_service_capacity", "sampled_mac_service_slots",
        "raw_receiver_frame_capture", "frame_service_slot_provenance"))
    continuous = sampled and checks.get("continuous_physical_contacts") is True
    return {
        "observed_payment_outcomes": "PASS" if outcome else "INVALID",
        "sampled_one_hop_service": "PASS" if sampled else "INVALID",
        "continuous_contact_and_modeled_capacity": "PASS" if continuous else "UNSUPPORTED",
        "unused_residual_payment_capacity": "UNSUPPORTED",
    }


def _physical_contact_evidence_valid(run_dir: Path, config: dict, report: dict,
                                     hashes: dict, instrumentation: dict) -> bool:
    """Reject an unanchored contact summary even if its numeric rows look valid.

    Future emulator telemetry must save both its raw event stream and derived
    intervals before output hashes are finalized. The present runners declare
    no such source, so sampled probes/peer tables cannot pass this gate.
    """
    contact_name = "physical_contact_intervals.jsonl"
    source_name = "traces/physical_link_events.jsonl"
    if (instrumentation.get("physical_contact_source") != "emulator_link_events_v1"
            or contact_name not in hashes or source_name not in hashes):
        return False
    contact_path, source_path = run_dir / contact_name, run_dir / source_name
    if not contact_path.is_file() or not source_path.is_file():
        return False
    contacts = read_jsonl_strict(contact_path)
    source_events = read_jsonl_strict(source_path)
    event_ids = {e.get("event_id") for e in source_events if isinstance(e.get("event_id"), str)}
    nodes = {f"sta{i}" for i in range(1, config["clients"] + 1)} | {
        f"auth{i}" for i in range(1, config["authorities"] + 1)}
    start, end = report["timing"]["started_at"], report["timing"]["ended_at"]
    def finite_positive(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0
    return bool(contacts) and bool(event_ids) and all(
        row.get("measurement_basis") == "emulator_link_events_v1"
        and row.get("source") in nodes and row.get("destination") in nodes
        and row["source"] != row["destination"]
        and isinstance(row.get("started_at"), (int, float))
        and isinstance(row.get("ended_at"), (int, float))
        and not isinstance(row["started_at"], bool) and not isinstance(row["ended_at"], bool)
        and math.isfinite(row["started_at"]) and math.isfinite(row["ended_at"])
        and start <= row["started_at"] < row["ended_at"] <= end
        and finite_positive(row.get("capacity_bytes"))
        and isinstance(row.get("source_event_ids"), list)
        and len(row["source_event_ids"]) >= 2
        and all(event_id in event_ids for event_id in row["source_event_ids"])
        for row in contacts)


def review_experiment_run(run_dir: Path, experiment: str) -> dict:
    run_dir = Path(run_dir)
    checks: dict[str, bool] = {}
    findings: list[str] = []
    mac_service = None
    frame_capture = None

    def check(name: str, valid: bool, reason: str) -> None:
        checks[name] = bool(valid)
        if not valid:
            findings.append(reason)

    try:
        required = ("manifest.json", "requested_config.json", "benchmark_config.json",
                    "benchmark.json", "benchmark.csv", "payment.log", "network_raw.jsonl",
                    "weighted_quorum_state.json", "output_hashes.json", "run_status.json",
                    "instrumentation_config.json")
        missing = [name for name in required if not (run_dir / name).is_file()]
        check("complete_artifacts", not missing, f"missing artifacts: {missing}")
        if missing:
            raise ValueError("required artifacts missing")
        manifest = json.loads((run_dir / "manifest.json").read_text())
        requested = json.loads((run_dir / "requested_config.json").read_text())
        config = json.loads((run_dir / "benchmark_config.json").read_text())
        status = json.loads((run_dir / "run_status.json").read_text())
        report = json.loads((run_dir / "benchmark.json").read_text())
        hashes = json.loads((run_dir / "output_hashes.json").read_text())
        instrumentation = json.loads((run_dir / "instrumentation_config.json").read_text())
        check("output_hashes", bool(hashes) and all(
            (run_dir / name).is_file() and hashlib.sha256((run_dir / name).read_bytes()).hexdigest() == digest
            for name, digest in hashes.items()), "missing or changed hashed raw artifact")
        check("manifest_request", manifest.get("configuration_sha256") == hashlib.sha256(
            json.dumps(requested, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
            and bool(manifest.get("source_hashes")) and bool(manifest.get("python"))
            and bool(manifest.get("platform")), "manifest/request provenance mismatch")
        check("configuration_fidelity", all(config.get(key) == value for key, value in requested.items())
              and config == report.get("config"), "requested, actual, and reported configurations differ")
        events = read_jsonl_strict(run_dir / "payment.log", events=True)
        network = read_jsonl_strict(run_dir / "network_raw.jsonl")
        check("raw_logs_present", bool(events) and bool(network), "empty payment or network log")
        check("same_host_certificate_accepted", _same_host_acceptance_valid(events),
              "a certified payment between accounts on the same station was not accepted locally")
        check("process_completed", status.get("exit_code") == 0 and status.get("execution_status") == "success"
              and report.get("timing", {}).get("ended_at", 0) >= report.get("timing", {}).get("traffic_ended_at", 1),
              "process failed or ended before traffic")
        trace = review_trace(run_dir, allow_incomplete_progress=(
            config.get("attack") not in (None, "none")
            or config.get("static_topology") == "sparse"))
        check("protocol_and_quorum_trace", trace["trace_status"] == "PASS",
              "signature, quorum, causality, contact, or trace review failed")
        if (experiment == "E4" and config.get("clients") == 20
                and config.get("authorities") == 8 and config.get("no_mobility") is False
                and config.get("attack") == "none"):
            from meshpay.benchmark.relay_placement import observed_alternate_return_paths
            payment_trace = read_traces([run_dir / "traces/payments.jsonl"])
            check("mobile_alternate_return_paths",
                  observed_alternate_return_paths(payment_trace),
                  "mobile benign control lacks two timely distinct approval return paths")
        nodes = [f"sta{i}" for i in range(1, config["clients"] + 1)] + [
            f"auth{i}" for i in range(1, config["authorities"] + 1)]
        probe = trace.get("directed_probe_review", {})
        service_bytes = probe.get("traffic_window_observed_service_bytes")
        service_seconds = probe.get("traffic_window_observed_service_seconds")
        service_rate = probe.get("traffic_window_achieved_probe_payload_bytes_per_second")
        check("sampled_one_hop_service_capacity",
              probe.get("status") == "PASS"
              and isinstance(service_bytes, int) and service_bytes > 0
              and isinstance(service_seconds, (int, float)) and service_seconds > 0
              and isinstance(service_rate, (int, float)) and service_rate > 0
              and abs(service_rate - service_bytes / service_seconds) < 1e-6,
              "no digest-verified traffic-window one-hop service-rate observation")
        mac_service = None
        kernel_events = []
        kernel_path = run_dir / "traces/kernel_radio.jsonl"
        if kernel_path.is_file():
            from meshpay.benchmark.contact_evidence import review_mac_service_slots
            kernel_events = read_traces([kernel_path])
            mac_service = review_mac_service_slots(
                kernel_events, set(nodes),
                started_at=report["timing"]["started_at"],
                ended_at=report["timing"]["traffic_ended_at"])
        check("sampled_mac_service_slots", mac_service is not None and mac_service["status"] == "PASS",
              "no valid per-peer received-frame service slots during payment traffic")
        frame_capture = None
        if instrumentation.get("radio_frame_capture_enabled"):
            from meshpay.benchmark.frame_capture import review_frame_capture
            mac_by_node = {}
            for event in kernel_events:
                if (event.get("event") == "kernel_radio_observed" and event.get("query") == "info"
                        and event.get("status") == "ok"):
                    mac = event.get("parsed", {}).get("mac")
                    if isinstance(mac, str) and mac:
                        mac_by_node[event["node"]] = mac
            frame_capture = review_frame_capture(
                run_dir / "traces", set(nodes), mac_by_node,
                started_at=report["timing"]["started_at"],
                ended_at=report["timing"]["traffic_ended_at"])
        expected_capture_names = {f"traces/frames-{node}.{suffix}"
                                  for node in nodes for suffix in ("pcap", "stderr")}
        check("raw_receiver_frame_capture", frame_capture is not None
              and frame_capture["status"] == "PASS"
              and expected_capture_names <= hashes.keys(),
              "raw inbound receiver-side wireless frame capture is absent or invalid")
        slot_path = run_dir / "traces/frame_service_slots.jsonl"
        recorded_slots = read_jsonl_strict(slot_path) if slot_path.is_file() else []
        check("frame_service_slot_provenance", frame_capture is not None
              and frame_capture["status"] == "PASS"
              and "traces/frame_service_slots.jsonl" in hashes
              and recorded_slots == frame_capture["slots"],
              "derived service slots are missing or differ from hashed raw pcaps")
        router_events = read_traces([run_dir / f"traces/router-{node}.jsonl" for node in nodes])
        intentional = [e for e in router_events if e["event"] in {
            "relay_bundle_suppressed", "relay_bundle_delayed", "relay_bundle_held"}]
        if config["attack"] == "relay":
            metadata = json.loads((run_dir / "attack_metadata.json").read_text())
            check("relay_fault_effective", bool(intentional) and bool(metadata.get("targets"))
                  and metadata.get("relay_policy_active") is False,
                  "relay fault did not affect transit traffic or cleanup is unproven")
        else:
            check("benign_fault_control", not intentional, "intentional relay fault in control")
        check("continuous_physical_contacts",
              _physical_contact_evidence_valid(run_dir, config, report, hashes, instrumentation),
              "raw, hashed emulator link events and linked directed contact/capacity intervals are missing")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        findings.append(f"{type(exc).__name__}: {exc}")
    violated = {"output_hashes", "manifest_request", "configuration_fidelity",
                "protocol_and_quorum_trace", "benign_fault_control"}
    status = ("FAIL" if any(checks.get(name) is False for name in violated)
              else "PASS" if checks and all(checks.values()) else "INVALID")
    return {"schema_version": 1, "experiment": experiment, "run_dir": str(run_dir.resolve()),
            "validation_status": status,
            "scientific_eligibility": "PASS" if status == "PASS" else "INVALID",
            "claim_eligibility": _claim_eligibility(checks),
            "checks": checks, "findings": findings,
            "scope": "Per-run evidence audit; paired seed replication is assessed at aggregation.",
            "capacity_interpretation": "Successful probe payload and kernel peer RX deltas are achieved service, not residual payment capacity or continuous physical contact.",
            "sampled_mac_service": ({key: value for key, value in mac_service.items() if key != "slots"}
                                    if mac_service is not None else None),
            "raw_frame_capture": ({key: value for key, value in frame_capture.items() if key != "slots"}
                                  if frame_capture is not None else None)}
