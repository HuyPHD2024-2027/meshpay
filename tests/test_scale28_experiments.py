from __future__ import annotations

import json
import math

from meshpay.benchmark.experiment_scenarios import REGISTRY, resolve_config
from meshpay.benchmark.relay_placement import (
    observed_alternate_return_paths, scaled_quorum_path_support, topology_probe_check)
from meshpay.benchmark.scenario_runner import compile_scenario_config
from meshpay.benchmark.scenarios import static_position
from meshpay.offline.quorum import quorum_threshold
from meshpay.offline.weighted_quorum import WeightRegistry


def _directed_events(links):
    return [{"event": "directed_probe_result", "node": source, "peer": target,
             "success": True, "payload_bytes": 128, "ip_ttl": 1, "time": 10.0}
            for left, right in links for source, target in ((left, right), (right, left))]


def test_scale28_preserves_legacy_and_uses_eight_authorities():
    base = {"clients": 21, "authorities": 4, "area_width": 120,
            "area_height": 120, "node_range": 30, "duration": 180}
    old, old_blockers = resolve_config(base, REGISTRY["e0_compact_static"], 20)
    assert not old_blockers and (old["clients"], old["authorities"]) == (21, 4)
    assert old["static_topology"] == "compact_grid_25"
    for scenario in ("e0_compact_static", "e0_sparse_static", "e1_low",
                     "e2_bridge_strategic", "e3_delay", "e4_static_0"):
        config, blockers = resolve_config(base, REGISTRY[scenario], 20, profile="scale28")
        assert not blockers
        assert (config["clients"], config["authorities"], config["node_range"]) == (20, 8, 30)
    assert quorum_threshold(8) == 6
    bridge, _ = resolve_config(base, REGISTRY["e2_bridge_strategic"], 20, profile="scale28")
    assert bridge["static_topology"] == "bridge_28"
    assert (bridge["area_width"], bridge["area_height"]) == (200, 160)
    diamond, _ = resolve_config(base, REGISTRY["e4_static_0"], 20, profile="scale28")
    assert diamond["static_topology"] == "redundant_bridge_28"
    mobile, blockers = resolve_config(base, REGISTRY["e4_low_1"], 20, profile="scale28")
    assert not blockers and not mobile["no_mobility"]
    assert (mobile["area_width"], mobile["area_height"]) == (200, 160)


def test_eight_equal_authorities_require_six_votes(tmp_path):
    registry = WeightRegistry(tmp_path / "committee.json",
                              [f"auth{i}" for i in range(1, 9)], epoch_size=100)
    snapshot = registry.initialize()
    assert snapshot.total_weight_units == 1_000_000
    assert set(snapshot.weights.values()) == {125_000}
    assert 3 * (5 * 125_000) <= 2 * snapshot.total_weight_units
    assert 3 * (6 * 125_000) > 2 * snapshot.total_weight_units


def test_scale28_static_layouts_are_distinct_and_inside_declared_area():
    for topology, width, height in (("compact_grid_28", 180, 120),
                                    ("bridge_28", 200, 160),
                                    ("redundant_bridge_28", 200, 160)):
        positions = [static_position(i, topology) for i in range(1, 29)]
        assert len(set(positions)) == 28
        assert all(0 <= x <= width and 0 <= y <= height for x, y in positions)
    assert static_position(1, "bridge_28") == (10, 100)
    assert static_position(2, "bridge_28") == (95, 100)
    assert math.dist(static_position(2, "bridge_28"), static_position(26, "bridge_28")) == 55
    assert static_position(21, "bridge_28") == (45, 85)
    assert static_position(28, "bridge_28") == (160, 100)
    assert static_position(2, "redundant_bridge_28") != static_position(3, "redundant_bridge_28")


def test_scale28_probe_gate_requires_four_local_four_remote_and_relay_paths():
    local = [("sta1", "sta4"), ("sta4", "auth1"), ("sta4", "sta2"),
             ("auth1", "auth2"), ("auth2", "auth3"), ("auth3", "auth4")]
    remote = [("auth5", "auth6"), ("auth6", "auth7"), ("auth7", "auth8")]
    bridge = _directed_events(local + remote + [("sta2", "auth5")])
    nodes = [f"sta{i}" for i in range(1, 21)] + [f"auth{i}" for i in range(1, 9)]
    assert scaled_quorum_path_support(bridge, 0, 20, redundant=False)
    assert topology_probe_check("bridge_28", bridge, 0, 20, nodes)[1]
    assert not scaled_quorum_path_support(bridge + _directed_events([("sta4", "auth5")]),
                                          0, 20, redundant=False)
    diamond = _directed_events(local + remote + [("sta4", "sta3"),
                                                 ("sta2", "auth5"), ("sta3", "auth5")])
    assert scaled_quorum_path_support(diamond, 0, 20, redundant=True)
    assert topology_probe_check("redundant_bridge_28", diamond, 0, 20, nodes)[1]
    assert not scaled_quorum_path_support(
        [row for row in diamond if "sta3" not in (row["node"], row["peer"])],
        0, 20, redundant=True)


def test_scale28_attack_rejects_unmatched_old_control(tmp_path):
    old_control = tmp_path / "old_control"
    old_control.mkdir()
    (old_control / "benchmark_config.json").write_text(json.dumps({
        "clients": 3, "authorities": 4, "seed": 20}))
    base = {"clients": 20, "authorities": 8, "area_width": 180,
            "area_height": 120, "node_range": 30, "duration": 180}
    _, placement, blockers = compile_scenario_config(
        base, REGISTRY["e2_bridge_strategic"], 20,
        control_dir=old_control, profile="scale28")
    assert placement is None
    assert any("paired control configuration differs" in reason for reason in blockers)


def test_mobile_alternate_return_paths_need_distinct_timely_routes():
    created = {"event": "payment_created", "order_id": "order", "time": 10.0}
    direct = {"event": "signed_transfer_order_delivered_to_collector",
              "order_id": "order", "authority": "auth1", "hops": ["auth1", "sta1"],
              "accepted_by_collector": True, "time": 20.0}
    relayed = {**direct, "authority": "auth5", "hops": ["auth5", "sta2", "sta1"],
               "time": 21.0}
    assert observed_alternate_return_paths([created, direct, relayed])
    assert not observed_alternate_return_paths([created, direct, {**relayed, "time": 131.0}])
    assert not observed_alternate_return_paths([created, direct, {**relayed, "authority": "auth1"}])
    overlapping = {**direct, "hops": ["auth1", "sta2", "sta1"]}
    assert not observed_alternate_return_paths([created, overlapping, relayed])
