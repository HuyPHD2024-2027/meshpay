from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

from dtn.bundle import Bundle
from dtn.store import BundleStore
from examples import meshpay_benchmark as benchmark
from experiments.run_btvn_liveness_suite import (
    DEFAULT_BASELINE,
    SPEC_LOOKUP,
    build_benchmark_config,
    build_campaign_specs,
    load_baseline_config,
    prepare_staged_byzantine_plan,
    select_relays_from_control,
    write_byzantine_plan_file,
)
from meshpay.benchmark.run_artifacts import reserve_run
from meshpay.benchmark.scenarios import station_params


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
    assert campaigns == {"M", "C", "B", "X", "S"}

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
    root = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, str(root / "experiments/run_btvn_liveness_suite.py"),
         "--dry-run", "--campaign", "all", "--seeds", "20"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert set(payload["campaigns"]) == {"M", "C", "B", "X", "S"}
    assert payload["total_runs"] == len(build_campaign_specs())


def test_staged_byzantine_plan_allows_fresh_reserve_run(tmp_path):
    root = Path(__file__).resolve().parents[1]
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
    from dtn.tracing import EventWriter, TraceContext
    from scripts.plot_btvn_liveness_line_figures import extract_weight_curve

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
    from meshpay.benchmark import scenarios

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

    sta1 = type("FakeNode", (), {"name": "sta1", "wintfs": {0: type("I", (), {"name": "sta1-wlan0", "txpower": 22})()}})()
    auth1 = type("FakeNode", (), {"name": "auth1", "wintfs": {0: type("I", (), {"name": "auth1-wlan0", "txpower": 22})()}})()

    monkeypatch.setattr(scenarios, "Mininet_wifi", FakeNet)
    monkeypatch.setattr(scenarios, "create_meshpay_nodes", lambda *args: ([sta1], [auth1]))
    monkeypatch.setattr(scenarios, "configure_mobility", lambda *args: calls.append(("mobility", {})))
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
    assert [c[0] for c in calls[-2:]] == ["build", "calibrate"]
    assert calls[-1][1] == (["sta1", "auth1"], {"wifi_mode": "ax5", "channel": 36, "bw_mhz": 20})


def test_btvn_suite_dry_run_defaults_to_ax5_and_supports_legacy_g():
    root = Path(__file__).resolve().parents[1]
    proc_ax5 = subprocess.run(
        [sys.executable, str(root / "experiments/run_btvn_liveness_suite.py"),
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
        [sys.executable, str(root / "experiments/run_btvn_liveness_suite.py"),
         "--dry-run", "--campaign", "M", "--seeds", "20", "--wifi-mode", "g"],
        cwd=root, capture_output=True, text=True, check=True,
    )
    payload_g = json.loads(proc_g.stdout)
    assert payload_g["wifi_mode"] == "g"
    assert payload_g["channel"] == 5
    assert payload_g["output_root"].endswith("results/btvn_suite")
    assert "--wifi-mode g --channel 5 --bw-mhz 20" in payload_g["runs"][0]["command"]


def test_apply_wifi6_station_calibration_uses_active_wintf_name(monkeypatch):
    import meshpay.benchmark.wifi6_emulation as w6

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
    assert "dev sta1-mp0 set bitrates legacy-5 54 ht-mcs-5 7" in iw_cmds[0]
    assert "dev auth1-wlan0 set bitrates legacy-5 54 ht-mcs-5 7" in iw_cmds[1]
