from __future__ import annotations

import json
import math
from pathlib import Path
from types import SimpleNamespace
import pytest

from attacks.relay_policy import RelayFaultPolicy, RelayPolicyConfig
from meshpay.benchmark.experiment_scenarios import REGISTRY, ScenarioSpec
from meshpay.benchmark.payment_config import MeshPayBenchmarkConfig
from meshpay.benchmark.relay_evidence import probabilistic_decision, review_relay_policy_evidence
from meshpay.benchmark.relay_placement import (
    bidirectional_probe_graph,
    bridge_cut_probe_support,
    control_relay_placement,
    mobile_relay_placement,
    sparse_chain_probe_support,
    topology_probe_check,
)
from meshpay.benchmark.relay_repeatability import review_repeatability
from meshpay.benchmark.scenario_runner import compile_scenario_config, scenario_assignment
from meshpay.benchmark.scenarios import static_position, station_params


def test_bridge_static_positions_and_cut():
    # sta1 at (10,100), sta2 at (70,100), auth1 at (130,100), auth2-4 at x=150,170,190, sta3 at (160,50)
    config = SimpleNamespace(no_mobility=True, static_topology="bridge", node_range=80)
    pos = [station_params(i, f"10.0.0.{i}/24", config)["position"] for i in range(1, 8)]
    assert pos[0] == "10.00,100.00,0"   # sta1
    assert pos[1] == "70.00,100.00,0"   # sta2 (bridge)
    assert pos[2] == "160.00,50.00,0"   # sta3 (off-path)
    assert pos[3] == "130.00,100.00,0"  # auth1
    assert pos[4] == "150.00,100.00,0"  # auth2


def test_sparse_static_positions():
    config = SimpleNamespace(no_mobility=True, static_topology="sparse", node_range=80)
    pos = [station_params(i, f"10.0.0.{i}/24", config)["position"] for i in range(1, 7)]
    assert pos == ["10.00,10.00,0", "70.00,10.00,0", "130.00,10.00,0",
                   "190.00,10.00,0", "250.00,10.00,0", "310.00,10.00,0"]


def test_compact_grid_25_geometry():
    config = SimpleNamespace(no_mobility=True, static_topology="compact_grid_25", node_range=30)
    positions = [station_params(i, f"10.0.0.{i}/24", config)["position"]
                 for i in range(1, 26)]
    assert len(set(positions)) == 25
    assert positions[0] == "12.00,12.00,0"
    assert positions[20] == "12.00,108.00,0"
    assert positions[24] == "108.00,108.00,0"
    assert static_position(1, "line") == (10, 10)
    with pytest.raises(ValueError):
        static_position(26, "compact_grid_25")


def test_range_boundary_has_connected_payment_chain_and_34m_diagonal():
    positions = [static_position(i, "range_boundary") for i in range(1, 8)]
    assert positions == [(10, 10), (40, 10), (10, 26), (70, 10),
                         (100, 10), (130, 10), (160, 10)]
    assert all(math.dist(positions[i], positions[j]) == 30
               for i, j in ((0, 1), (1, 3), (3, 4), (4, 5), (5, 6)))
    assert math.dist(positions[0], positions[2]) == 16
    assert math.dist(positions[1], positions[2]) == 34


def test_bridge_cut_probe_support_detection():
    # Intended path: sta1 <-> sta2 <-> auth1, and sta3 <-> auth1.
    links = [("sta1", "sta2"), ("sta2", "auth1"), ("sta3", "auth1")]
    events = [{"event": "directed_probe_result", "node": a, "peer": b,
               "success": True, "payload_bytes": 4096, "ip_ttl": 1, "time": 10.0}
              for u, v in links for a, b in ((u, v), (v, u))]
    assert bridge_cut_probe_support(events, 5.0, 15.0)

    # Bypass from sta1 to auth1 fails the cut verification
    bypass = list(events) + [{"event": "directed_probe_result", "node": "sta1", "peer": "auth1",
                             "success": True, "payload_bytes": 4096, "ip_ttl": 1, "time": 10.0}]
    assert not bridge_cut_probe_support(bypass, 5.0, 15.0)

    # Missing off-path user contact fails the verification
    without_sta3 = [e for e in events if "sta3" not in (e["node"], e["peer"])]
    assert not bridge_cut_probe_support(without_sta3, 5.0, 15.0)


