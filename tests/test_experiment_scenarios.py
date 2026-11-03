import pytest

from meshpay.benchmark.experiment_scenarios import (E0, E1, E2, E3, E4, REGISTRY,
                                                    expand_experiment, resolve_config)
from meshpay.benchmark.scenario_runner import e0_workload_override, review_e0_reference_workload
from scripts.plan_meshpay_experiments import build_plan


def test_registry_contains_only_declared_e0_to_e4_factors():
    assert set(REGISTRY) == {spec.scenario_id for spec in E0 + E1 + E2 + E3 + E4}
    assert [len(expand_experiment(f"e{i}")) for i in range(5)] == [2, 4, 4, 5, 12]
    assert all(spec.experiment in {"E0", "E1", "E2", "E3", "E4"} for spec in REGISTRY.values())


def test_attack_scenarios_separate_relay_and_random_loss_controls():
    assert all(spec.attack == "relay" for spec in E2)
    assert all(spec.attack == "relay" for spec in E3[:-1])
    assert E3[-1].attack == "packetloss" and E3[-1].relay_count == 0
    assert all(spec.deadline_s == 120 and spec.authority_weights == "equal_frozen"
               for spec in REGISTRY.values())
    assert REGISTRY["e3_probabilistic_drop"].drop_probability == 0.5
    assert REGISTRY["e3_delay"].delay_s == 5.0


def test_compact_e0_e1_use_25_stations_in_120m_area():
    base = {"clients": 3, "authorities": 4, "area_width": 200,
            "area_height": 200, "medium": "adhoc", "duration": 60}
    static, blockers = resolve_config(base, REGISTRY["e0_compact_static"], 20)
    assert not blockers
    assert (static["clients"], static["authorities"]) == (21, 4)
    assert (static["area_width"], static["area_height"]) == (120, 120)
    assert static["static_topology"] == "compact_grid_25" and static["no_mobility"]
    moving, blockers = resolve_config(base, REGISTRY["e1_low"], 21)
    assert not blockers
    assert (moving["clients"], moving["authorities"]) == (21, 4)
    assert not moving["no_mobility"] and moving["min_velocity"] == 0.5


def test_requested_30m_redundant_study_uses_in_bounds_candidate_geometry():
    from meshpay.benchmark.scenarios import static_position
    base = {"clients": 21, "authorities": 4, "area_width": 120,
            "area_height": 120, "node_range": 30, "duration": 180}
    config, blockers = resolve_config(base, REGISTRY["e4_static_0"], 20)
    assert not blockers
    assert config["static_topology"] == "redundant_diamond_close"
    assert (config["area_width"], config["area_height"]) == (200, 200)
    assert all(0 <= x <= 200 and 0 <= y <= 200
               for x, y in (static_position(i, config["static_topology"]) for i in range(1, 8)))


def test_e0_workload_override_is_explicit_and_benign_only():
    base = {"payment_rate": 0.1, "duration": 60.0}
    result = e0_workload_override(base, REGISTRY["e0_compact_static"],
                                  payment_rate=0.2, duration=180)
    assert result == {"payment_rate": 0.2, "duration": 180.0}
    assert base == {"payment_rate": 0.1, "duration": 60.0}
    with pytest.raises(ValueError):
        e0_workload_override(base, REGISTRY["e1_low"], payment_rate=0.2)
    with pytest.raises(ValueError):
        e0_workload_override(base, REGISTRY["e0_compact_static"], payment_rate=float("nan"))


def test_e0_reference_review_detects_queue_growth_even_when_all_certify_after_drain():
    config = {"payment_rate": 0.2}
    bins = [{"relative_start_s": 10 * i, "relative_end_s": 10 * (i + 1),
             "outstanding_payments": value}
            for i, value in enumerate((0, 1, 2, 2, 3, 4, 6, 8, 10))]
    report = {"timing": {"started_at": 10, "traffic_ended_at": 100},
              "payment_metrics": {"summary": {
                  "payments_created": 20, "payments_confirmed": 20, "payments_accepted": 20},
                  "time_bins_10s": bins}}
    trace = {"trace_status": "PASS", "checks": {"deadline_observation_tail": True},
             "observations": {"certified_by_deadline": 20}}
    events = ([{"event": "payment_created", "order_id": str(i), "time": 10 + i}
               for i in range(20)]
              + [{"event": "confirmation_created", "order_id": str(i),
                  "time": 90 if i < 10 else 110} for i in range(20)]
              + [{"event": "payment_accepted", "order_id": str(i), "time": 120}
                 for i in range(20)])
    result = review_e0_reference_workload(config, report, trace, events)
    assert result["status"] == "NOT_REFERENCE"
    assert result["measurements"]["unconfirmed_at_traffic_stop"] == 10
    assert result["checks"]["non_growing_late_queue"] is False
    for event in events:
        if event["event"] == "confirmation_created":
            event["time"] = 90
    for row, value in zip(bins[-3:], (3, 2, 1)):
        row["outstanding_payments"] = value
    assert review_e0_reference_workload(config, report, trace, events)["status"] == "CANDIDATE"


def test_invalid_scenario_combinations_are_rejected():
    from meshpay.benchmark.experiment_scenarios import ScenarioSpec
    with pytest.raises(ValueError):
        ScenarioSpec("bad", "E5", "bridge", "static")


def test_matrix_plan_marks_unimplemented_topologies_blocked_and_never_has_results():
    base = {"duration": 60, "attack_tpre": 5, "attack_tatk": 30, "attack_tpost": 20,
            "clients": 2, "static_topology": "line", "no_mobility": True}
    config, blockers = resolve_config(base, REGISTRY["e2_bridge_strategic"], 21)
    assert config["seed"] == 21 and config["attack"] == "relay"
    assert config["static_topology"] == "bridge" and config["clients"] == 3
    assert not blockers
    from meshpay.benchmark.experiment_scenarios import ScenarioSpec
    unsupported = ScenarioSpec("e2_unsupported_mobile_bridge", "E2", "bridge", "high",
                               attack="relay", relay_policy="drop_all", relay_count=1)
    _, unsupp_blockers = resolve_config(base, unsupported, 21)
    assert any("bridge topology requires static layout" in b for b in unsupp_blockers)
    _, mobile_redundant_blockers = resolve_config(base, REGISTRY["e4_low_1"], 21)
    assert any("mobile redundant bridge" in b for b in mobile_redundant_blockers)
    plan = build_plan(base, ["E0"], [21, 22])
    assert plan["run_count"] == 4
    assert plan["scientific_results"] is None
    assert all(row["execution"] == "not_started" for row in plan["runs"])
    assert all(row["status"] == "PLAN_ONLY" and row["evidence_scope"] == "observed_payment_outcomes"
               for row in plan["runs"])
