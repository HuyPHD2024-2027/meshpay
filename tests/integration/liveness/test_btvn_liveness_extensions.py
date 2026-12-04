from __future__ import annotations
from meshpay.paths import ROOT

import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

from meshpay.dtn.bundle import Bundle
from meshpay.dtn.store import BundleStore
from examples import meshpay_benchmark as benchmark
from meshpay.experiments.liveness.suite import (
    DEFAULT_BASELINE,
    SPEC_LOOKUP,
    build_benchmark_config,
    build_campaign_specs,
    load_baseline_config,
    prepare_staged_byzantine_plan,
    select_relays_from_control,
    write_byzantine_plan_file,
)
from meshpay.experiments.benchmark.run_artifacts import reserve_run
from meshpay.experiments.benchmark.scenarios import station_params


def _make_bundle(bundle_id: str, created_at: float, hops: list[str], size_bytes: int = 200) -> Bundle:
    return Bundle(
        bundle_id=bundle_id,
        src=hops[0],
        dst="auth1",
        payload={"type": "transfer_order", "data": {"order_id": bundle_id}},
        created_at=time.time() + created_at,
        ttl=600.0,
        hops=list(hops),
        size_bytes=size_bytes,
    )


def test_bundle_store_max_bundles_evicts_oldest_transit_first(tmp_path):
    recorded: list[dict] = []
    store = BundleStore(tmp_path, max_bundles=2)
    store.record_event = recorded.append  # type: ignore[method-assign]

    local_old = _make_bundle("local-1", 10.0, ["sta1"])
    transit_old = _make_bundle("transit-1", 20.0, ["sta2", "sta1"])
    transit_new = _make_bundle("transit-2", 30.0, ["sta3", "sta1"])

    store.save(local_old)
    store.save(transit_old)
    store.save(transit_new)

    assert store.ids() == {"local-1", "transit-2"}
    assert store.diagnostics["capacity_drops"] == 1
    drops = [ev for ev in recorded if ev.get("event") == "buffer_capacity_drop"]
    assert len(drops) == 1
    assert drops[0]["evicted_bundle_id"] == "transit-1"
    assert drops[0]["incoming_bundle_id"] == "transit-2"


def test_bundle_store_max_bytes_evicts_and_unbounded_default_keeps_all(tmp_path):
    bounded = BundleStore(tmp_path / "b", max_bytes=350)
    bounded.save(_make_bundle("b1", 1.0, ["sta2", "sta1"], size_bytes=200))
    bounded.save(_make_bundle("b2", 2.0, ["sta3", "sta1"], size_bytes=200))
    assert bounded.ids() == {"b2"}
    assert bounded.diagnostics["capacity_drops"] == 1

    unbounded = BundleStore(tmp_path / "u")
    for idx in range(5):
        unbounded.save(_make_bundle(f"u{idx}", float(idx), ["sta2", "sta1"], size_bytes=500))
    assert len(unbounded.ids()) == 5
    assert unbounded.diagnostics["capacity_drops"] == 0


def test_station_params_supports_mixed_mobility_profiles(monkeypatch, tmp_path):
    def cfg_for(profile: str):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "benchmark", "--routing", "spray-and-wait", "--clients", "4",
                "--authorities", "2", "--min-velocity", "3.0", "--max-velocity", "5.0",
                "--mobility-profile", profile, "--log-dir", str(tmp_path),
            ],
        )
        return benchmark.build_config(benchmark.parse_args())

    c_bimodal = cfg_for("mixed_bimodal")
    p1 = station_params(1, "10.0.0.1/24", c_bimodal)
    p2 = station_params(2, "10.0.0.2/24", c_bimodal)
    assert (p1["min_v"], p1["max_v"]) == (0.5, 2.0)
    assert (p2["min_v"], p2["max_v"]) == (8.0, 12.0)

    c_static_auth = cfg_for("static_auth_mobile_client")
    assert (station_params(4, "10.0.0.4/24", c_static_auth)["min_v"],
            station_params(4, "10.0.0.4/24", c_static_auth)["max_v"]) == (3.0, 5.0)
    assert (station_params(5, "10.0.0.5/24", c_static_auth)["min_v"],
            station_params(5, "10.0.0.5/24", c_static_auth)["max_v"]) == (0.1, 0.2)

    c_fast_auth = cfg_for("fast_auth_slow_client")
    assert (station_params(4, "10.0.0.4/24", c_fast_auth)["min_v"],
            station_params(4, "10.0.0.4/24", c_fast_auth)["max_v"]) == (0.5, 2.0)
    assert (station_params(5, "10.0.0.5/24", c_fast_auth)["min_v"],
            station_params(5, "10.0.0.5/24", c_fast_auth)["max_v"]) == (8.0, 12.0)


