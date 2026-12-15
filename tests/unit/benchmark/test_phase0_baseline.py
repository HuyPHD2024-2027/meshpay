"""Baseline campaign invariants and honest handling of partial evidence."""

import json
import gzip
import hashlib
import shutil
import math
import os

import pytest

from meshpay.experiments.benchmark.phase0 import (
    benchmark_command, load_spec, resolved_config, summarize_run, write_report,
)
from meshpay.experiments.benchmark import phase0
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
    assert "phase0_status.json" in phase0.missing_artifacts(tmp_path)
    assert "phase0_status.json" not in phase0.missing_artifacts(tmp_path, include_status=False)
    rows = write_report(tmp_path, spec)
    assert len(rows) == 50
    assert all(not row["complete"] and row["status"] == "NOT_STARTED" for row in rows)
    assert not (tmp_path / "phase0_confirmation_rate.png").exists()
    report = json.loads((tmp_path / "phase0_report.json").read_text())
    assert report["expected_run_count"] == 50 and report["completed_run_count"] == 0
    assert len(json.loads((tmp_path / "phase0_provenance.json").read_text())["selected_runs"]) == 50
    partial = tmp_path / "mobile_rate4_seed24"
    partial.mkdir()
    (partial / "manifest.json").write_text("{}")
    assert summarize_run(partial, "mobile", 4.0, 24)["status"] == "INCOMPLETE"


def test_new_run_requires_pinned_execution_revision(tmp_path, monkeypatch):
    monkeypatch.setattr(phase0.os, "geteuid", lambda: 0)
    monkeypatch.setenv("WMEDIUMD_DIR", "/tmp/native-radio")
    monkeypatch.setattr(phase0.subprocess, "check_output", lambda *_args, **_kwargs: "newer-reporting-commit\n")
    with pytest.raises(SystemExit, match="requires pinned source revision"):
        phase0.main(["run", "--topologies", "static", "--rates", "0.1",
                     "--seeds", "20", "--output-root", str(tmp_path)])
    assert not list(tmp_path.iterdir())


