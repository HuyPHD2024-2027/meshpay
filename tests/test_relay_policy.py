from __future__ import annotations

import pytest

from attacks.relay_policy import RelayFaultPolicy, RelayPolicyConfig
from dtn.bundle import Bundle
from dtn.spray_and_wait import SprayAndWaitRouter
from examples.meshpay_benchmark import resolve_attack_target_plan
from meshpay.benchmark.payment_config import MeshPayBenchmarkConfig
from meshpay.benchmark.relay_placement import (bidirectional_probe_graph, rank_user_relays,
                                               redundant_branch_probe_support)
from meshpay.benchmark.scenarios import station_params
from dataclasses import MISSING, fields
import json
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace


def bundle(src="sta1", dst="auth1", kind="transfer_order"):
    return Bundle.create(src, dst, {"type": kind})


@pytest.mark.parametrize("policy,kind,expected", [
    ("honest", "transfer_order", "pass"),
    ("drop_all", "confirmation_order", "drop"),
    ("drop_transfer_order", "transfer_order", "drop"),
    ("drop_transfer_order", "signed_transfer_order", "pass"),
    ("drop_signed_transfer_order", "transfer_order", "pass"),
    ("drop_signed_transfer_order", "signed_transfer_order", "drop"),
])
def test_transit_selectivity(policy, kind, expected):
    fault = RelayFaultPolicy("sta2", RelayPolicyConfig(policy=policy))
    fault.active = True
    assert fault.decision(bundle(kind=kind)) == expected
    assert fault.decision(bundle(src="sta2", kind=kind)) == "pass"
    assert fault.decision(bundle(dst="sta2", kind=kind)) == "pass"
    fault.active = False
    assert fault.decision(bundle(kind=kind)) == "pass"


def test_probability_is_stable_per_bundle_and_seed():
    b = bundle()
    first = RelayFaultPolicy("sta2", RelayPolicyConfig("probabilistic_drop", probability=0.5, seed=91))
    first.active = True
    assert first.decision(b) == first.decision(b)
    assert RelayFaultPolicy("sta2", first.config).decision(b) == "pass"  # inactive
    first.configure(RelayPolicyConfig("probabilistic_drop", probability=1, seed=91), True)
    assert first.decision(b) == "drop"
    first.configure(RelayPolicyConfig("probabilistic_drop", probability=0, seed=91), True)
    assert first.decision(b) == "pass"


def test_delay_retains_until_elapsed_then_cleanup():
    b = bundle()
    fault = RelayFaultPolicy("sta2", RelayPolicyConfig("delay", delay_s=5))
    fault.active = True
    assert fault.decision(b, now=10) == "hold"
    assert fault.decision(b, now=14.9) == "hold"
    assert fault.decision(b, now=15) == "pass"
    fault.configure(fault.config, False)
    assert fault.decision(b, now=11) == "pass"  # already released at 15


@pytest.mark.parametrize("kwargs", [{"policy": "bogus"}, {"probability": 1.1},
                                     {"delay_s": -1}, {"seed": True}])
def test_bad_config_fails(kwargs):
    with pytest.raises(ValueError):
        RelayPolicyConfig(**kwargs)


def test_router_drops_only_selected_transit_and_preserves_spray_copies(tmp_path):
    router = SprayAndWaitRouter(node="sta2", store_path=tmp_path / "store")
    router.relay_fault.configure(RelayPolicyConfig("drop_transfer_order"), True)
    request = bundle(kind="transfer_order")
    approval = bundle(kind="signed_transfer_order")
    local = bundle(src="sta2", kind="transfer_order")
    assert router._process_incoming_batch({"bundles": [b.to_dict() for b in (request, approval, local)]}, "sta1") == 2
    assert not router.store.has(request.bundle_id)
    assert router.store.has(approval.bundle_id)
    assert router.store.has(local.bundle_id)
    copies_before = dict(router._copies)
    visible = router._relay_visible_bundles(router.store.all(), "auth1")
    assert {b.bundle_id for b in visible} == {approval.bundle_id, local.bundle_id}
    assert router._copies == copies_before


def test_router_delay_survives_policy_shutdown_until_release(tmp_path):
    router = SprayAndWaitRouter(node="sta2", store_path=tmp_path / "store")
    config = RelayPolicyConfig("delay", delay_s=5)
    router.relay_fault.configure(config, True)
    request = bundle()
    assert router._process_incoming_batch({"bundles": [request.to_dict()]}, "sta1") == 1
    router.relay_fault.configure(config, False)
    assert router._relay_visible_bundles(router.store.all(), "auth1") == []
    router.relay_fault._held_until[request.bundle_id] = 0
    assert [b.bundle_id for b in router._relay_visible_bundles(router.store.all(), "auth1")] == [request.bundle_id]