def test_btvn_suite_specs_byzantine_plans_and_relay_selection(tmp_path):
    specs = build_campaign_specs()
    campaigns = {spec.campaign for spec in specs}
    assert campaigns == {"M", "C", "B", "X", "S", "T"}

    # Verify Byzantine plan generation for mixed client flood + authority silent
    triple = SPEC_LOOKUP["x_bimodal_tightcap_top4_fa1"]
    plan_path, byz_users = write_byzantine_plan_file(tmp_path / "triple", triple)
    assert plan_path is not None and plan_path.is_file()
    assert byz_users == set()

    flood_spec = SPEC_LOOKUP["x_medium_tightcap_flood2_top2"]
    flood_plan, flood_users = write_byzantine_plan_file(tmp_path / "flood", flood_spec)
    assert flood_plan is not None and len(flood_users) == 2

    # Relay selection excludes flooding users and splits fast_mules vs slow_nodes
    relays, record = select_relays_from_control(None, flood_spec, seed=20, excluded_users=flood_users)
    assert len(relays) == 2 and set(relays).isdisjoint(flood_users)
    assert record is not None

    fast_spec = SPEC_LOOKUP["x_bimodal_tightcap_fastmules2"]
    fast_relays, _ = select_relays_from_control(None, fast_spec, seed=20)
    assert all(int(r[3:]) % 2 == 0 for r in fast_relays)

    slow_spec = SPEC_LOOKUP["x_bimodal_tightcap_slownodes2"]
    slow_relays, _ = select_relays_from_control(None, slow_spec, seed=20)
    assert all(int(r[3:]) % 2 == 1 for r in slow_relays)