def test_censoring_and_payment_funnel_use_observation_horizon(tmp_path, monkeypatch):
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
                "curve": [{"time_s": 0, "survival_probability": 1, "confirmed": 0, "censored": 0},
                          {"time_s": 1, "survival_probability": .5, "confirmed": 1, "censored": 0},
                          {"time_s": 60, "survival_probability": .5, "confirmed": 0, "censored": 1}]},
        }, "network_metrics": {"summary": {"tx_bytes_per_second": 100}},
        "timing": {"started_at": 0, "ended_at": 180, "traffic_duration_s": 120}, "weighted_quorum": {
            "epoch": 0, "weights": {f"auth{i}": 125000 for i in range(1, 9)}},
    }))
    (run / "payment.log").write_text(json.dumps({"event": "payment_payload_delivered",
        "payload_type": "transfer_order", "node": "auth1", "order_id": "one"}) + "\n"
        + 2 * '{"event":"payment_created"}\n')
    (run / "phase0_status.json").write_text('{"status":"COMPLETED","exit_code":0}')
    source_hashes = {"source.py": "abc"}
    monkeypatch.setattr(phase0, "REFERENCE_SOURCE_FINGERPRINT", phase0._canonical_sha256(source_hashes))
    radio_sources = {"native/test.c": "abc"}
    monkeypatch.setattr(phase0, "REFERENCE_RADIO_SOURCE_FINGERPRINT",
                        hashlib.sha256(json.dumps(radio_sources, sort_keys=True).encode()).hexdigest())
    manifest = {"run_id": run.name, "matched_baseline_id": spec["baseline_id"],
                "source_commit": phase0.REFERENCE_COMMIT, "source_hashes": source_hashes,
                "legacy_seed": 20, "configuration_sha256": phase0._canonical_sha256(config),
                "command": benchmark_command(spec, run, "static", 2.0, 20),
                "resolved_legacy_transport": {"max_bundles_per_exchange": 32,
                                              "max_bytes_per_exchange": 262144,
                                              "buffer_policy": "legacy_unbounded_in_memory"},
                "instrumentation": {"baseline_spec_sha256": hashlib.sha256(phase0.SPEC.read_bytes()).hexdigest(),
                                    "effective_relevant_environment": phase0.ENV,
                                    "tcp_settings": {"sysctls": {"net.ipv4.tcp_syn_retries": "6"}}}}
    (run / "manifest.json").write_text(json.dumps(manifest))
    (run / "requested_config.json").write_text(json.dumps(config))
    radio = {"radio_parameters": config, "executable_sha256": phase0.REFERENCE_RADIO_SHA256,
             "source_fingerprint": phase0.REFERENCE_RADIO_SOURCE_FINGERPRINT,
             "source_hashes": radio_sources, "runtime_hashes": source_hashes,
             "environment": {"WMEDIUMD_WIFI6_MCS": "7", "WMEDIUMD_WIFI6_BW_MHZ": "20",
                             "WMEDIUMD_CONTENTION_VERSION": "2", "WMEDIUMD_CONTENTION_SEED": "20"}}
    (run / "radio_provenance.json").write_text(json.dumps(radio))
    (run / "instrumentation_config.json").write_text(json.dumps({"seed": 20, "scenario_id": run.name}))
    (run / "wmediumd_stats.json").write_text('{"mcs":7,"bw_mhz":20}')
    (run / "network_raw.jsonl").write_text('{"sample":1}\n')
    with gzip.open(run / "radio_v2.jsonl.gz", "wt") as stream:
        stream.write('{"event":"header"}\n')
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
    with (run / "payment.log").open("a") as stream:
        stream.write(238 * '{"event":"payment_created"}\n')
        stream.write('{"event":"payment_submission_finished","submitted":240,"submission_duration_s":120}\n')
    rows = write_report(tmp_path, spec)
    assert sum(item.get("analysis_eligible", False) for item in rows) == 1
    assert (tmp_path / "phase0_confirmation_rate.pdf").is_file()
    assert (tmp_path / "phase0_seed20_quorum_cdf.pdf").is_file()
    assert (tmp_path / "phase0_confirmed_tps.pdf").is_file()
    assert (tmp_path / "phase0_quorum_cdf.pdf").is_file()
    group = next(item for item in json.loads((tmp_path / "phase0_groups.json").read_text())
                 if item["topology"] == "static" and item["offered_tps"] == 2)
    assert group["confirmation_rate_n"] == 1 and group["confirmation_rate_sd"] is None
    assert group["confirmed_tps_observation_mean"] == 1 / 180

    reruns = tmp_path / "reruns"
    reruns.mkdir()
    shutil.copytree(run, reruns / run.name)
    benchmark["timing"]["traffic_duration_s"] = 1202
    (run / "benchmark.json").write_text(json.dumps(benchmark))
    selected = write_report(tmp_path, spec, report_dir=tmp_path / "combined",
                            replacement_root=[reruns])
    assert sum(row["analysis_eligible"] for row in selected) == 1
    assert next(row for row in selected if row["run_id"] == run.name)["artifact_dir"] == str(reruns / run.name)
    combined = json.loads((tmp_path / "combined/phase0_report.json").read_text())
    assert combined["superseded_original_run_count"] == 1
    assert combined["excluded_original_runs"][0]["traffic_duration_s"] == 1202
    assert (tmp_path / "combined/phase0_excluded_originals.csv").is_file()
    provenance = json.loads((tmp_path / "combined/phase0_provenance.json").read_text())
    assert next(item for item in provenance["selected_runs"] if item["run_id"] == run.name)["source_commit"] == phase0.REFERENCE_COMMIT
    assert provenance["excluded_original_runs"][0]["source_commit"] == phase0.REFERENCE_COMMIT
    benchmark["timing"]["traffic_duration_s"] = 120
    (run / "benchmark.json").write_text(json.dumps(benchmark))

    # A bad manifest, mismatched native binary, short workload, or corrupt trace
    # leaves the run visible while preventing scientific pooling.
    manifest["source_commit"] = "wrong"
    (run / "manifest.json").write_text(json.dumps(manifest))
    assert "source_revision" in summarize_run(run, "static", 2.0, 20)["provenance_errors"]
    manifest["source_commit"] = phase0.REFERENCE_COMMIT
    manifest["source_hashes"] = {"source.py": "tampered"}
    (run / "manifest.json").write_text(json.dumps(manifest))
    assert "source_fingerprint" in summarize_run(run, "static", 2.0, 20)["provenance_errors"]
    manifest["source_hashes"] = source_hashes
    manifest["configuration_sha256"] = "wrong"
    (run / "manifest.json").write_text(json.dumps(manifest))
    assert "manifest_configuration_hash" in summarize_run(run, "static", 2.0, 20)["provenance_errors"]
    manifest["configuration_sha256"] = phase0._canonical_sha256(config)
    manifest["command"] = benchmark_command(spec, run, "static", 4.0, 20)
    (run / "manifest.json").write_text(json.dumps(manifest))
    assert "manifest_command_vs_requested_config" in summarize_run(run, "static", 2.0, 20)["provenance_errors"]
    manifest["command"] = benchmark_command(spec, run, "static", 2.0, 20)
    (run / "manifest.json").write_text(json.dumps(manifest))
    radio["executable_sha256"] = "wrong"
    (run / "radio_provenance.json").write_text(json.dumps(radio))
    assert "radio_binary_fingerprint" in summarize_run(run, "static", 2.0, 20)["provenance_errors"]
    radio["executable_sha256"] = phase0.REFERENCE_RADIO_SHA256
    radio["source_fingerprint"] = "wrong"
    (run / "radio_provenance.json").write_text(json.dumps(radio))
    assert "radio_source_fingerprint" in summarize_run(run, "static", 2.0, 20)["provenance_errors"]
    radio["source_fingerprint"] = phase0.REFERENCE_RADIO_SOURCE_FINGERPRINT
    radio["source_hashes"] = {"native/test.c": "tampered"}
    (run / "radio_provenance.json").write_text(json.dumps(radio))
    assert "radio_source_hash_map" in summarize_run(run, "static", 2.0, 20)["provenance_errors"]
    radio["source_hashes"] = radio_sources
    (run / "radio_provenance.json").write_text(json.dumps(radio))
    benchmark["timing"]["traffic_duration_s"] = 1202
    (run / "benchmark.json").write_text(json.dumps(benchmark))
    assert not summarize_run(run, "static", 2.0, 20)["workload_valid"]
    benchmark["timing"]["traffic_duration_s"] = 120
    (run / "benchmark.json").write_text(json.dumps(benchmark))
    (run / "network_raw.jsonl").write_text("{corrupt}\n")
    assert not summarize_run(run, "static", 2.0, 20)["complete"]
    (run / "network_raw.jsonl").write_text('{"sample":1}\n')
    radio_bytes = (run / "radio_v2.jsonl.gz").read_bytes()
    (run / "radio_v2.jsonl.gz").write_bytes(radio_bytes[:-8])
    assert any("radio_v2.jsonl.gz" in item for item in
               summarize_run(run, "static", 2.0, 20)["trace_integrity_errors"])
    (run / "radio_v2.jsonl.gz").write_bytes(radio_bytes)
    (run / "radio_sidecars").mkdir()
    empty_sidecar = run / "radio_sidecars/empty.jsonl.gz"
    empty_sidecar.touch()
    os.utime(empty_sidecar, (100, 100))
    assert any("radio_sidecars/empty.jsonl.gz" in item for item in
               summarize_run(run, "static", 2.0, 20)["trace_integrity_errors"])
    os.utime(empty_sidecar, (181, 181))
    post_horizon = summarize_run(run, "static", 2.0, 20)
    assert post_horizon["complete"] and post_horizon["analysis_eligible"]
    assert "empty_post_observation:radio_sidecars/empty.jsonl.gz" in post_horizon["trace_warnings"]
    empty_sidecar.unlink()
    (run / "manifest.json").unlink()
    assert "manifest.json" in summarize_run(run, "static", 2.0, 20)["missing_artifacts"]