def test_sparse_chain_probe_support_detection():
    nodes = ["sta1", "sta2", "auth1", "auth2"]
    chain = list(zip(nodes, nodes[1:]))
    events = [{"event": "directed_probe_result", "node": a, "peer": b,
               "success": True, "payload_bytes": 4096, "ip_ttl": 1, "time": 10.0}
              for u, v in chain for a, b in ((u, v), (v, u))]
    assert sparse_chain_probe_support(events, 5.0, 15.0, nodes)

    # Missing one direction breaks the chain
    assert not sparse_chain_probe_support(events[:-1], 5.0, 15.0, nodes)


def test_topology_probe_check_dispatcher():
    events = []
    assert topology_probe_check("line", events, 0, 10, ["sta1", "sta2"]) is None
    res = topology_probe_check("bridge", events, 0, 10, ["sta1", "sta2", "sta3", "auth1"])
    assert res is not None and res[0] == "bridge_cut_probe_support" and not res[1]


from dtn.tracing import EventWriter, TraceContext


def test_mobile_relay_placement_from_benign_control(tmp_path):
    control_dir = tmp_path / "mobile_control"
    control_dir.mkdir()
    traces = control_dir / "traces"
    traces.mkdir()
    (control_dir / "benchmark_config.json").write_text(json.dumps({
        "clients": 3, "authorities": 4, "no_mobility": False, "medium": "adhoc"
    }))
    # sta2 has 10 transit forwards, sta3 has 5, sta1 has 0
    def make_router_trace(node, count):
        ctx = TraceContext("benign", 42, node, "user", "router")
        writer = EventWriter(traces / f"router-{node}.jsonl", ctx)
        for i in range(count):
            writer.emit({"event": "bundle_forward_attempted", "exchange_id": f"ex_{i}",
                         "bundle_id": f"b_{i}", "src": "sta1", "dst": "auth1", "time": 10.0 + i})
            writer.emit({"event": "bundle_forward_succeeded", "exchange_id": f"ex_{i}",
                         "bundle_id": f"b_{i}", "time": 10.5 + i})
        writer.close()

    make_router_trace("sta1", 0)
    make_router_trace("sta2", 10)
    make_router_trace("sta3", 5)

    placement = mobile_relay_placement(control_dir, seed=42, count=1)
    assert placement["strategic"] == "sta2"
    assert placement["strategic_targets"] == ["sta2"]
    assert len(placement["ranking"]) == 3

    two_targets = mobile_relay_placement(control_dir, seed=42, count=2)
    assert two_targets["strategic_targets"] == ["sta2", "sta3"]


def test_policy_evidence_probabilistic_drop():
    events = [
        {"event": "relay_policy_active", "node": "sta2", "time": 10.0},
        {"event": "relay_bundle_considered", "node": "sta2", "transit": True, "bundle_id": "b1",
         "action": probabilistic_decision(123, "sta2", "b1", 0.5), "payload_type": "transfer_order", "time": 15.0},
        {"event": "relay_bundle_suppressed", "node": "sta2", "transit": True, "bundle_id": "b1",
         "action": "drop", "payload_type": "transfer_order", "time": 15.0},
        {"event": "bundle_forward_attempted", "node": "sta2", "exchange_id": "e1", "bundle_id": "local1",
         "src": "sta2", "dst": "auth1", "time": 20.0},
        {"event": "bundle_forward_succeeded", "node": "sta2", "exchange_id": "e1", "bundle_id": "local1",
         "time": 20.5},
        {"event": "relay_policy_inactive", "node": "sta2", "time": 30.0},
    ]
    # If b1 happened to be dropped
    if events[1]["action"] == "drop":
        rev = review_relay_policy_evidence(events, {"attack": "relay", "relay_policy": "probabilistic_drop", "relay_probability": 0.5},
                                           {"targets": ["sta2"], "relay_policy": "probabilistic_drop", "relay_probability": 0.5,
                                            "relay_seed": 123, "relay_policy_active": False}, ["sta2"])
        assert rev["checks"]["policy_effect"]
        assert rev["checks"]["non_target_forwarding"]