def test_btvn_suite_dry_run_covers_all_campaigns():
    root = Path(ROOT)
    proc = subprocess.run(
        [sys.executable, str(root / "meshpay/experiments/liveness/suite.py"),
         "--dry-run", "--campaign", "all", "--seeds", "20"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert set(payload["campaigns"]) == {"M", "C", "B", "X", "S", "T"}
    assert payload["total_runs"] == len(build_campaign_specs())


def test_staged_byzantine_plan_allows_fresh_reserve_run(tmp_path):
    root = Path(ROOT)
    baseline = load_baseline_config(DEFAULT_BASELINE)
    spec = SPEC_LOOKUP["x_bimodal_tightcap_top4_fa1"]
    run_dir = tmp_path / "x" / "x_bimodal_tightcap_top4_fa1_seed20"

    staged_plan, local_plan, byz_users = prepare_staged_byzantine_plan(run_dir, spec)
    assert staged_plan is not None and staged_plan.is_file()
    assert local_plan == run_dir / "btvn_byzantine_plan.json"
    assert not run_dir.exists()

    config = build_benchmark_config(
        baseline, spec, run_dir, 20,
        relay_targets=["sta1", "sta2", "sta3", "sta4"],
        byzantine_config_path=staged_plan,
    )
    reserve_run(
        run_dir,
        config.to_dict(),
        root=root,
        baseline_id=str(DEFAULT_BASELINE),
        command=["python3", "examples/meshpay_benchmark.py", "--trace"],
        instrumentation={"enabled": True, "kernel_radio_enabled": False},
        purpose="test_staged_byzantine_plan",
    )
    local_plan.write_bytes(staged_plan.read_bytes())
    staged_plan.unlink()
    assert run_dir.is_dir() and local_plan.is_file()
    assert set(byz_users) == set()


def test_standalone_btvn_plotting_extracts_weight_curve(tmp_path):
    from meshpay.telemetry.tracing import EventWriter, TraceContext
    from meshpay.analysis.reporting.liveness import extract_weight_curve

    (tmp_path / "traces").mkdir()
    (tmp_path / "weighted_quorum_state.json").write_text(json.dumps({
        "current_epoch": 0,
        "snapshots": {"0": {"total_weight_units": 800}},
    }), encoding="utf-8")
    writer = EventWriter(
        tmp_path / "traces/payments.jsonl",
        TraceContext("test", 20, "sta1", "user", "runtime"),
    )
    try:
        for ev in (
            {"event": "payment_created", "order_id": "ord-1", "time": 100.0},
            {
                "event": "signed_transfer_order_delivered_to_collector",
                "order_id": "ord-1",
                "authority": "auth1",
                "authority_weight_units": 200,
                "accepted_by_collector": True,
                "time": 105.0,
            },
            {
                "event": "signed_transfer_order_delivered_to_collector",
                "order_id": "ord-1",
                "authority": "auth2",
                "authority_weight_units": 400,
                "accepted_by_collector": True,
                "time": 110.0,
            },
        ):
            writer.emit(ev)
    finally:
        writer.close()
    grid_t, curve = extract_weight_curve(tmp_path)
    assert grid_t[0] == 0.0 and grid_t[-1] == 120.0
    assert curve[grid_t.index(4.0)] == pytest.approx(0.0)
    assert curve[grid_t.index(6.0)] == pytest.approx(0.25)
    assert curve[grid_t.index(10.0)] == pytest.approx(0.75)


def test_benchmark_cli_wifi_mode_defaults_and_validation(monkeypatch, tmp_path):
    monkeypatch.setattr(
        sys, "argv", ["benchmark", "--routing", "spray-and-wait", "--log-dir", str(tmp_path)]
    )
    legacy_cfg = benchmark.build_config(benchmark.parse_args())
    assert (legacy_cfg.wifi_mode, legacy_cfg.channel, legacy_cfg.bw_mhz) == ("g", 5, 20)
    legacy_params = station_params(1, "10.0.0.1/24", legacy_cfg)
    assert "mode" not in legacy_params and "channel" not in legacy_params

    monkeypatch.setattr(
        sys,
        "argv",
        ["benchmark", "--routing", "spray-and-wait", "--wifi-mode", "ax5", "--log-dir", str(tmp_path)],
    )
    ax5_cfg = benchmark.build_config(benchmark.parse_args())
    assert (ax5_cfg.wifi_mode, ax5_cfg.channel, ax5_cfg.bw_mhz) == ("ax5", 36, 20)
    ax5_params = station_params(1, "10.0.0.1/24", ax5_cfg)
    assert ax5_params["mode"] == "ax5" and ax5_params["channel"] == 36

    # Invalid 2.4 GHz channel 5 under 5 GHz ax5 must fail validation
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark", "--routing", "spray-and-wait",
            "--wifi-mode", "ax5", "--channel", "5", "--log-dir", str(tmp_path),
        ],
    )
    with pytest.raises(ValueError, match="channel 5"):
        benchmark.build_config(benchmark.parse_args())

    # 6 GHz ax is unsupported in IBSS ad-hoc mode
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark", "--routing", "spray-and-wait",
            "--medium", "adhoc", "--wifi-mode", "ax", "--log-dir", str(tmp_path),
        ],
    )
    with pytest.raises(ValueError, match="adhoc"):
        benchmark.build_config(benchmark.parse_args())


def test_scenarios_ax5_passes_mode_channel_ht20_and_calibrates_after_build(monkeypatch, tmp_path):
    from meshpay.experiments.benchmark import scenarios

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark", "--routing", "spray-and-wait", "--medium", "adhoc",
            "--wifi-mode", "ax5", "--no-mobility", "--log-dir", str(tmp_path),
        ],
    )
    cfg = benchmark.build_config(benchmark.parse_args())
    calls: list[tuple[str, object]] = []

    class FakeNet:
        def __init__(self, **kwargs):
            calls.append(("new", kwargs))

        def setPropagationModel(self, **kwargs):
            calls.append(("propagation", kwargs))

        def configureNodes(self):
            calls.append(("configure", {}))

        def addLink(self, node, **kwargs):
            calls.append(("addLink", (node.name, kwargs)))

        def build(self):
            calls.append(("build", {}))

    sta1 = type("FakeNode", (), {"name": "sta1", "wintfs": {0: type("I", (), {"name": "sta1-wlan0", "txpower": 1})()}})()
    auth1 = type("FakeNode", (), {"name": "auth1", "wintfs": {0: type("I", (), {"name": "auth1-wlan0", "txpower": 22})()}})()

    monkeypatch.setattr(scenarios, "Mininet_wifi", FakeNet)
    monkeypatch.setattr(scenarios, "create_meshpay_nodes", lambda *args: ([sta1], [auth1]))
    monkeypatch.setattr(scenarios, "configure_mobility", lambda *args: calls.append(("mobility", {})))
    monkeypatch.setattr(
        scenarios,
        "verify_adhoc_ibss_joined",
        lambda nodes, **_kwargs: calls.append(("verify_ibss", [n.name for n in nodes])),
    )
    monkeypatch.setattr(
        scenarios,
        "apply_wifi6_station_calibration",
        lambda nodes, **kwargs: calls.append(("calibrate", ([n.name for n in nodes], kwargs))),
    )

    scenarios.create_wireless_network(cfg, {})
    link_calls = [c[1] for c in calls if c[0] == "addLink"]
    assert len(link_calls) == 2
    assert link_calls[0][1]["mode"] == "ax5"
    assert link_calls[0][1]["channel"] == 36
    assert link_calls[0][1]["ht_cap"] == "HT20"
    assert link_calls[0][1]["txpower"] == 7
    assert link_calls[1][1]["txpower"] == 22
    assert [c[0] for c in calls[-3:]] == ["build", "verify_ibss", "calibrate"]
    assert calls[-2][1] == ["sta1", "auth1"]
    assert calls[-1][1] == (["sta1", "auth1"], {"wifi_mode": "ax5", "channel": 36, "bw_mhz": 20})


