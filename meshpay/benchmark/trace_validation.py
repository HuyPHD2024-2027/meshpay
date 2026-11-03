"""Gate 2 benign trace review; not the complete experimental/scientific validator."""

from __future__ import annotations

from collections import defaultdict
import json
import math
from pathlib import Path

from dtn.tracing import read_traces
from meshpay.offline.crypto import verify_signature
from meshpay.offline.quorum import has_weighted_quorum, verify_authority_vote
from meshpay.offline.weighted_quorum import WeightSnapshot
from meshpay.types.transaction import ConfirmationOrder, SignedTransferOrder, TransferOrder


def review_trace(run_dir: Path, *, deadline_s: float = 120,
                 allow_incomplete_progress: bool = False) -> dict:
    result = {"schema_version": 1, "trace_status": "INVALID", "checks": {}, "findings": [],
              "scientific_eligibility": "INVALID", "physical_feasibility_status": "UNSUPPORTED",
              "scope": "Benign instrumentation smoke; transport contacts are not physical one-hop proof.",
              "assumptions": ["Prototype signature verifier, not production cryptography.",
                              "No wireless capacity inferred from TCP acknowledgement or nominal range."]}
    try:
        if not math.isfinite(deadline_s) or deadline_s <= 0:
            raise ValueError("deadline must be positive and finite")
        run_dir = Path(run_dir)
        config = json.loads((run_dir / "benchmark_config.json").read_text())
        instrumentation = json.loads((run_dir / "instrumentation_config.json").read_text())
        goodput_schema = instrumentation.get("transport_payload_goodput_schema_version")
        if goodput_schema not in (None, 1):
            raise ValueError("unsupported transport payload goodput schema")
        hop_schema = instrumentation.get("protocol_hop_trace_schema_version")
        if hop_schema not in (None, 1):
            raise ValueError("unsupported protocol hop trace schema")
        report = json.loads((run_dir / "benchmark.json").read_text())
        state = json.loads((run_dir / "weighted_quorum_state.json").read_text())
        nodes = {f"sta{i}" for i in range(1, config["clients"] + 1)} | {
            f"auth{i}" for i in range(1, config["authorities"] + 1)}
        roles = {n: "authority" if n.startswith("auth") else "user" for n in nodes}
        paths = [run_dir / "traces/payments.jsonl", run_dir / "traces/node_state.jsonl"] + [
            run_dir / f"traces/router-{node}.jsonl" for node in sorted(nodes)]
        if instrumentation.get("kernel_radio_enabled"):
            paths.append(run_dir / "traces/kernel_radio.jsonl")
        if instrumentation.get("directed_probes_enabled"):
            paths.append(run_dir / "traces/directed_probes.jsonl")
        events = read_traces(paths)
        if instrumentation.get("enabled") is not True or not events:
            raise ValueError("instrumentation was not active or trace is empty")

        def check(name, condition, reason):
            result["checks"][name] = bool(condition)
            if not condition:
                result["findings"].append(reason)

        check("common_envelope", all(e["seed"] == config["seed"]
              and e["scenario_id"] == instrumentation["scenario_id"]
              and (e["node"] not in roles or e["node_role"] == roles[e["node"]]) for e in events),
              "seed, scenario or role mismatch")
        check("no_runtime_processing_errors", not any(e["event"] in {
            "delivery_handler_error", "delivery_listener_error", "async_routing_error",
            "payload_batch_injection_error", "trace_error",
        } for e in events), "runtime/trace processing error was logged")
        if instrumentation.get("kernel_radio_enabled"):
            from meshpay.benchmark.radio_trace import review_kernel_radio
            measurement_start = report["timing"].get("started_at")
            expected_power = {}
            for state_event in events:
                if (state_event["event"] == "node_state_observed"
                        and (measurement_start is None or state_event["time"] >= measurement_start)
                        and state_event["node"] in nodes and state_event["node"] not in expected_power):
                    interfaces = state_event.get("interfaces", [])
                    if isinstance(interfaces, list) and len(interfaces) == 1 and isinstance(interfaces[0], dict):
                        expected_power[state_event["node"]] = interfaces[0].get("txpower")
            result["kernel_radio_review"] = review_kernel_radio(
                events, nodes, config["medium"],
                measurement_started_at=measurement_start,
                expected_txpower_dbm_by_node=expected_power)
            for name, passed in result["kernel_radio_review"]["checks"].items():
                check(name, passed, f"kernel radio check failed: {name}")
        if instrumentation.get("directed_probes_enabled"):
            from meshpay.benchmark.directed_probe import review_directed_probes
            if config["medium"] != "adhoc":
                raise ValueError("directed probes only support ad-hoc mode")
            result["directed_probe_review"] = review_directed_probes(
                events, nodes, measurement_started_at=report["timing"]["started_at"],
                expected_size_bytes=instrumentation["directed_probe_size_bytes"],
                traffic_ended_at=report["timing"]["traffic_ended_at"])
            for name, passed in result["directed_probe_review"]["checks"].items():
                check(name, passed, f"directed probe check failed: {name}")
            result["physical_feasibility_status"] = result["directed_probe_review"]["physical_feasibility_status"]
            from meshpay.benchmark.relay_placement import topology_probe_check
            ordered_nodes = [f"sta{i}" for i in range(1, config["clients"] + 1)] + [
                f"auth{i}" for i in range(1, config["authorities"] + 1)]
            required = topology_probe_check(
                config.get("static_topology", "line") if config.get("no_mobility") else "line",
                events, report["timing"]["started_at"], report["timing"]["traffic_ended_at"], ordered_nodes)
            if required is not None:
                check(*required)

        def stage(name):
            return [event for event in events if event["event"] == name]

        creations = stage("payment_created")
        orders = {}
        creation_times = {}
        for event in creations:
            order = TransferOrder.from_dict(event["object"])
            if str(order.order_id) in orders:
                raise ValueError("duplicate payment attempt in canonical trace")
            orders[str(order.order_id)] = order
            creation_times[str(order.order_id)] = event["time"]
        check("payer_signature_control", bool(orders) and all(
            verify_signature(o.sender, o.signing_dict(), o.signature) for o in orders.values()),
            "missing or invalid payer signature in valid-order cohort")

        def snapshot_for(event):
            epoch = str(event["epoch"])
            raw = state["snapshots"][epoch]
            if event.get("committee_descriptor") != raw:
                raise ValueError("trace committee descriptor differs from stored epoch")
            if any(isinstance(w, bool) or not isinstance(w, int) or w <= 0 for w in raw["weights"].values()):
                raise ValueError("authority weight must be positive integer units")
            if (sum(raw["weights"].values()) != raw["total_weight_units"] or set(raw["weights"]) != set(raw["committee"])
                    or len(raw["committee"]) != len(raw["weights"])):
                raise ValueError("epoch weight or membership mismatch")
            return WeightSnapshot(epoch=raw["epoch"], committee=tuple(raw["committee"]),
                                  committee_digest=raw["committee_digest"], weights=raw["weights"],
                                  total_weight_units=raw["total_weight_units"])

        requests = defaultdict(list)
        signed_events = defaultdict(list)
        request_events = stage("transfer_order_delivered_to_authority")
        if hop_schema == 1:
            check("request_hop_paths", all(
                isinstance(e.get("hops"), list) and len(e["hops"]) >= 2
                and e["hops"][0] == orders[e["order_id"]].sender.split("/", 1)[0]
                and e["hops"][-1] == e["node"] and set(e["hops"]) <= nodes
                for e in request_events if e["order_id"] in orders),
                  "request path endpoints or relay identities do not match created order")
        for event in request_events:
            requests[(event["order_id"], event["node"])].append(event["time"])
        for event in stage("authority_signed_transfer"):
            signed_events[(event["order_id"], event["node"])].append(event["time"])
        check("signing_after_request", all(
            any(creation_times.get(key, math.inf) <= received <= signed
                for received in requests[(key, authority)])
            for (key, authority), times in signed_events.items() for signed in times),
            "authority signature precedes order creation or request delivery")
        observed = defaultdict(dict)
        observed_hops = defaultdict(dict)
        approvals = stage("signed_transfer_order_delivered_to_collector")
        if hop_schema == 1:
            check("signed_return_hop_paths", all(
                isinstance(e.get("hops"), list) and len(e["hops"]) >= 2
                and e["hops"][0] == e["authority"] and e["hops"][-1] == e["node"]
                and set(e["hops"]) <= nodes for e in approvals),
                  "signed-return path endpoints or relay identities invalid")
        approvals_valid = True
        for event in approvals:
            signed = SignedTransferOrder.from_dict(event["object"])
            key, authority = str(signed.order_id), str(signed.authority_vote.authority)
            snapshot = snapshot_for(event)
            valid = key in orders and signed.transfer_order.signing_dict() == orders[key].signing_dict()
            valid = valid and verify_authority_vote(orders[key], signed.authority_vote, snapshot)
            if not valid:
                approvals_valid &= event.get("accepted_by_collector") is not True
                continue
            valid = event["node"] == orders[key].sender.split("/", 1)[0] and event["time"] >= creation_times[key]
            valid = valid and any(signed <= event["time"] for signed in signed_events[(key, authority)])
            approvals_valid &= valid
            if valid and event.get("accepted_by_collector") is True:
                ledger = observed[(key, snapshot.epoch)]
                if event["time"] < ledger.get(authority, math.inf):
                    ledger[authority] = event["time"]
                    if hop_schema == 1:
                        observed_hops[(key, snapshot.epoch)][authority] = event.get("hops", [])
        check("verified_approval_receipts", approvals_valid and (bool(approvals) or allow_incomplete_progress),
              "accepted invalid approval, wrong collector or reversed causal time")
        progress_valid = True
        for event in stage("quorum_progress"):
            raw = state["snapshots"][str(event["epoch"])]
            signers = event["signers"]
            known = observed[(event["order_id"], event["epoch"])]
            progress_valid &= (
                len(signers) == len(set(signers)) and set(signers) <= set(raw["weights"])
                and all(known.get(a, math.inf) <= event["emitted_at"] for a in signers)
                and event.get("accepted_by_collector") is True
                and event["collected_weight_units"] == sum(raw["weights"].get(a, 0) for a in signers)
                and event["total_weight_units"] == raw["total_weight_units"]
                and event["quorum_threshold_units"] == 2 * raw["total_weight_units"] // 3 + 1)
        check("quorum_progress_arithmetic", progress_valid and (bool(stage("quorum_progress")) or allow_incomplete_progress),
              "approval progress contains duplicate, unobserved or incorrectly weighted signers")
        confirmed = {}
        certified_with_relayed_vote = 0
        counted_vote_relays = set()
        certificate_valid, causal, conflict_free = True, True, True
        sequences = {}
        for event in stage("confirmation_created"):
            certificate = ConfirmationOrder.from_dict(event["object"])
            key = str(certificate.order_id)
            snapshot = snapshot_for(event)
            signers = [str(v.authority) for v in certificate.authority_votes]
            weight = sum(v.weight_units for v in certificate.authority_votes)
            valid = (key in orders and certificate.transfer_order.signing_dict() == orders[key].signing_dict()
                     and len(signers) == len(set(signers)) and certificate.quorum_epoch == snapshot.epoch
                     and certificate.total_weight_units == snapshot.total_weight_units
                     and certificate.committee_digest == snapshot.committee_digest
                     and all(verify_authority_vote(certificate.transfer_order, v, snapshot) for v in certificate.authority_votes)
                     and has_weighted_quorum(certificate.transfer_order, certificate.authority_votes, snapshot)
                     and weight >= 2 * snapshot.total_weight_units // 3 + 1)
            certificate_valid &= valid
            if key not in orders:
                continue
            causal &= event["time"] >= creation_times[key] and all(
                observed[(key, snapshot.epoch)].get(a, math.inf) <= event["time"] for a in signers)
            if hop_schema == 1 and valid:
                paths = [observed_hops[(key, snapshot.epoch)].get(a, []) for a in signers]
                if any(len(path) > 2 for path in paths):
                    certified_with_relayed_vote += 1
                    counted_vote_relays.update(relay for path in paths for relay in path[1:-1])
            payer_sequence = (orders[key].sender, orders[key].sequence_number)
            conflict_free &= payer_sequence not in sequences or sequences[payer_sequence] == key
            sequences[payer_sequence] = key
            confirmed[key] = min(confirmed.get(key, math.inf), event["time"])
        check("actual_signature_and_quorum_verifier", certificate_valid, "certificate signature, signer, epoch or threshold violation")
        check("causal_certificate_creation", causal and conflict_free, "certificate precedes approvals or conflicts with payer sequence")

        injected = {e["bundle_id"]: e for e in stage("bundle_injected")}
        delivered = stage("bundle_application_delivery")
        injected_orders = {e["order_id"] for e in stage("transfer_order_injected") if e.get("stored")}
        request_orders = {e["order_id"] for e in stage("transfer_order_delivered_to_authority")}
        check("trace_to_payment_joins", set(orders) <= injected_orders
              and (request_orders <= set(orders) if allow_incomplete_progress else set(orders) <= request_orders)
              and (bool(delivered) or allow_incomplete_progress)
              and all(e.get("bundle_id") in injected for e in delivered),
              "creation/injection/request/application-delivery joins incomplete")
        check("legacy_count_agreement", len(orders) == report["payment_metrics"]["summary"]["payments_created"]
              and len(confirmed) == report["payment_metrics"]["summary"]["payments_confirmed"],
              "canonical and legacy payment counts disagree")
        positions = stage("node_state_observed")
        check("node_state_sampling", {e["node"] for e in positions} == nodes and all(
            isinstance(e.get("position"), list) and len(e["position"]) == 3
            and all(isinstance(v, (int, float)) and math.isfinite(v) for v in e["position"])
            and 0 <= e["position"][0] <= config["area_width"] and 0 <= e["position"][1] <= config["area_height"]
            for e in positions), "node positions missing, nonfinite or outside declared area")
        if "node_range" in config:
            expected_ssid = "meshpayOfflineBenchMesh" if config["medium"] == "mesh" else "meshpayOfflineBench"
            check("applied_interface_configuration", all(
                isinstance(e.get("interfaces"), list) and len(e["interfaces"]) == 1
                and isinstance(e["interfaces"][0], dict)
                and isinstance(e["interfaces"][0].get("range"), (int, float))
                and not isinstance(e["interfaces"][0]["range"], bool)
                and math.isclose(e["interfaces"][0]["range"], config["node_range"], rel_tol=0, abs_tol=1e-6)
                and str(e["interfaces"][0].get("channel")) == "5"
                and e["interfaces"][0].get("ssid") == expected_ssid
                for e in positions), "sampled radio range/channel/SSID differs from requested configuration")
        if "no_mobility" in config and result["checks"]["node_state_sampling"]:
            by_node_position = defaultdict(list)
            for event in positions:
                by_node_position[event["node"]].append(event)
            if config["no_mobility"]:
                check("static_position_stability", all(
                    all(math.dist(row["position"][:2], rows[0]["position"][:2]) <= 1e-6 for row in rows)
                    for rows in by_node_position.values() if rows and rows[0].get("position") is not None),
                    "static node moved in sampled emulator state")
            else:
                check("mobility_observed", all(len(rows) >= 2 for rows in by_node_position.values())
                      and any(math.dist(row["position"][:2], rows[0]["position"][:2]) > 0.1
                              for rows in by_node_position.values() for row in rows[1:]
                              if row.get("position") is not None and rows[0].get("position") is not None),
                      "requested mobility produced no sampled movement")
        contacts = stage("contact_ended")
        check("honest_transport_contact_labels", bool(contacts) and all(
            e.get("contact_layer") == "transport" and e.get("physical_one_hop_verified") is False
            and e["ended_at"] >= e["started_at"] for e in contacts),
            "contact interval invalid or transport observation mislabeled physical")
        check("forwarding_observations", bool(stage("bundle_forward_attempted"))
              and bool(stage("bundle_forward_succeeded")), "missing forwarding intent/ack observations")
        attempts = {(e["node"], e["exchange_id"], e["bundle_id"]): e
                    for e in stage("bundle_forward_attempted")}
        successes = stage("bundle_forward_succeeded")
        check("forwarding_ack_causality", all(
            (attempt := attempts.get((e["node"], e["exchange_id"], e["bundle_id"]))) is not None
            and e["peer"] == attempt["peer"] and e["time"] >= attempt["time"]
            and e["bundle_id"] in injected for e in successes),
            "forwarding acknowledgement lacks matching prior intent/injected bundle")
        transit_successes = [e for e in successes
                             if (attempt := attempts.get((e["node"], e["exchange_id"], e["bundle_id"])))
                             and attempt["node"] not in {attempt["src"], attempt["dst"]}]
        static_edge_distances = None
        if config.get("no_mobility") is True and result["checks"]["node_state_sampling"]:
            anchored_positions = {e["node"]: e["position"] for e in positions}
            static_edge_distances = [math.dist(anchored_positions[e["node"]][:2],
                                               anchored_positions[e["peer"]][:2])
                                     for e in successes if e["node"] in anchored_positions
                                     and e.get("peer") in anchored_positions]
        contact_starts = {(e["node"], e["contact_id"]): e for e in stage("contact_started")}
        check("contact_interval_joins", all(
            (start := contact_starts.get((e["node"], e["contact_id"]))) is not None
            and e["peer"] == start["peer"] and e["started_at"] == start["started_at"]
            for e in contacts), "transport contact end lacks matching start")
        acked_by_exchange = defaultdict(list)
        for event in successes:
            acked_by_exchange[(event["node"], event["exchange_id"])].append(event)
        def measured_goodput_valid(contact):
            if not contact.get("exchange_acknowledged"):
                return contact.get("acknowledged_payload_bytes") is None and contact.get("achieved_payload_goodput_bytes_per_second") is None
            acknowledged = acked_by_exchange[(contact["node"], contact["contact_id"])]
            matching_attempts = [attempts.get((e["node"], e["exchange_id"], e["bundle_id"]))
                                 for e in acknowledged]
            if any(attempt is None or not isinstance(attempt.get("size_bytes"), int)
                   or isinstance(attempt["size_bytes"], bool)
                   or attempt["size_bytes"] < 0 for attempt in matching_attempts):
                return False
            expected_bytes = sum(attempt["size_bytes"] for attempt in matching_attempts)
            elapsed = contact["ended_at"] - contact["started_at"]
            observed_rate = contact.get("achieved_payload_goodput_bytes_per_second")
            return (type(contact.get("acknowledged_payload_bytes")) is int
                    and contact["acknowledged_payload_bytes"] == expected_bytes
                    and contact.get("measurement_basis") == "peer_acknowledged_bundle_payload_over_exchange_window"
                    and ((elapsed > 0 and isinstance(observed_rate, (int, float))
                          and not isinstance(observed_rate, bool)
                          and math.isfinite(observed_rate)
                          and math.isclose(observed_rate, expected_bytes / elapsed, rel_tol=1e-6))
                         or (elapsed == 0 and observed_rate is None)))
        goodput_valid = all(measured_goodput_valid(e) for e in contacts) if goodput_schema == 1 else True
        check("transport_payload_goodput_arithmetic", goodput_valid,
              "acknowledged transport payload bytes or achieved exchange-window goodput inconsistent")
        acked_contacts = [e for e in contacts if e.get("exchange_acknowledged")] if goodput_valid and goodput_schema == 1 else []
        end = report["timing"]["ended_at"]
        enough_tail = all(end - created >= deadline_s for created in creation_times.values())
        check("deadline_observation_tail", enough_tail, "fixed deadline outcome is censored by early run end")
        completed = sum(confirmed.get(key, math.inf) <= created + deadline_s for key, created in creation_times.items())
        result["observations"] = {
            "payments_created": len(orders), "certificates_verified": len(confirmed),
            "verified_approval_receipts": len(approvals), "deadline_s": deadline_s,
            "certificates_with_relayed_counted_vote": certified_with_relayed_vote if hop_schema == 1 else None,
            "counted_vote_relay_nodes": sorted(counted_vote_relays) if hop_schema == 1 else None,
            "certified_by_deadline": completed,
            "certification_probability": completed / len(orders) if enough_tail and orders else None,
            "transport_contact_intervals": len(contacts), "physical_contact_intervals": None,
            "acknowledged_transport_payload_bytes": (
                sum(e["acknowledged_payload_bytes"] for e in acked_contacts) if goodput_schema == 1 and goodput_valid else None),
            "transport_goodput_basis": ("summed_acknowledged_payload_bytes_divided_by_sum_of_acknowledged_exchange_windows"
                                        if goodput_schema == 1 else "not_instrumented_in_this_trace_version"),
            "achieved_transport_payload_goodput_bytes_per_second": (
                sum(e["acknowledged_payload_bytes"] for e in acked_contacts) /
                sum(e["ended_at"] - e["started_at"] for e in acked_contacts)
                if sum(e["ended_at"] - e["started_at"] for e in acked_contacts) > 0 else None),
            "acknowledged_transit_bundle_forwards": len(transit_successes),
            "observed_transit_nodes": sorted({e["node"] for e in transit_successes}),
            "max_acknowledged_transport_endpoint_distance_m": (
                max(static_edge_distances) if static_edge_distances else None),
            "acknowledged_transport_forwards_beyond_requested_range": (
                sum(distance > config["node_range"] for distance in static_edge_distances)
                if static_edge_distances is not None and "node_range" in config else None),
            "transport_endpoint_distance_basis": "static_emulator_positions_not_one_hop_physical_proof",
            "unfinished_or_deadline_missed": len(orders) - completed if enough_tail else None,
        }
        result["trace_status"] = "PASS" if all(result["checks"].values()) else "FAIL"
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        result["findings"].append(f"{type(exc).__name__}: {exc}")
    return result