def test_selective_policy_recognizes_homogeneous_physical_payload_batch():
    fault = RelayFaultPolicy("sta2", RelayPolicyConfig("drop_signed_transfer_order"))
    fault.active = True
    approval_batch = Bundle.create("auth1", "sta1", {"type": "payload_batch", "data": {
        "items": [{"type": "signed_transfer_order"}, {"type": "signed_transfer_order"}]}})
    request_batch = Bundle.create("sta1", "auth1", {"type": "payload_batch", "data": {
        "items": [{"type": "transfer_order"}, {"type": "transfer_order"}]}})
    assert fault.decision(approval_batch) == "drop"
    assert fault.decision(request_batch) == "pass"


def test_explicit_relay_bridge_selection_and_actor_class():
    source = Path(__file__).parent / "fixtures/benign_preflight/benchmark_config.json"
    values = json.loads(source.read_text())
    for field in fields(MeshPayBenchmarkConfig):
        if field.default is not MISSING:
            values.setdefault(field.name, field.default)
    values["log_dir"] = Path(values["log_dir"])
    values = {field.name: values[field.name] for field in fields(MeshPayBenchmarkConfig)}
    config = replace(MeshPayBenchmarkConfig(**values), attack="relay", relay_policy="drop_all",
                     relay_targets=("sta2",), attack_target_count="1",
                     duration=60, attack_tpre=5, attack_tatk=30, attack_tpost=20)
    config.validate()
    byzantine = {"users": {"byzantine": []}, "authorities": {"byzantine": []}}
    plan = resolve_attack_target_plan(config, byzantine)["primary"]
    assert plan["targets"] == ["sta2"]
    assert plan["selection"] == "explicit_relay_targets"
    with pytest.raises(ValueError, match="composition"):
        resolve_attack_target_plan(replace(config, target_composition="byzantine"), byzantine)


def test_policy_off_matches_unmodified_spray_forwarding(tmp_path):
    baseline = SprayAndWaitRouter(node="sta2", store_path=tmp_path / "baseline")
    controlled = SprayAndWaitRouter(node="sta2", store_path=tmp_path / "controlled")
    controlled.relay_fault.configure(RelayPolicyConfig("drop_all"), False)
    bundles = [bundle(kind="transfer_order"), bundle(src="sta2", kind="confirmation_order")]
    for router in (baseline, controlled):
        for item in bundles:
            router.remember_bundle(item)
    assert [b.bundle_id for b in baseline._relay_visible_bundles(baseline.store.all(), "auth1")] == [
        b.bundle_id for b in controlled._relay_visible_bundles(controlled.store.all(), "auth1")]
    assert baseline._copies == controlled._copies


def test_preattack_graph_scores_bridge_and_redundant_path():
    pairs = [("sta1", "sta2"), ("sta2", "auth1"), ("auth1", "auth2")]
    events = [{"event": "directed_probe_result", "node": a, "peer": b,
               "success": True, "payload_bytes": 4096, "ip_ttl": 1}
              for left, right in pairs for a, b in ((left, right), (right, left))]
    graph = bidirectional_probe_graph(events)
    assert rank_user_relays(graph, "sta1", {"auth1": 2, "auth2": 1})[0] == {
        "node": "sta2", "lost_reachable_weight_units": 3, "benign_transit_forwards": 0,
        "reachable_weight_after_removal": 0}
    pairs.append(("sta1", "sta3"))
    pairs.append(("sta3", "auth1"))
    events = [{"event": "directed_probe_result", "node": a, "peer": b,
               "success": True, "payload_bytes": 4096, "ip_ttl": 1}
              for left, right in pairs for a, b in ((left, right), (right, left))]
    redundant = rank_user_relays(bidirectional_probe_graph(events), "sta1",
                                 {"auth1": 2, "auth2": 1})
    assert all(row["lost_reachable_weight_units"] == 0 for row in redundant)


def test_static_redundant_diamond_has_two_distinct_user_branches():
    config = SimpleNamespace(no_mobility=True, static_topology="redundant_diamond", node_range=80)
    positions = [station_params(i, f"10.0.0.{i}/24", config)["position"] for i in range(1, 8)]
    assert positions[:4] == ["10.00,100.00,0", "70.00,70.00,0",
                             "70.00,130.00,0", "130.00,100.00,0"]
    assert len(set(positions)) == 7
    config.static_topology = "line"
    assert [station_params(i, f"10.0.0.{i}/24", config)["position"]
            for i in range(1, 4)] == ["10.00,10.00,0", "40.00,10.00,0", "70.00,10.00,0"]


def test_redundant_branch_review_rejects_a_missing_reverse_transfer():
    links = [("sta1", "sta2"), ("sta2", "auth1"),
             ("sta1", "sta3"), ("sta3", "auth1")]
    events = [{"event": "directed_probe_result", "node": a, "peer": b,
               "success": True, "payload_bytes": 4096, "ip_ttl": 1, "time": 3}
              for left, right in links for a, b in ((left, right), (right, left))]
    assert redundant_branch_probe_support(events, 2, 4)
    assert not redundant_branch_probe_support(events[:-1], 2, 4)
    assert not redundant_branch_probe_support(events, 4, 5)
    events.append({"event": "directed_probe_result", "node": "sta1", "peer": "auth1",
                   "success": True, "payload_bytes": 4096, "ip_ttl": 1, "time": 3})
    assert not redundant_branch_probe_support(events, 2, 4)