def test_btvn_suite_dry_run_defaults_to_ax5_and_supports_legacy_g():
    root = Path(ROOT)
    proc_ax5 = subprocess.run(
        [sys.executable, str(root / "meshpay/experiments/liveness/suite.py"),
         "--dry-run", "--campaign", "M", "--seeds", "20"],
        cwd=root, capture_output=True, text=True, check=True,
    )
    payload_ax5 = json.loads(proc_ax5.stdout)
    assert payload_ax5["wifi_mode"] == "ax5"
    assert payload_ax5["channel"] == 36
    assert payload_ax5["bw_mhz"] == 20
    assert payload_ax5["output_root"].endswith("results/btvn_suite_ax5")
    assert "--wifi-mode ax5 --channel 36 --bw-mhz 20" in payload_ax5["runs"][0]["command"]

    proc_g = subprocess.run(
        [sys.executable, str(root / "meshpay/experiments/liveness/suite.py"),
         "--dry-run", "--campaign", "M", "--seeds", "20", "--wifi-mode", "g"],
        cwd=root, capture_output=True, text=True, check=True,
    )
    payload_g = json.loads(proc_g.stdout)
    assert payload_g["wifi_mode"] == "g"
    assert payload_g["channel"] == 5
    assert payload_g["output_root"].endswith("results/btvn_suite")
    assert "--wifi-mode g --channel 5 --bw-mhz 20" in payload_g["runs"][0]["command"]


def test_apply_wifi6_station_calibration_uses_active_wintf_name(monkeypatch):
    import meshpay.network.wifi6.emulator as w6

    monkeypatch.setattr(w6, "hostapd_supports_80211ax", lambda: False)
    cmds: list[tuple[str, str]] = []

    class DummyNode:
        def __init__(self, name: str, iface_name: str) -> None:
            self.name = name
            self.wintfs = {0: type("Intf", (), {"name": iface_name})()}

        def cmd(self, command: str) -> str:
            cmds.append((self.name, command))
            return "0\n"

    w6.apply_wifi6_station_calibration(
        [DummyNode("sta1", "sta1-mp0"), DummyNode("auth1", "auth1-wlan0")],
        wifi_mode="ax5",
        channel=36,
        bw_mhz=20,
    )
    tc_cmds = [c for _, c in cmds if "tc qdisc replace" in c]
    iw_cmds = [c for _, c in cmds if "set bitrates" in c]
    assert len(tc_cmds) == 2
    assert "dev sta1-mp0" in tc_cmds[0] and "tbf rate 86.03mbit" in tc_cmds[0]
    assert all("netem delay" not in c for c in tc_cmds)
    assert iw_cmds == []

    cmds.clear()
    w6.apply_wifi6_station_calibration(
        [DummyNode("sta1", "sta1-mp0"), DummyNode("auth1", "auth1-wlan0")],
        wifi_mode="ax5",
        channel=36,
        bw_mhz=20,
        pin_bitrates=True,
    )
    iw_cmds_pinned = [c for _, c in cmds if "set bitrates" in c]
    assert "dev sta1-mp0 set bitrates legacy-5 54 ht-mcs-5 7" in iw_cmds_pinned[0]
    assert "dev auth1-wlan0 set bitrates legacy-5 54 ht-mcs-5 7" in iw_cmds_pinned[1]