def test_group_statistics_use_eligible_seed_observations(tmp_path, monkeypatch):
    def fake_run(_path, topology, rate, seed):
        eligible = topology == "static" and rate == .1 and seed in (20, 21)
        return {"run_id": phase0.run_id(topology, rate, seed), "topology": topology,
                "offered_tps": rate, "seed": seed, "complete": eligible,
                "analysis_eligible": eligible, "transport_positive": eligible,
                "confirmation_rate": .5 if seed == 20 else .75,
                "confirmed_tps_observation": .04 if seed == 20 else .06,
                "mean_quorum_latency_ms_confirmed_only": 1000 if seed == 20 else 2000,
                "fresh_tcp_connect_median_ms": 10 if seed == 20 else 20,
                "fresh_tcp_connect_p95_ms": 30 if seed == 20 else 40,
                "outbound_exchange_abort_rate": .2 if seed == 20 else .4}

    monkeypatch.setattr(phase0, "summarize_run", fake_run)
    monkeypatch.setattr(phase0, "write_figures", lambda *_: None)
    phase0.write_report(tmp_path, load_spec())
    group = next(item for item in json.loads((tmp_path / "phase0_groups.json").read_text())
                 if item["topology"] == "static" and item["offered_tps"] == .1)
    assert group["analysis_eligible_seeds"] == group["confirmation_rate_n"] == 2
    assert group["confirmation_rate_mean"] == .625
    assert group["confirmation_rate_min"] == .5 and group["confirmation_rate_max"] == .75
    sd = math.sqrt((.125 ** 2 + .125 ** 2))
    assert group["confirmation_rate_sd"] == pytest.approx(sd)
    assert group["confirmation_rate_ci95_low"] == pytest.approx(.625 - 12.706 * sd / math.sqrt(2))
