"""Baseline campaign invariants and honest handling of partial evidence."""

import json

import pytest

from meshpay.experiments.benchmark.phase0 import (
    benchmark_command, load_spec, resolved_config, summarize_run, write_report,
)
from meshpay.experiments.benchmark.scenarios import static_position


def test_reference_config_resolves_to_existing_benchmark(tmp_path):
    spec = load_spec()
    command = benchmark_command(spec, tmp_path / "run", "static", 2.0, 20)
    config = resolved_config(command)
    assert (config["routing"], config["clients"], config["authorities"]) == ("epidemic", 16, 8)
    assert (config["radio_model_version"], config["wifi_mode"], config["bw_mhz"]) == (2, "ax5", 20)
    assert (config["duration"], config["settle_time"], config["node_range"]) == (120, 60, 30)
    assert (config["no_mobility"], config["static_topology"]) == (True, "compact_grid_24")
    assert not config["continuous_contact"] and not config["legacy_vaccine_pruning"]
    mobile = resolved_config(benchmark_command(spec, tmp_path / "mobile", "mobile", 2.0, 20))
    assert not mobile["no_mobility"] and mobile["area_width"] == 200 and mobile["area_height"] == 160
    assert mobile["min_velocity"] == .5 and mobile["max_velocity"] == 2
    points = [static_position(index, "compact_grid_24") for index in range(1, 25)]
    assert len(set(points)) == 24
    assert max(x for x, _ in points) - min(x for x, _ in points) == 25
    assert max(y for _, y in points) - min(y for _, y in points) == 15
    with pytest.raises(ValueError):
        static_position(25, "compact_grid_24")


def test_missing_runs_remain_visible_without_invented_measurements(tmp_path):
    spec = load_spec()
    rows = write_report(tmp_path, spec)
    assert len(rows) == 50
    assert all(not row["complete"] and row["status"] == "NOT_STARTED" for row in rows)
    assert not (tmp_path / "phase0_confirmation_rate.png").exists()
    report = json.loads((tmp_path / "phase0_report.json").read_text())
    assert report["expected_run_count"] == 50 and report["completed_run_count"] == 0
    partial = tmp_path / "mobile_rate4_seed24"
    partial.mkdir()
    (partial / "manifest.json").write_text("{}")
    assert summarize_run(partial, "mobile", 4.0, 24)["status"] == "INCOMPLETE"


def test_censoring_and_payment_funnel_use_observation_horizon(tmp_path):
    run = tmp_path / "static_rate2_seed20"
    run.mkdir()
    spec = load_spec()
    config = resolved_config(benchmark_command(spec, run, "static", 2.0, 20))
    (run / "benchmark_config.json").write_text(json.dumps(config))
    (run / "benchmark.json").write_text(json.dumps({
        "payment_metrics": {
            "summary": {"payments_created": 2, "payments_confirmed": 1,
                        "payments_accepted": 0, "tx_bytes_per_second": 40,
                        "payments_failed_to_submit": 0, "payments_skipped": 0},
            "latency_ms": {"time_to_quorum": {"avg": 1000, "p50": 1000, "p95": 1000}},
            "kaplan_meier_time_to_quorum": {
                "events": 1, "censored": 1, "observations": 2,
                "curve": [{"time_s": 0, "survival_probability": 1},
                          {"time_s": 1, "survival_probability": .5},
                          {"time_s": 60, "survival_probability": .5}]},
        }, "network_metrics": {"summary": {"tx_bytes_per_second": 100}},
        "timing": {"ended_at": 100, "traffic_duration_s": 120}, "weighted_quorum": {
            "epoch": 0, "weights": {f"auth{i}": 125000 for i in range(1, 9)}},
    }))
    (run / "payment.log").write_text(json.dumps({"event": "payment_payload_delivered",
        "payload_type": "transfer_order", "node": "auth1", "order_id": "one"}) + "\n")
    (run / "phase0_status.json").write_text('{"status":"COMPLETED","exit_code":0}')
    for name in ("network_raw.jsonl", "radio_provenance.json", "wmediumd_stats.json",
                 "radio_v2.jsonl.gz", "instrumentation_config.json"):
        (run / name).write_text('{"mcs":7,"bw_mhz":20}' if name == "wmediumd_stats.json" else "{}")
    (run / "traces").mkdir()
    (run / "traces/router-sta1.jsonl").write_text('{"event":"exchange"}\n')
    row = summarize_run(run, "static", 2.0, 20)
    assert row["complete"] and row["transport_positive"]
    assert not row["analysis_eligible"]  # Two payments do not satisfy the 240-payment offered workload.
    assert row["authority_delivered_order_count"] == 1
    assert row["quorum_censored"] == 1 and row["quorum_events"] == 1
    assert row["confirmation_rate"] == .5 and row["acceptance_rate"] == 0
    assert row["interface_tx_bytes_per_second"] == 100
    assert row["payment_payload_tx_bytes_per_second"] == 40
    rows = write_report(tmp_path, spec)
    assert sum(item["complete"] for item in rows) == 1
    assert sum(item.get("analysis_eligible", False) for item in rows) == 0
    group = next(item for item in json.loads((tmp_path / "phase0_groups.json").read_text())
                 if item["topology"] == "static" and item["offered_tps"] == 2)
    assert group["artifact_complete_seeds"] == 1
    assert group["analysis_eligible_seeds"] == 0
    assert group["confirmation_rate_mean"] is None
    assert not (tmp_path / "phase0_confirmation_rate.pdf").exists()
    benchmark = json.loads((run / "benchmark.json").read_text())
    benchmark["payment_metrics"]["summary"]["payments_created"] = 240
    benchmark["payment_metrics"]["kaplan_meier_time_to_quorum"]["observations"] = 240
    benchmark["payment_metrics"]["kaplan_meier_time_to_quorum"]["censored"] = 239
    (run / "benchmark.json").write_text(json.dumps(benchmark))
    rows = write_report(tmp_path, spec)
    assert sum(item.get("analysis_eligible", False) for item in rows) == 1
    assert (tmp_path / "phase0_confirmation_rate.pdf").is_file()
    assert (tmp_path / "phase0_seed20_quorum_cdf.pdf").is_file()