def test_campaign_t_specs_and_slides_preset_cover_drop_table(tmp_path):
    from meshpay.experiments.liveness.suite import SLIDES_PRESET_CASE_IDS, _case_passed
    from meshpay.analysis.reporting.liveness import (
        DROP_TABLE_SCENARIOS,
        generate_l8_roundtrip_hops,
        load_btvn_suite_runs,
    )

    t_specs = [s for s in build_campaign_specs() if s.campaign == "T"]
    assert len(t_specs) == 72
    assert {s.authorities for s in t_specs} == {8, 16, 24}
    assert {s.clients for s in t_specs} == {8, 16, 24, 32, 40, 48, 56}
    assert {s.payment_rate for s in t_specs} == {0.5, 1.0, 2.0, 5.0}
    assert all(s.routing == "epidemic" for s in t_specs)
    assert all((s.area_width, s.area_height) == (200.0, 160.0) for s in t_specs)
    assert all(s.duration == 60.0 for s in t_specs)
    assert all(s.max_store_bundles == 1024 for s in t_specs)
    assert all(s.max_bundles_per_exchange == 128 for s in t_specs)
    for cid, _label in DROP_TABLE_SCENARIOS:
        assert cid in SLIDES_PRESET_CASE_IDS

    # _case_passed rejects stale spec mismatches (e.g. old store=256 vs current store=1024)
    spec_t = SPEC_LOOKUP["t_dens_24c_8a_r010"]
    run_dir = tmp_path / "suite" / "t" / "t_dens_24c_8a_r010_seed20"
    run_dir.mkdir(parents=True)
    (run_dir / "btvn_run_status.json").write_text(json.dumps({"status": "PASS"}), encoding="utf-8")
    (run_dir / "btvn_metrics.json").write_text(
        json.dumps({"case_id": spec_t.case_id, "n_created": 60}), encoding="utf-8"
    )
    (run_dir / "btvn_case_spec.json").write_text(
        json.dumps({"max_store_bundles": 256, "max_bundles_per_exchange": 64}), encoding="utf-8"
    )
    assert _case_passed(run_dir, spec_t) is False
    (run_dir / "btvn_case_spec.json").write_text(
        json.dumps({
            "max_store_bundles": 1024,
            "max_bundles_per_exchange": 128,
            "duration": 60.0,
            "payment_rate": 1.0,
            "clients": 24,
            "authorities": 8,
        }),
        encoding="utf-8",
    )
    assert _case_passed(run_dir, spec_t) is True

    # load_btvn_suite_runs skips _pre_fix_archive and *_incomplete_* directories
    for bad_dir in (
        tmp_path / "suite" / "_pre_fix_archive" / "old_run",
        tmp_path / "suite" / "t" / "t_scale_20c_8a_r010_seed20_incomplete_1234",
    ):
        bad_dir.mkdir(parents=True)
        (bad_dir / "btvn_run_status.json").write_text(json.dumps({"status": "PASS"}), encoding="utf-8")
        (bad_dir / "btvn_metrics.json").write_text(
            json.dumps({"case_id": "stale_case", "n_created": 60}), encoding="utf-8"
        )
    loaded = load_btvn_suite_runs(tmp_path / "suite")
    assert set(loaded.keys()) == {spec_t.case_id}

    # L8 fallback Panel (b) renders cleanly from Campaign T when Campaign S is absent
    l8_fb = generate_l8_roundtrip_hops(
        {"t_scale_20c_8a_r010": [{"avg_hops_to_auth": 2.1, "avg_hops_back": 2.0, "avg_roundtrip_hops": 4.1}]},
        tmp_path / "figs_fb",
    )
    assert l8_fb["points"] == 2
    assert (tmp_path / "figs_fb" / "L8_roundtrip_hops_scaling.png").is_file()


