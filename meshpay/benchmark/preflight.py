"""Artifact review for legacy benign smoke runs, not scientific run validation."""

from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path

from meshpay.benchmark.log_io import read_jsonl_strict
from meshpay.benchmark.payment_metrics import collect_payment_metrics
from meshpay.benchmark.network_metrics import collect_network_metrics


def review_preflight(run_dir: Path) -> dict:
    run_dir = Path(run_dir)
    result = {
        "schema_version": 1, "run_dir": str(run_dir.resolve()),
        "preflight_status": "INVALID", "checks": {}, "findings": [],
        "scientific_eligibility": "INVALID",
        "scope": "Legacy benign certification preflight; not Gate 5 scientific validation.",
        "limitations": [
            "No independently replayable signed certificate evidence in the legacy log.",
            "No precise directed contact intervals, trajectory or applied-radio snapshot.",
            "No launch-time manifest or environment provenance; hashes are captured after execution.",
        ],
    }
    try:
        required = ["benchmark_config.json", "benchmark.json", "benchmark.csv", "payment.log",
                    "network_raw.jsonl", "weighted_quorum_state.json", "byzantine_metadata.json",
                    "byzantine_safety.json"]
        for name in required:
            if not (run_dir / name).is_file():
                raise ValueError(f"missing required artifact: {name}")
        config = json.loads((run_dir / "benchmark_config.json").read_text())
        report = json.loads((run_dir / "benchmark.json").read_text())
        state = json.loads((run_dir / "weighted_quorum_state.json").read_text())
        actors = json.loads((run_dir / "byzantine_metadata.json").read_text())
        safety = json.loads((run_dir / "byzantine_safety.json").read_text())
        events = read_jsonl_strict(run_dir / "payment.log", events=True)
        samples = read_jsonl_strict(run_dir / "network_raw.jsonl")
        if not events or not samples:
            raise ValueError("empty payment or network evidence")
        result["checks"]["artifact_parsing"] = True

        def check(name, condition, reason):
            result["checks"][name] = bool(condition)
            if not condition:
                result["findings"].append(reason)

        check("resolved_configuration", config == report["config"], "config and metrics config differ")
        manifest_path = run_dir / "manifest.json"
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text())
            requested = json.loads((run_dir / "requested_config.json").read_text())
            canonical = json.dumps(requested, sort_keys=True, separators=(",", ":"), allow_nan=False)
            valid_manifest = (
                hashlib.sha256(canonical.encode()).hexdigest() == manifest.get("configuration_sha256")
                and bool(manifest.get("source_hashes")) and bool(manifest.get("python"))
                and bool(manifest.get("platform")) and bool(manifest.get("versions"))
                and all(config.get(k) == value for k, value in requested.items())
            )
            check("launch_manifest_consistency", valid_manifest, "launch manifest or requested config inconsistent")
            if valid_manifest:
                result["limitations"] = [note for note in result["limitations"] if not note.startswith("No launch-time manifest")]
        hashes_path = run_dir / "output_hashes.json"
        if hashes_path.exists():
            expected_hashes = json.loads(hashes_path.read_text())
            check("immutable_output_hashes", all(
                (run_dir / name).is_file() and hashlib.sha256((run_dir / name).read_bytes()).hexdigest() == digest
                for name, digest in expected_hashes.items()), "captured output hash mismatch")
        check("honest_no_attack", config["attack"] == "none"
              and not actors["users"]["byzantine"] and not actors["authorities"]["byzantine"]
              and not any(e["event"] == "attack_started" or e["event"].startswith("byzantine_action") for e in events),
              "not an honest no-attack preflight")
        expected_nodes = {f"sta{i}" for i in range(1, config["clients"] + 1)} | {
            f"auth{i}" for i in range(1, config["authorities"] + 1)}
        authority_nodes = {f"auth{i}" for i in range(1, config["authorities"] + 1)}
        check("declared_committee", all(
            set(snapshot["weights"]) == set(snapshot["committee"]) == authority_nodes
            and sum(snapshot["weights"].values()) == snapshot["total_weight_units"]
            and all(w > 0 for w in snapshot["weights"].values())
            for snapshot in state["snapshots"].values()), "epoch descriptor differs from declared authority population")
        by_node = defaultdict(list)
        for record in samples:
            if not isinstance(record.get("node"), str) or not isinstance(record.get("time"), (int, float)) or not math.isfinite(record["time"]):
                raise ValueError("malformed network sample")
            for field in ("rx_bytes", "tx_bytes"):
                if isinstance(record.get(field), bool) or not isinstance(record.get(field), int) or record[field] < 0:
                    raise ValueError(f"invalid network counter: {field}")
            by_node[record["node"]].append(record)
        check("node_population", set(by_node) == expected_nodes, "network node set differs from config")
        timing = report["timing"]
        start, end = timing["started_at"], timing["ended_at"]
        check("observation_window", end > start and end >= timing["traffic_ended_at"] >= start,
              "invalid observation/traffic boundaries")
        check("network_covers_drain", all(
            len(rows) >= 2 and min(r["time"] for r in rows) <= start + config["network_sample_interval"] * 2
            and max(r["time"] for r in rows) >= end - config["network_sample_interval"] * 2
            for rows in by_node.values()), "network samples do not cover the observation window")
        check("counter_order", all(
            rows == sorted(rows, key=lambda r: r["time"])
            and all(b[f] >= a[f] for a, b in zip(rows, rows[1:]) for f in ("rx_bytes", "tx_bytes"))
            for rows in by_node.values()), "network counter reset or reversed sample times")

        def stage(name):
            return [e for e in events if e["event"] == name]

        created, confirmed, accepted = stage("payment_created"), stage("confirmation_created"), stage("payment_accepted")
        created_by_id = {e["order_id"]: e for e in created}
        check("unique_order_attempts", len(created_by_id) == len(created), "duplicate payment creation IDs")
        check("unique_certifications", len({e["order_id"] for e in confirmed}) == len(confirmed),
              "duplicate certificate creation events")
        deliveries = stage("payment_payload_delivered")
        requests = [e for e in deliveries if e.get("payload_type") == "transfer_order" and e.get("node") in authority_nodes]
        returns = [e for e in deliveries if e.get("payload_type") == "signed_transfer_order"]
        signed = stage("authority_signed_transfer")
        check("nonzero_certification_flow", bool(requests and signed and returns and confirmed),
              "request/approval/return/certificate flow incomplete")
        certificate_math, causal, unique_sequences = True, True, True
        seen_sequences = {}
        thresholds = {}
        for certificate in confirmed:
            order = created_by_id.get(certificate["order_id"])
            if order is None:
                causal = False
                continue
            key = (order["sender"], order["sequence_number"])
            unique_sequences &= key not in seen_sequences or seen_sequences[key] == order["order_id"]
            seen_sequences[key] = order["order_id"]
            epoch = str(certificate["quorum_epoch"])
            snapshot = state["snapshots"][epoch]
            weights, total = snapshot["weights"], snapshot["total_weight_units"]
            threshold = 2 * total // 3 + 1
            thresholds[epoch] = threshold
            signers = certificate["signers"]
            weight = sum(weights.get(a, 0) for a in set(signers))
            certificate_math &= (sum(weights.values()) == total and all(w > 0 for w in weights.values())
                                 and len(signers) == len(set(signers)) == certificate["signer_count"]
                                 and set(signers) <= set(weights) and weight >= threshold
                                 and weight == certificate["collected_weight_units"]
                                 and total == certificate["total_weight_units"])
            causal &= start <= order["time"] <= certificate["time"] <= end
            for authority in signers:
                approvals = [e for e in signed if e.get("order_id") == order["order_id"] and e.get("authority") == authority]
                returned = [e for e in returns if e.get("order_id") == order["order_id"]
                            and e.get("node") == order["sender_host"] and e.get("hops", [None])[0] == authority]
                causal &= any(order["time"] <= a["time"] <= r["time"] <= certificate["time"]
                              for a in approvals for r in returned)
        check("logged_weight_arithmetic", certificate_math, "logged signer membership/uniqueness/weight threshold violated")
        check("causal_request_response", causal, "certificate precedes creation, signing or observed return")
        check("observed_no_conflict", unique_sequences and not safety["safety_violation_observed"],
              "conflicting certification observed")
        recomputed = collect_payment_metrics(run_dir, start, end)["summary"]
        counts = {"payments_created": len(created_by_id), "payments_confirmed": len(confirmed),
                  "payments_accepted": len({e["order_id"] for e in accepted})}
        check("trace_summary_agreement", all(
            recomputed[k] == report["payment_metrics"]["summary"][k] == v for k, v in counts.items()),
            "trace, recomputed and stored payment counts differ")
        network = collect_network_metrics(run_dir, start, end, actor_catalog=config["attack_target_plan"]["catalog"])
        check("network_summary_agreement", all(
            network["summary"][k] == report["network_metrics"]["summary"][k]
            for k in ("rx_bytes", "tx_bytes", "rx_packets", "tx_packets")), "raw network counts differ from report")
        check("network_has_traffic", network["summary"]["rx_bytes"] > 0 and network["summary"]["tx_bytes"] > 0,
              "no measured interface traffic")
        logs = [run_dir / f"{node}-{config['routing']}.log" for node in sorted(expected_nodes)]
        check("retained_daemon_logs", all(p.is_file() for p in logs), "daemon logs missing")
        check("no_logged_tracebacks", not any("Traceback (most recent call last)" in p.read_text()
              for p in logs if p.exists()), "daemon traceback present")
        result["observations"] = {
            **counts, "authority_request_deliveries": len(requests), "authority_signatures": len(signed),
            "approval_returns": len(returns), "epoch_thresholds": thresholds,
            "network_rx_bytes": network["summary"]["rx_bytes"], "network_tx_bytes": network["summary"]["tx_bytes"],
            "same_host_created": sum(e["sender_host"] == e["recipient_host"] for e in created),
            "minimum_observation_tail_s": min(end - e["time"] for e in created) if created else None,
        }
        local_confirmed = {e["order_id"] for e in confirmed
                           if (order := created_by_id.get(e["order_id"])) is not None
                           and order.get("sender_host") == order.get("recipient_host")}
        accepted_ids = {e["order_id"] for e in accepted}
        if local_confirmed - accepted_ids:
            result["limitations"].append(
                "Some certified same-host payments were not accepted in this run.")
        result["preflight_status"] = "PASS" if all(result["checks"].values()) else "FAIL"
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        result["findings"].append(f"{type(exc).__name__}: {exc}")
    result["artifact_hashes"] = {
        str(p.relative_to(run_dir)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(run_dir.rglob("*")) if p.is_file() and not p.is_symlink()
    }
    return result


def compare_preflights(baseline: Path, candidate: Path) -> dict[str, bool]:
    """Compare the declared config, logical seeded workload and terminal counts.

    UUIDs, absolute paths and wall-clock times are deliberately not compared.
    Traffic bytes and real-time latencies vary across emulations and are not
    required to be identical. This is limited to matched static smoke controls.
    """
    from dataclasses import MISSING, fields
    from meshpay.benchmark.payment_config import MeshPayBenchmarkConfig

    configs = [json.loads((Path(p) / "benchmark_config.json").read_text()) for p in (baseline, candidate)]
    logs = [read_jsonl_strict(Path(p) / "payment.log", events=True) for p in (baseline, candidate)]
    ignore = {"log_dir", "clean", "run_fingerprint"}
    checks = {"matched_configuration": all(
        configs[0].get(f.name, f.default if f.default is not MISSING else None)
        == configs[1].get(f.name, f.default if f.default is not MISSING else None)
        for f in fields(MeshPayBenchmarkConfig) if f.name not in ignore)}
    schedules = [sorted((e["sender"], e["recipient"], e["amount"], e["sequence_number"])
                 for e in log if e["event"] == "payment_created") for log in logs]
    checks["matched_logical_workload"] = schedules[0] == schedules[1]
    for event, name in (("confirmation_created", "confirmed_count"), ("payment_accepted", "accepted_count")):
        counts = [len({e["order_id"] for e in log if e["event"] == event}) for log in logs]
        checks["matched_" + name] = counts[0] == counts[1]
    if all((Path(p) / "traces/node_state.jsonl").is_file() for p in (baseline, candidate)):
        snapshots = [applied_radio_snapshot(Path(p)) for p in (baseline, candidate)]
        checks["matched_applied_radio_state"] = snapshots[0] is not None and snapshots[0] == snapshots[1]
    if all((Path(p) / "traces/directed_probes.jsonl").is_file() for p in (baseline, candidate)):
        supports = [traffic_probe_support(Path(p)) for p in (baseline, candidate)]
        checks["matched_traffic_probe_support"] = supports[0] is not None and supports[0] == supports[1]
    return checks


def applied_radio_snapshot(run_dir: Path) -> dict | None:
    """First measured-window interface state for paired static controls."""
    from dtn.tracing import read_traces

    run_dir = Path(run_dir)
    config = json.loads((run_dir / "benchmark_config.json").read_text())
    timing = json.loads((run_dir / "benchmark.json").read_text())["timing"]
    expected = {f"sta{i}" for i in range(1, config["clients"] + 1)} | {
        f"auth{i}" for i in range(1, config["authorities"] + 1)}
    observations = read_traces([run_dir / "traces/node_state.jsonl"])
    snapshot = {}
    for event in observations:
        if (event["event"] != "node_state_observed" or event["time"] < timing["started_at"]
                or event["node"] not in expected or event["node"] in snapshot):
            continue
        interfaces = event.get("interfaces")
        if not isinstance(interfaces, list) or len(interfaces) != 1:
            return None
        interface = interfaces[0]
        if not isinstance(interface, dict) or any(interface.get(k) is None for k in (
                "name", "range", "channel", "txpower", "mode")):
            return None
        snapshot[event["node"]] = {k: interface.get(k) for k in (
            "name", "range", "channel", "ssid", "txpower", "mode")}
    return snapshot if set(snapshot) == expected else None


def traffic_probe_support(run_dir: Path) -> frozenset[tuple[str, str]] | None:
    """Static-control directed pairs with a complete probe inside traffic."""
    from dtn.tracing import read_traces

    run_dir = Path(run_dir)
    config = json.loads((run_dir / "benchmark_config.json").read_text())
    timing = json.loads((run_dir / "benchmark.json").read_text())["timing"]
    nodes = {f"sta{i}" for i in range(1, config["clients"] + 1)} | {
        f"auth{i}" for i in range(1, config["authorities"] + 1)}
    events = read_traces([run_dir / "traces/directed_probes.jsonl"])
    attempts = [e for e in events if e["event"] == "directed_probe_result"
                and timing["started_at"] <= e["time"] <= timing["traffic_ended_at"]]
    attempted_pairs = {(e["node"], e["peer"]) for e in attempts}
    expected_pairs = {(source, destination) for source in nodes for destination in nodes
                      if source != destination}
    if attempted_pairs != expected_pairs:
        return None
    return frozenset((e["node"], e["peer"]) for e in attempts if e.get("success") is True)