def test_policy_evidence_delay():
    events = [
        {"event": "relay_policy_active", "node": "sta2", "time": 10.0},
        {"event": "relay_bundle_considered", "node": "sta2", "transit": True, "bundle_id": "b_del",
         "action": "hold", "payload_type": "transfer_order", "time": 15.0},
        {"event": "relay_bundle_delayed", "node": "sta2", "transit": True, "bundle_id": "b_del",
         "release_at": 20.0, "time": 15.0},
        {"event": "relay_bundle_released", "node": "sta2", "bundle_id": "b_del", "time": 20.0},
        {"event": "bundle_forward_attempted", "node": "sta2", "exchange_id": "e_del", "bundle_id": "b_del", "time": 20.1},
        {"event": "bundle_forward_attempted", "node": "sta2", "exchange_id": "e_loc", "bundle_id": "loc",
         "src": "sta2", "dst": "auth1", "time": 18.0},
        {"event": "bundle_forward_succeeded", "node": "sta2", "exchange_id": "e_loc", "bundle_id": "loc",
         "time": 18.2},
        {"event": "relay_policy_inactive", "node": "sta2", "time": 30.0},
    ]
    rev = review_relay_policy_evidence(events, {"attack": "relay", "relay_policy": "delay", "relay_delay_s": 5.0},
                                       {"targets": ["sta2"], "relay_policy": "delay", "relay_delay_s": 5.0,
                                        "relay_policy_active": False}, ["sta2"])
    assert rev["checks"]["policy_effect"]
    assert rev["checks"]["non_target_forwarding"]


def test_scenario_runner_compilation_and_paired_controls(tmp_path):
    control_dir = tmp_path / "control"
    control_dir.mkdir()
    (control_dir / "benchmark_config.json").write_text(json.dumps({
        "clients": 3, "authorities": 4, "no_mobility": True, "medium": "adhoc", "static_topology": "bridge"
    }))
    (control_dir / "weighted_quorum_state.json").write_text(json.dumps({
        "current_epoch": 0,
        "snapshots": {"0": {"weights": {"auth1": 250000, "auth2": 250000, "auth3": 250000, "auth4": 250000}}}
    }))
    traces = control_dir / "traces"
    traces.mkdir()
    # Directed probes: sta1 <-> sta2 <-> auth1
    probe_writer = EventWriter(traces / "directed_probes.jsonl", TraceContext("benign", 21, "sta1", "user", "probe"))
    for u, v in (("sta1", "sta2"), ("sta2", "auth1")):
        for a, b in ((u, v), (v, u)):
            probe_writer.emit({"event": "directed_probe_result", "node": a, "peer": b,
                               "success": True, "payload_bytes": 4096, "ip_ttl": 1, "time": 5.0})
    probe_writer.close()

    writer1 = EventWriter(traces / "router-sta1.jsonl", TraceContext("benign", 21, "sta1", "user", "router"))
    writer1.close()
    writer2 = EventWriter(traces / "router-sta2.jsonl", TraceContext("benign", 21, "sta2", "user", "router"))
    writer2.emit({
        "event": "bundle_forward_attempted", "exchange_id": "e1", "bundle_id": "b1",
        "src": "sta1", "dst": "auth1", "time": 6.0
    })
    writer2.emit({
        "event": "bundle_forward_succeeded", "exchange_id": "e1", "bundle_id": "b1", "time": 6.1
    })
    writer2.close()

    base = {"clients": 3, "authorities": 4, "duration": 60, "attack_tpre": 10, "attack_tatk": 30, "attack_tpost": 20,
            "static_topology": "bridge", "no_mobility": True}
    spec = REGISTRY["e2_bridge_strategic"]
    config, placement, blockers = compile_scenario_config(base, spec, 21, control_dir=control_dir)
    assert not blockers
    assert config["relay_targets"] == ["sta2"]
    assert placement["strategic"] == "sta2"

    # Paired assignment
    assignment = scenario_assignment(spec, 21, control_dir=control_dir)
    assert assignment["scenario_id"] == "e2_bridge_strategic"
    assert assignment["pair_id"] == "bridge:static:21"
    assert assignment["paired_control_id"] == str(control_dir.resolve())