def test_extract_btvn_metrics_captures_hops_and_layer_drops(tmp_path):
    from meshpay.experiments.liveness.suite import extract_btvn_metrics

    run_dir = tmp_path / "run_t"
    traces = run_dir / "traces"
    traces.mkdir(parents=True)
    (run_dir / "benchmark_config.json").write_text(json.dumps({"byzantine": {}}), encoding="utf-8")
    (run_dir / "weighted_quorum_state.json").write_text(
        json.dumps({"current_epoch": 0, "snapshots": {"0": {"total_weight_units": 4}}}),
        encoding="utf-8",
    )
    (run_dir / "benchmark.json").write_text(
        json.dumps({
            "timing": {"started_at": 100.0, "ended_at": 170.0, "traffic_duration_s": 60.0},
            "network_metrics": {
                "summary": {
                    "network_rx_plus_tx_packets_total": 500,
                    "network_rx_plus_tx_bytes_total": 120000,
                    "network_rx_dropped_total": 3,
                    "network_tx_dropped_total": 2,
                    "network_rx_errors_total": 1,
                    "network_tx_errors_total": 0,
                }
            },
        }),
        encoding="utf-8",
    )
    (run_dir / "wmediumd_stats.json").write_text(
        json.dumps({
            "unicast_data_queued": 400,
            "unicast_tx_retries_extra": 15,
            "unicast_data_dropped_noack": 4,
            "rx_dropped_interference": 7,
            "rx_dropped_per": 2,
            "rx_dropped_cca": 1,
        }),
        encoding="utf-8",
    )
    from meshpay.telemetry.tracing import EventWriter, TraceContext

    pay_events = [
        {"event": "payment_created", "order_id": "o1", "time": 105.0},
        {"event": "transfer_order_delivered_to_authority", "order_id": "o1", "hops": ["sta1", "sta2", "auth1"], "time": 108.0},
        {"event": "signed_transfer_order_delivered_to_collector", "order_id": "o1", "authority": "auth1", "authority_weight_units": 4, "accepted_by_collector": True, "hops": ["auth1", "sta3", "sta4", "sta1"], "time": 112.0},
        {"event": "confirmation_created", "order_id": "o1", "time": 115.0},
    ]
    pay_writer = EventWriter(traces / "payments.jsonl", TraceContext("run_t", 20, "sta1", "user", "runtime"))
    try:
        for ev in pay_events:
            pay_writer.emit(ev)
    finally:
        pay_writer.close()

    router_events = (
        {"event": "exchange", "sent": 2},
        {"event": "exchange_failed", "peer": "sta2"},
        {"event": "buffer_capacity_drop"},
        {"event": "bundle_dropped"},
        {"event": "relay_bundle_suppressed"},
    )
    router_writer = EventWriter(traces / "router-sta1.jsonl", TraceContext("run_t", 20, "sta1", "user", "runtime"))
    try:
        for ev in router_events:
            router_writer.emit(ev)
    finally:
        router_writer.close()
    spec = SPEC_LOOKUP["t_dens_8c_8a_r010"]
    metrics = extract_btvn_metrics(run_dir, spec, seed=20)
    assert metrics["n_certified_60s"] == 1
    assert metrics["certified_per_60s"] == pytest.approx(1.0)
    assert metrics["avg_hops_to_auth"] == pytest.approx(2.0)
    assert metrics["avg_hops_back"] == pytest.approx(3.0)
    assert metrics["avg_roundtrip_hops"] == pytest.approx(5.0)
    assert metrics["mac_stats_available"] is True
    assert metrics["mac_unicast_tx_retries"] == 15
    assert metrics["mac_rx_per_drops"] == 2
    assert metrics["mac_out_of_range_cca"] == 1
    assert metrics["mac_total_drops"] == 13
    assert metrics["net_total_drops"] == 6
    assert metrics["dtn_exchanges_failed"] == 1
    assert metrics["capacity_drops_total"] == 1
    assert metrics["dtn_bundle_ttl_or_dup_drops"] == 1
    assert metrics["suppressed_bundles"] == 1


def test_l7_l8_and_drop_table_plot_generation(tmp_path):
    from meshpay.analysis.reporting.liveness import (
        apply_pub_style,
        generate_c2_packet_drop_table,
        generate_campaign_t_hops_and_drops,
        generate_l7_throughput_vs_nodes_and_tx,
        generate_l8_roundtrip_hops,
    )
    import matplotlib.pyplot as plt

    apply_pub_style(plt)
    suite: dict[str, list[dict]] = {}
    for nc, na in ((4, 2), (10, 4), (20, 8), (30, 12), (40, 16)):
        for rate in (0.5, 1.0, 2.0, 3.0, 5.0, 10.0):
            cid = f"t_scale_{nc}c_{na}a_r{int(round(rate * 10)):03d}"
            suite[cid] = [{
                "case_id": cid,
                "n_created": int(round(rate * 60)),
                "n_confirmed": min(int(round(rate * 60)), (nc + na) * 2),
                "n_certified_60s": min(int(round(rate * 60)), (nc + na) * 2) - 1,
                "certified_per_60s": float(min(int(round(rate * 60)), (nc + na) * 2)),
                "p_q_120s": 0.75,
                "avg_hops_to_auth": 1.2 + (nc + na) / 40.0,
                "avg_hops_back": 1.1 + (nc + na) / 40.0,
                "avg_roundtrip_hops": 2.3 + (nc + na) / 20.0,
                "mac_stats_available": True,
                "mac_unicast_tx_frames": 200,
                "mac_unicast_tx_retries": 5,
                "mac_total_drops": 3,
                "net_packets_total": 300,
                "net_total_drops": 1,
                "dtn_exchanges_failed": 2,
                "capacity_drops_total": 4,
                "dtn_bundle_ttl_or_dup_drops": 1,
                "suppressed_bundles": 0,
            }]
    for na in (4, 8, 12, 16):
        suite[f"s_authscale_20c_{na}a"] = [{
            "case_id": f"s_authscale_20c_{na}a",
            "avg_hops_to_auth": 1.8,
            "avg_hops_back": 1.9,
            "avg_roundtrip_hops": 3.7,
        }]
    suite["m_medium"] = suite["t_scale_20c_8a_r010"]
    suite["t_dens_24c_8a_r050"] = suite["t_scale_20c_8a_r100"]
    suite["t_dens_40c_16a_r020"] = suite["t_scale_40c_16a_r030"]

    l7 = generate_l7_throughput_vs_nodes_and_tx(suite, tmp_path)
    l8 = generate_l8_roundtrip_hops(suite, tmp_path)
    l8_l9 = generate_campaign_t_hops_and_drops(suite, tmp_path)
    dt = generate_c2_packet_drop_table(suite, tmp_path)
    assert l7["points"] == 120
    assert l8_l9["points"] == 180
    assert (tmp_path / "Campaign_T_deadline_run_end_diagnostics.csv").is_file()
    assert l8["points"] == 14
    assert dt["rows"] >= 3
    assert (tmp_path / "L7_throughput_vs_nodes_and_tx.png").is_file()
    for stem in (
        "L7a_deadline60s_vs_nodes",
        "L7b_deadline60s_vs_offered_tx",
        "L7c_run_end_vs_nodes",
        "L7d_run_end_vs_offered_tx",
        "L8a_avg_hops_vs_nodes",
        "L8b_avg_hops_vs_offered_tx",
        "L9a_mac_drops_vs_nodes",
        "L9b_mac_drops_vs_offered_tx",
        "L9c_payload_drops_vs_nodes",
        "L9d_payload_drops_vs_offered_tx",
    ):
        assert (tmp_path / f"{stem}.png").is_file()
    assert not list(tmp_path.glob("*.pdf"))
    assert (tmp_path / "L8_roundtrip_hops_scaling.png").is_file()
    assert (tmp_path / "C2_packet_drops_table.tex").is_file()
    assert (tmp_path / "C2_packet_drops_table.csv").is_file()


def test_campaign_t_density_figures_and_collision_table(tmp_path):
    from meshpay.analysis.reporting.liveness import (
        apply_pub_style,
        generate_campaign_t_density_figures,
    )
    import matplotlib.pyplot as plt

    apply_pub_style(plt)
    suite: dict[str, list[dict]] = {}
    for na in (8, 16, 24):
        for nc in (8, 16, 24, 32, 40):
            for rate in (0.5, 1.0, 2.0, 5.0):
                tx = int(round(rate * 60))
                cid = f"t_dens_{nc}c_{na}a_r{int(round(rate * 10)):03d}"
                suite[cid] = [{
                    "case_id": cid,
                    "n_created": tx,
                    "n_confirmed": max(1, tx // 2),
                    "n_certified_60s": max(1, tx // 3),
                    "n_to_deliveries": tx * na - 2,
                    "n_sto_deliveries": tx * (na // 2),
                    "avg_roundtrip_hops": 3.5 + nc / 40.0,
                    "dtn_exchanges_ok": 1200 + nc * 10,
                    "dtn_exchanges_failed": 25,
                    "mac_unicast_tx_frames": 25000 + nc * 500,
                    "mac_unicast_tx_failed": 400 + na * 10,
                    "mac_unicast_tx_retries": 3200 + nc * 30,
                    "mac_rx_interference_drops": 180 + nc * 5,
                    "mac_hidden_terminal_overlaps": 95 + na * 3,
                    "mac_total_drops": 650 + nc * 12,
                    "capacity_drops_total": 12,
                    "dtn_bundle_ttl_or_dup_drops": 8,
                }]

    res = generate_campaign_t_density_figures(suite, tmp_path)
    assert res["table_rows"] == 60
    assert res["points"] == 240
    assert not list(tmp_path.glob("*.pdf"))
    for na in (8, 16, 24):
        for suffix in (
            "certified_vs_density",
            "avg_hops_vs_density",
            "mac_drops_vs_density",
            "payload_drops_vs_density",
        ):
            assert (tmp_path / f"T_A{na}_{suffix}.png").is_file()

    md_text = (tmp_path / "Campaign_T_density_diagnostics.md").read_text(encoding="utf-8")
    for header in (
        "TO Deliv. (%)",
        "STO Deliv. (%)",
        "MAC Retries (Ret/TX)",
        "Interf. Drops",
        "HT Overlaps",
    ):
        assert header in md_text
    assert (tmp_path / "Campaign_T_density_diagnostics.csv").is_file()


def test_update_c2_slides_populates_notes_and_drop_table(tmp_path):
    from meshpay.analysis.reporting.report_slides import update_c2_slides

    real_c2 = Path("/home/huydq/PHD2024-2027/Latex/Second_Year_PHD_Report_Slides/contribution_2.tex")
    slides_dir = tmp_path / "slides"
    slides_dir.mkdir()
    c2_copy = slides_dir / "contribution_2.tex"
    if real_c2.is_file():
        c2_copy.write_text(real_c2.read_text(encoding="utf-8"), encoding="utf-8")
    else:
        c2_copy.write_text(
            "\n".join([
                "% C2_SETUP_WIFI_BEGIN",
                "placeholder",
                "% C2_SETUP_WIFI_END",
                "% C2_DROP_TABLE_BEGIN",
                "placeholder",
                "% C2_DROP_TABLE_END",
                r"\keybox{Title}{",
                "% C2_L7_NOTE_BEGIN",
                "placeholder",
                "% C2_L7_NOTE_END",
                r"\keybox{Title}{",
                "% C2_L8_NOTE_BEGIN",
                "placeholder",
                "% C2_L8_NOTE_END",
            ]) + "\n",
            encoding="utf-8",
        )

    suite_root = tmp_path / "suite"
    sample_cases = (
        ("t_scale_4c_2a_r010", 12, 1.5, 1.2, 2.7),
        ("t_scale_40c_16a_r010", 48, 2.4, 2.3, 4.7),
        ("t_scale_40c_16a_r100", 85, 2.6, 2.5, 5.1),
        ("m_medium", 36, 1.9, 1.8, 3.7),
    )
    for cid, n_conf, h_to, h_back, h_rt in sample_cases:
        rdir = suite_root / cid / f"{cid}_seed20"
        rdir.mkdir(parents=True)
        (rdir / "btvn_run_status.json").write_text(json.dumps({"status": "PASS"}), encoding="utf-8")
        (rdir / "btvn_metrics.json").write_text(
            json.dumps({
                "case_id": cid,
                "seed": 20,
                "n_created": max(60, n_conf),
                "n_confirmed": n_conf,
                "n_certified_60s": n_conf - 5,
                "certified_per_60s": float(n_conf),
                "p_q_120s": 0.80,
                "duration_deltas": [[15.0, True], [25.0, True]],
                "avg_hops_to_auth": h_to,
                "avg_hops_back": h_back,
                "avg_roundtrip_hops": h_rt,
                "mac_stats_available": True,
                "mac_unicast_tx_frames": 250,
                "mac_unicast_tx_retries": 9,
                "mac_total_drops": 2,
                "net_packets_total": 400,
                "net_total_drops": 1,
                "dtn_exchanges_failed": 3,
                "capacity_drops_total": 2,
                "dtn_bundle_ttl_or_dup_drops": 1,
                "suppressed_bundles": 0,
            }),
            encoding="utf-8",
        )

    out = update_c2_slides(
        suite_root=suite_root,
        figures_dir=tmp_path / "figs",
        slides_dir=slides_dir,
        wifi_mode="ax5",
        allow_partial=True,
    )
    assert out["suite_cases"] == 4
    assert out["campaign_t_cases"] == 3
    updated = c2_copy.read_text(encoding="utf-8")
    assert r"\texttt{ax5} ($5$\,GHz Ch\,36, $20$\,MHz, $86.0$\,Mb/s HE-SU)" in updated
    assert r"Medium Mob.\ ($3\text{--}5$\,m/s)" in updated
    assert r"\textbf{Peak Certified Throughput:} Per-payment $\leq60$\,s: \textbf{80.0}" in updated
    assert r"by run end: \textbf{85.0}" in updated
    assert r"\textbf{Round-Trip Path Cost:} Mean total hops" in updated
    assert "1.50+1.20" in updated and "2.40+2.30" in updated
    # Confirm keybox brace balance on each updated note block
    for marker in ("C2_L7_NOTE", "C2_L8_NOTE"):
        seg = updated.split(f"% {marker}_BEGIN")[1].split(f"% {marker}_END")[0]
        assert seg.count("{") - seg.count("}") == -1
