from __future__ import annotations
from meshpay.paths import ROOT

import inspect
import json
import math
from pathlib import Path
import threading
import time

import pytest

from meshpay.models.radio.legacy import (
    WiFi6Params,
    bianchi_collision_prob,
    build_reference_messages,
    exchange_time_us,
    he_su_ndbps,
    he_su_phy_rate_mbps,
    predict_summary_vector_bytes,
    psdu_breakdown,
    txop_time_us,
)
from meshpay.dtn.bundle import Bundle
from meshpay.dtn.routing.epidemic import EpidemicRouter
from meshpay.dtn.router import _decode_message, _encode_message
from mn_wifi.devices import CustomRange


def test_unified_wire_encoding_is_deterministic_and_backward_compatible(monkeypatch):
    monkeypatch.setenv("MESHPAY_WIRE_ENCODING", "compact_json")
    refs = build_reference_messages(summary_k=10, wire_encoding="compact_json")
    assert refs["wire_bytes"]["summary_vector"] == predict_summary_vector_bytes(10)
    assert refs["wire_bytes"]["transfer_order"] == 500
    assert refs["wire_bytes"]["signed_transfer_order"] == 525
    assert refs["wire_bytes"]["confirmation_order"] == 1754

    # Large summary vector stays single-line compact JSON (no zlib switching)
    large_sv = {
        "type": "summary",
        "node": "sta1",
        "epoch": "0" * 32,
        "ids": [f"{i:024x}" for i in range(100)],
        "store_count": 100,
        "summary_complete": True,
        "routing": {},
    }
    encoded = _encode_message(large_sv)
    assert encoded.startswith("{") and encoded.endswith("\n")
    assert len(encoded.encode("utf-8")) == predict_summary_vector_bytes(100)
    assert _decode_message(encoded) == large_sv

    # Legacy zlib+base64 wire lines remain readable by _decode_message
    legacy_line = _encode_message(large_sv, wire_encoding="legacy")
    assert not legacy_line.startswith("{")
    assert _decode_message(legacy_line) == large_sv


def test_ieee80211ax_airtime_and_txop_equations():
    p20 = WiFi6Params(band="5ghz", bw_mhz=20, mcs=7, nss=1)
    p40 = WiFi6Params(band="5ghz", bw_mhz=40, mcs=7, nss=1)
    assert he_su_ndbps(20, 7, 1) == 1170
    assert he_su_ndbps(40, 7, 1) == 2340
    assert round(he_su_phy_rate_mbps(20, 7, 1), 2) == 86.03
    assert round(he_su_phy_rate_mbps(40, 7, 1), 2) == 172.06
    assert round(p20.fixed_txop_overhead_us, 1) == 201.5

    refs = build_reference_messages(summary_k=10, wire_encoding="compact_json")
    wb = refs["wire_bytes"]

    assert psdu_breakdown(wb["summary_vector"], p20) == (1, 502, 4)
    assert round(txop_time_us(wb["summary_vector"], p20), 1) == 255.9
    assert round(txop_time_us(wb["transfer_order"], p20), 1) == 269.5
    assert round(txop_time_us(wb["confirmation_order"], p20), 1) == 391.9
    assert round(txop_time_us(wb["mixed_batch"], p20), 1) == 473.5

    full_20_ms = exchange_time_us(
        wb["summary_vector"],
        wb["sv_b_plus_empty_batch"],
        wb["mixed_batch"],
        wb["exchange_ack"],
        p20,
        new_tcp=False,
        n_tcp_acks=2,
    ) / 1000.0
    full_40_ms = exchange_time_us(
        wb["summary_vector"],
        wb["sv_b_plus_empty_batch"],
        wb["mixed_batch"],
        wb["exchange_ack"],
        p40,
        new_tcp=False,
        n_tcp_acks=2,
    ) / 1000.0
    assert round(full_20_ms, 3) == 1.644
    assert round(full_40_ms, 3) == 1.440

    piggy_20_ms = exchange_time_us(
        wb["summary_vector"],
        wb["sv_b_plus_empty_batch"],
        wb["mixed_batch"],
        wb["exchange_ack"],
        p20,
    ) / 1000.0
    piggy_40_ms = exchange_time_us(
        wb["summary_vector"],
        wb["sv_b_plus_empty_batch"],
        wb["mixed_batch"],
        wb["exchange_ack"],
        p40,
    ) / 1000.0
    assert round(piggy_20_ms, 3) == 1.214
    assert round(piggy_40_ms, 3) == 1.010


def test_bianchi_collision_probability_increases_with_contenders():
    probs = [bianchi_collision_prob(n)[1] for n in (1, 2, 3, 8, 28)]
    assert probs[0] == 0.0
    assert all(probs[i] < probs[i + 1] for i in range(len(probs) - 1))
    p20 = WiFi6Params(band="5ghz", bw_mhz=20, mcs=7, nss=1)
    assert txop_time_us(500, p20, p_coll=probs[2]) > txop_time_us(500, p20, p_coll=0.0)


def test_custom_range_supports_wifi6_modes():
    for mode in ("ax2", "ax5", "ax"):
        intf = type("DummyIntf", (), {"mode": mode})()
        assert CustomRange(intf).range > 0


def test_live_loopback_exchange_matches_wire_bytes_and_records_phase_timings(tmp_path, monkeypatch):
    monkeypatch.setenv("MESHPAY_WIRE_ENCODING", "compact_json")
    from meshpay.experiments.radio.legacy import _free_tcp_port, _wait_tcp_ready

    p1, p2 = _free_tcp_port(), _free_tcp_port()
    r1 = EpidemicRouter("sta1", tmp_path / "sta1", exchange_port=p1, discovery_interval=60.0)
    r2 = EpidemicRouter("sta2", tmp_path / "sta2", exchange_port=p2, discovery_interval=60.0)
    r1.store.max_events = 256
    r2.store.max_events = 256
    t1 = threading.Thread(target=r1.tcp_server, daemon=True)
    t2 = threading.Thread(target=r2.tcp_server, daemon=True)
    t1.start()
    t2.start()
    try:
        _wait_tcp_ready("127.0.0.1", p1)
        _wait_tcp_ready("127.0.0.1", p2)

        refs = build_reference_messages(summary_k=10, wire_encoding="compact_json")
        for i in range(7):
            shared = Bundle.create("sta1", "sta3", {"seq": i}, ttl=120.0)
            shared.bundle_id = f"{i:024x}"
            r1.store.save(shared)
            r2.store.save(shared)
        for key in ("transfer_order", "signed_transfer_order", "confirmation_order"):
            r1.store.save(refs["bundles"][key])

        r1.exchange_with_peer("sta2", "127.0.0.1", p2, force=True)
        ev = next(e for e in reversed(r1.store.events) if e.get("event") == "exchange")
        # Production receipt-history protocol: the STO already has sta1 as
        # its destination, so it must not be forwarded. The responder sends
        # its seven shared bundles on a fresh contact; receipts acknowledge
        # their actual retention. Do not compare this exchange with v1 sizes.
        assert ev["sent"] == 2
        assert ev["wire_encoding"] == "compact_json"
        assert r2.store.has(refs["bundles"]["transfer_order"].bundle_id)
        assert r2.store.has(refs["bundles"]["confirmation_order"].bundle_id)
        assert not r2.store.has(refs["bundles"]["signed_transfer_order"].bundle_id)
        receipt = {"epoch": r1._router_epoch, "inventory_version": 0}
        summary = {
            "type": "summary", "node": "sta1", **receipt,
            "inventory_mode": "receipt_history_v1", "ids": [],
            "store_count": 10, "summary_complete": False, "routing": {},
        }
        outgoing = {
            "type": "bundle_batch",
            "bundles": [refs["bundles"][key].to_dict() for key in
                        ("transfer_order", "confirmation_order")],
            "ack_ids": [f"{i:024x}" for i in range(7)],
            "ack_inventory": receipt,
        }
        expected_bytes = sum(len(_encode_message(msg).encode("utf-8"))
                             for msg in (summary, outgoing))
        assert ev["sent_bytes"] == expected_bytes
        assert math.isfinite(ev["exchange_duration_ms"]) and ev["exchange_duration_ms"] > 0
        assert set(ev["phase_timings_ms"]) == {
            "connect_ms", "sv_send_ms", "sv_recv_ms", "batch_recv_ms", "batch_send_ms", "ack_recv_ms",
        }
    finally:
        r1.running = False
        r2.running = False
        t1.join(timeout=1.5)
        t2.join(timeout=1.5)


def test_wmediumd_per_prefix_resolves_signal_tables():
    from meshpay.network.wifi6.emulator import create_wifi6_network
    from mn_wifi.wmediumdConnector import WStarter
    from meshpay.experiments.radio.legacy import _render_mininet_worker_script

    data_dir = Path(ROOT) / "mn_wifi" / "data"
    assert (data_dir / "signal_table_ieee80211ax").is_file()
    assert (data_dir / "signal_table_ieee80211n_gi20").is_file()

    wstarter_src = inspect.getsource(WStarter.initialize)
    net_src = inspect.getsource(create_wifi6_network)
    assert "signal_table_ieee80211ax" not in wstarter_src
    assert "signal_table_ieee80211ax" not in net_src
    assert "signal_table_ieee80211" in wstarter_src
    assert "signal_table_ieee80211" in net_src

    worker_src = _render_mininet_worker_script(Path("/tmp/wifi6_worker_syntax"))
    compile(worker_src, "mn_exchange_worker.py", "exec")


def test_update_slides_table_formats_loopback_and_mininet(tmp_path):
    from meshpay.experiments.radio.legacy import run_loopback_calibration, update_slides_table

    tex = tmp_path / "slides.tex"
    tex.write_text(
        "Header\n% WIFI6_TABLE_BEGIN\nplaceholder\n% WIFI6_TABLE_END\nFooter\n",
        encoding="utf-8",
    )

    lb = run_loopback_calibration(trials=2, summary_k=10)
    assert all(c["wire_byte_error"] == 0 for c in lb["cases"].values())

    update_slides_table(tex, lb)
    lb_out = tex.read_text(encoding="utf-8")
    assert "$1{,}754$\\,B" in lb_out
    assert "$2{,}720$\\,B" in lb_out
    assert "0\\,B err" in lb_out
    assert "$4$ TXOPs" in lb_out
    assert "1.214\\,\\text{ms}" in lb_out
    assert "1.010\\,\\text{ms}" in lb_out

    synthetic_mn = {
        "mode": "mininet",
        "loopback": lb,
        "mininet_2node": {
            "measured": {
                "summary_vector": {"durations_ms": [1.45, 1.55]},
                "transfer_order": {"durations_ms": [1.12, 1.18]},
                "signed_transfer_order": {"durations_ms": [1.28, 1.32]},
                "confirmation_order": {"durations_ms": [1.62, 1.70]},
                "mixed_batch": {"durations_ms": [1.90, 1.96]},
                "full_exchange": {"durations_ms": [2.58, 2.64]},
            }
        },
        "mininet_3node": {"measured": {"full_exchange": {"durations_ms": [3.40, 3.60]}}},
    }
    update_slides_table(tex, synthetic_mn)
    mn_out = tex.read_text(encoding="utf-8")
    assert "$1.50$\\,ms (LB " in mn_out
    assert "$1.15$/$1.30$\\,ms (0\\,B)" in mn_out
    assert "$1{,}754$\\,B" in mn_out
    assert "\\mathbf{2.61\\,\\text{ms}}" in mn_out
    assert mn_out.startswith("Header\n% WIFI6_TABLE_BEGIN\n")
    assert mn_out.endswith("% WIFI6_TABLE_END\nFooter\n")


def test_hostapd_option_probe_and_config_fallback(monkeypatch):
    from types import SimpleNamespace
    import mn_wifi.link as link_mod

    link_mod.hostapd_supports_option.cache_clear()
    assert link_mod.hostapd_supports_option("ieee80211n") is True
    assert link_mod.hostapd_supports_option("nonexistent_option_xyz") is False

    dummy_intf = SimpleNamespace(
        name="sta2-wlan0",
        node=SimpleNamespace(name="sta2", params={}),
        ssid="meshpayWiFi6",
        mode="ax5",
        channel="36",
        country_code="US",
        ht_capab="",
        vht_capab="",
        macaddr_acl=0,
        ignore_broadcast_ssid=0,
        beacon_int=0,
        client_isolation=0,
        authmode=None,
        ieee80211w=None,
        mld_ap=None,
        encrypt=None,
        wps_state=None,
        ieee80211r=None,
    )
    hc = object.__new__(link_mod.HostapdConfig)

    monkeypatch.setattr(link_mod, "hostapd_supports_option", lambda opt: opt == "ieee80211n")
    cfg_fallback = hc.setHostapdConfig(dummy_intf)
    assert "ieee80211n=1" in cfg_fallback
    assert "ieee80211ax=1" not in cfg_fallback
    assert "ieee80211ac=1" not in cfg_fallback

    monkeypatch.setattr(link_mod, "hostapd_supports_option", lambda opt: True)
    cfg_native = hc.setHostapdConfig(dummy_intf)
    assert "ieee80211n=1" in cfg_native
    assert "ieee80211ac=1" in cfg_native
    assert "ieee80211ax=1" in cfg_native


def test_update_slides_dual_tables_loopback_and_mininet(tmp_path):
    from meshpay.experiments.radio.legacy import run_loopback_calibration, update_slides_table

    tex = tmp_path / "dual_slides.tex"
    tex.write_text(
        "Top\n% WIFI6_EMUL_TABLE_BEGIN\nold1\n% WIFI6_EMUL_TABLE_END\n"
        "Mid\n% WIFI6_COMPARE_TABLE_BEGIN\nold2\n% WIFI6_COMPARE_TABLE_END\nEnd\n",
        encoding="utf-8",
    )

    lb = run_loopback_calibration(trials=2, summary_k=10)
    assert lb["model_3node_full_20mhz_us"] == 1561.5
    assert lb["model_3node_full_40mhz_us"] == 1313.3
    assert lb["cases"]["summary_vector"]["model_full_exchange_20mhz_us"] == 955.6

    update_slides_table(tex, lb)
    lb_out = tex.read_text(encoding="utf-8")
    assert "$1{,}931$\\,B" in lb_out
    assert "$3{,}128$\\,B" in lb_out
    assert r"\textit{pending sudo}" in lb_out
    assert "$0.96$\\,ms" in lb_out
    assert "$1.21$\\,ms" in lb_out
    assert "$1.56$\\,ms" in lb_out
    assert r"\textit{pending}" in lb_out

    synthetic_mn = {
        "mode": "mininet",
        "loopback": lb,
        "mininet_2node": {
            "measured": {
                "summary_vector": {"durations_ms": [2.25, 2.35], "p95_ms": 2.35},
                "transfer_order": {"durations_ms": [1.80, 1.90]},
                "signed_transfer_order": {"durations_ms": [1.95, 2.05]},
                "confirmation_order": {"durations_ms": [2.40, 2.60]},
                "mixed_batch": {"durations_ms": [2.20, 2.40]},
                "full_exchange": {"durations_ms": [2.58, 2.64]},
            }
        },
        "mininet_3node": {
            "empirical_p_coll": 0.145,
            "measured": {
                "summary_vector": {"durations_ms": [2.70, 2.80]},
                "transfer_order": {"durations_ms": [2.10, 2.20]},
                "signed_transfer_order": {"durations_ms": [2.30, 2.40]},
                "confirmation_order": {"durations_ms": [2.90, 3.10]},
                "mixed_batch": {"durations_ms": [2.80, 3.00]},
                "full_exchange": {"durations_ms": [3.40, 3.60]},
            },
        },
    }
    update_slides_table(tex, synthetic_mn)
    mn_out = tex.read_text(encoding="utf-8")
    assert r"\texttt{TransferOrder} & $677$\,B" in mn_out
    assert r"\texttt{SignedTransferOrder} & $702$\,B" in mn_out
    assert "$2.30$\\,ms" in mn_out
    assert "$1.85$\\,ms" in mn_out
    summary_row = next(line for line in mn_out.splitlines() if line.startswith("    Summary Vector ($k=10$)"))
    assert "$2.35$\\,ms" not in summary_row
    assert "$p_c=0.145$" not in mn_out
    assert r"\mathbf{2.61\,\text{ms}}" in mn_out
    assert r"\mathbf{3.50\,\text{ms}}" in mn_out
    assert r"\%$)" in mn_out
    assert mn_out.startswith("Top\n% WIFI6_EMUL_TABLE_BEGIN\n")
    assert mn_out.endswith("% WIFI6_COMPARE_TABLE_END\nEnd\n")


def test_update_slides_resolves_input_files(tmp_path):
    from meshpay.experiments.radio.legacy import run_loopback_calibration, update_slides_table

    main_tex = tmp_path / "main.tex"
    bg_tex = tmp_path / "background.tex"
    main_tex.write_text("\\begin{document}\n\\input{background}\n\\end{document}\n", encoding="utf-8")
    bg_tex.write_text(
        "Emul\n% WIFI6_EMUL_TABLE_BEGIN\nx\n% WIFI6_EMUL_TABLE_END\n"
        "Cmp\n% WIFI6_COMPARE_TABLE_BEGIN\ny\n% WIFI6_COMPARE_TABLE_END\n",
        encoding="utf-8",
    )

    lb = run_loopback_calibration(trials=2, summary_k=10)
    update_slides_table(main_tex, lb)
    bg_out = bg_tex.read_text(encoding="utf-8")
    assert "$3{,}128$\\,B" in bg_out
    assert "$1.21$\\,ms" in bg_out
    assert "$1.56$\\,ms" in bg_out
    assert "\\input{background}" in main_tex.read_text(encoding="utf-8")


def test_update_slides_radio_only_deck(tmp_path):
    from meshpay.experiments.radio.legacy import run_loopback_calibration, update_slides_table

    main_tex = tmp_path / "main.tex"
    background_tex = tmp_path / "background.tex"
    main_tex.write_text("\\begin{document}\n\\input{background}\n\\end{document}\n")
    background_tex.write_text(
        "% WIFI6_PARAM_TABLE_BEGIN\nold params\n% WIFI6_PARAM_TABLE_END\n"
        "% WIFI6_CHANNEL_BOX_BEGIN\nold channel\n% WIFI6_CHANNEL_BOX_END\n"
    )
    update_slides_table(main_tex, run_loopback_calibration(trials=2, summary_k=10))
    updated = background_tex.read_text()
    assert "old params" not in updated
    assert "old channel" not in updated
    assert "Loopback" not in updated
    assert "% WIFI6_EMUL_TABLE_BEGIN" not in updated


def test_hostapd_configure_sets_mac_before_starting_hostapd_and_skips_matching_mac():
    from types import SimpleNamespace
    import mn_wifi.link as link_mod

    def _run_configure(cur_mac: str, target_mac: str) -> list[str]:
        calls: list[str] = []

        class DummyIntf:
            def __init__(self) -> None:
                self.name = "sta2-wlan0"
                self.mac = target_mac
                self.node = SimpleNamespace(params={}, wintfs={})
                self.mode = "ax5"
                self.channel = "36"
                self.freq = None

            def getMAC(self) -> str:
                return cur_mac

            def setMAC(self, mac: str) -> None:
                calls.append(f"setMAC:{mac}")

            def set_tc_ap(self) -> None:
                calls.append("set_tc_ap")

        hc = object.__new__(link_mod.HostapdConfig)
        hc.setConfig = lambda _intf: "interface=sta2-wlan0"
        hc.ap_config_file = lambda _cmd, _intf: calls.append("ap_config_file")
        hc.configure(DummyIntf())
        return calls

    calls_same = _run_configure("02:00:00:00:01:00", "02:00:00:00:01:00")
    assert calls_same == ["ap_config_file", "set_tc_ap"]

    calls_diff = _run_configure("02:00:00:00:01:00", "02:00:00:00:02:00")
    assert calls_diff == ["setMAC:02:00:00:00:02:00", "ap_config_file", "set_tc_ap"]


def test_wifi6_emulation_avoids_hwsim_mac_collision_and_uses_targeted_freq_connect(monkeypatch):
    import meshpay.network.wifi6.emulator as w6

    src = inspect.getsource(w6.create_wifi6_network)
    assert "02:00:00:00:" not in src
    assert "channel=cfg.channel" in src
    assert "autoAssociation=(cfg.topology != \"softap_p2p\")" in src
    assert w6._target_freq_mhz("ax5", 36) == 5180

    bssid = w6._extract_iw_addr("Interface sta2-wlan0\n\taddr 02:00:00:00:01:00\n\ttype AP")
    assert bssid == "02:00:00:00:01:00"

    now = [0.0]

    def fake_monotonic() -> float:
        return now[0]

    def fake_sleep(dt: float) -> None:
        now[0] += dt

    monkeypatch.setattr(w6.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(w6.time, "sleep", fake_sleep)

    sta1_cmds: list[str] = []

    class FakeSta:
        def __init__(self, name: str) -> None:
            self.name = name

        def cmd(self, command: str) -> str:
            if self.name == "sta2":
                return "12345" if "pgrep" in command else "Interface sta2-wlan0\n\taddr 02:00:00:00:01:00\n\ttype AP"
            sta1_cmds.append(command)
            if "iw dev sta1-wlan0 link" in command:
                return "Connected to 02:00:00:00:01:00" if now[0] >= 0.2 else "Not connected."
            if "ping -c 1" in command:
                return "0"
            return ""

    cfg = w6.WiFi6EmulationConfig(wifi_mode="ax5", channel=36, n_nodes=2)
    w6.wait_wifi6_ready(None, [FakeSta("sta1"), FakeSta("sta2")], cfg, timeout_s=3.0)

    assert "ip link set sta1-wlan0 up" in sta1_cmds
    assert any("iw dev sta1-wlan0 disconnect" in cmd for cmd in sta1_cmds)
    assert any("iw dev sta1-wlan0 scan freq 5180" in cmd for cmd in sta1_cmds)
    assert any("iw dev sta1-wlan0 connect meshpayWiFi6 5180 02:00:00:00:01:00" in cmd for cmd in sta1_cmds)


def test_tc_calibration_defaults_to_rate_only_without_netem_delay():
    from types import SimpleNamespace
    from meshpay.network.wifi6.emulator import apply_wifi6_tc_calibration

    cmds: list[str] = []
    node = SimpleNamespace(name="sta1", cmd=lambda c: cmds.append(c) or "")
    p20 = WiFi6Params(band="5ghz", bw_mhz=20, mcs=7, nss=1)

    apply_wifi6_tc_calibration(node, p20)
    assert len(cmds) == 1
    assert "tbf rate 86.03mbit" in cmds[0]
    assert "netem delay" not in cmds[0]

    apply_wifi6_tc_calibration(node, p20, include_netem_delay=True)
    assert "netem delay 0.101ms" in cmds[1]


def test_pin_wifi6_bitrates_uses_5ghz_mcs7_with_fallback(monkeypatch):
    from types import SimpleNamespace
    import meshpay.network.wifi6.emulator as w6

    monkeypatch.setattr(w6, "hostapd_supports_80211ax", lambda: False)
    calls: dict[str, list[str]] = {"sta1": [], "sta2": []}

    class DummyNode:
        def __init__(self, name: str) -> None:
            self.name = name

        def cmd(self, command: str) -> str:
            calls[self.name].append(command)
            if self.name == "sta2" and "legacy-5 54 ht-mcs-5 7" in command:
                return "234\n"
            return "0\n"

    cfg = w6.WiFi6EmulationConfig(wifi_mode="ax5", channel=36, mcs=7, n_nodes=2)
    w6.pin_wifi6_bitrates([DummyNode("sta1"), DummyNode("sta2")], cfg)

    assert len(calls["sta1"]) == 1
    assert "iw dev sta1-wlan0 set bitrates legacy-5 54 ht-mcs-5 7" in calls["sta1"][0]
    assert len(calls["sta2"]) == 2
    assert "iw dev sta2-wlan0 set bitrates legacy-5 54 ht-mcs-5 7" in calls["sta2"][0]
    assert "iw dev sta2-wlan0 set bitrates ht-mcs-5 7" in calls["sta2"][1]


def test_serialized_exchange_time_scales_with_concurrent_clients():
    from meshpay.models.radio.legacy import serialized_exchange_time_us

    p20 = WiFi6Params(band="5ghz", bw_mhz=20, mcs=7, nss=1)
    refs = build_reference_messages(summary_k=10, wire_encoding="compact_json")
    wb = refs["wire_bytes"]

    base = exchange_time_us(
        wb["summary_vector"],
        wb["sv_b_plus_empty_batch"],
        wb["mixed_batch"],
        wb["exchange_ack"],
        p20,
    )
    one_client = serialized_exchange_time_us(
        wb["summary_vector"],
        wb["sv_b_plus_empty_batch"],
        wb["mixed_batch"],
        wb["exchange_ack"],
        p20,
        n_concurrent_clients=1,
    )
    two_clients = serialized_exchange_time_us(
        wb["summary_vector"],
        wb["sv_b_plus_empty_batch"],
        wb["mixed_batch"],
        wb["exchange_ack"],
        p20,
        n_concurrent_clients=2,
    )
    assert one_client == pytest.approx(base)
    assert two_clients == pytest.approx(1.5 * base)


def test_dtn_router_enables_tcp_nodelay_on_exchange_sockets():
    from meshpay.dtn.router import DTNRouter

    helper_src = inspect.getsource(DTNRouter._enable_tcp_nodelay)
    peer_src = inspect.getsource(DTNRouter._peer_session)
    srv_src = inspect.getsource(DTNRouter._handle_incoming_exchange)
    assert "TCP_NODELAY" in helper_src
    assert "_enable_tcp_nodelay" in peer_src
    assert "_enable_tcp_nodelay" in srv_src

    class NoSockOptConn:
        pass

    # Test doubles without setsockopt must be tolerated cleanly.
    DTNRouter._enable_tcp_nodelay(NoSockOptConn())


def test_worker_two_phase_synchronized_barrier_and_two_process_loopback():
    from meshpay.experiments.radio.legacy import (
        _format_compare_table_rows,
        _render_mininet_worker_script,
        run_loopback_calibration,
    )

    worker_src = _render_mininet_worker_script(Path("/tmp/wifi6_sync_test"))
    compile(worker_src, "mn_exchange_worker.py", "exec")
    assert "ready_" in worker_src
    assert "_atomic_write" in worker_src
    assert "_wait_until_monotonic" in worker_src
    assert '"received_bytes"' in worker_src

    lb = run_loopback_calibration(trials=2, summary_k=10)
    assert lb["n_tcp_acks"] == 0
    assert lb["loopback_harness"] == "two_process_persistent_tcp"
    assert lb["wire_profile"] == "historical_summary_vector_fixture_v1"
    assert len(lb["cases"]) == 6
    for case in lb["cases"].values():
        assert case["wire_byte_error"] == 0
        assert len(case["observed_received_bytes"]) > 0
        assert isinstance(case["phase_medians_ms"], dict)

    # Legacy JSON without n_tcp_acks=0 must still recompute 4-TXOP airtimes
    legacy_lb = json.loads(json.dumps(lb))
    legacy_lb.pop("n_tcp_acks", None)
    legacy_lb["model_3node_full_20mhz_us"] = 2127.1
    legacy_lb["cases"]["summary_vector"]["model_full_exchange_20mhz_us"] = 1385.8
    legacy_lb["cases"]["full_exchange"]["model_full_exchange_20mhz_us"] = 1644.2

    rows = "\n".join(_format_compare_table_rows(legacy_lb))
    assert "$0.96$\\,ms" in rows
    assert "$1.21$\\,ms" in rows
    assert "$1.56$\\,ms" in rows
    # Stale cached airtimes must not appear in the Model T_air column
    assert "($k=10$) & $1.39$\\,ms" not in rows
    assert "$p_c=0$) & $1.64$\\,ms" not in rows
    assert "Bianchi) & $2.13$\\,ms" not in rows


def test_wmediumd_wifi6_env_sets_and_restores(monkeypatch):
    import os
    import meshpay.network.wifi6.emulator as w6

    monkeypatch.setenv("WMEDIUMD_WIFI6_AX5", "0")
    monkeypatch.setenv("WMEDIUMD_WIFI6_BW_MHZ", "40")
    monkeypatch.delenv("WMEDIUMD_WIFI6_MCS", raising=False)
    monkeypatch.delenv("WMEDIUMD_SPATIAL_REUSE", raising=False)
    monkeypatch.delenv("WMEDIUMD_SPATIAL_REUSE_CCA_DBM", raising=False)

    with w6.wmediumd_wifi6_env("ax5", bw_mhz=20, mcs=7):
        assert os.environ["WMEDIUMD_WIFI6_AX5"] == "1"
        assert os.environ["WMEDIUMD_WIFI6_BW_MHZ"] == "20"
        assert os.environ["WMEDIUMD_WIFI6_MCS"] == "7"
        assert os.environ["WMEDIUMD_SPATIAL_REUSE"] == "1"
        assert "WMEDIUMD_SPATIAL_REUSE_CCA_DBM" not in os.environ

    assert os.environ["WMEDIUMD_WIFI6_AX5"] == "0"
    assert os.environ["WMEDIUMD_WIFI6_BW_MHZ"] == "40"
    assert "WMEDIUMD_WIFI6_MCS" not in os.environ
    assert "WMEDIUMD_SPATIAL_REUSE" not in os.environ

    with w6.wmediumd_wifi6_env("ax5", bw_mhz=20, mcs=7, spatial_reuse=True, spatial_reuse_cca_dbm=-82):
        assert os.environ["WMEDIUMD_SPATIAL_REUSE"] == "1"
        assert os.environ["WMEDIUMD_SPATIAL_REUSE_CCA_DBM"] == "-82"
        with w6.wmediumd_wifi6_env("ax5", bw_mhz=20, mcs=7, spatial_reuse=False):
            assert "WMEDIUMD_SPATIAL_REUSE" not in os.environ
            assert "WMEDIUMD_SPATIAL_REUSE_CCA_DBM" not in os.environ
        with w6.wmediumd_wifi6_env("g"):
            assert "WMEDIUMD_WIFI6_AX5" not in os.environ
            assert "WMEDIUMD_WIFI6_BW_MHZ" not in os.environ
            assert "WMEDIUMD_WIFI6_MCS" not in os.environ
            assert "WMEDIUMD_SPATIAL_REUSE" not in os.environ
        assert os.environ["WMEDIUMD_WIFI6_AX5"] == "1"
        assert os.environ["WMEDIUMD_SPATIAL_REUSE"] == "1"
        assert os.environ["WMEDIUMD_SPATIAL_REUSE_CCA_DBM"] == "-82"

    assert os.environ["WMEDIUMD_WIFI6_AX5"] == "0"
    assert "WMEDIUMD_SPATIAL_REUSE" not in os.environ
    assert "WMEDIUMD_SPATIAL_REUSE_CCA_DBM" not in os.environ


def test_wifi6_emulator_patch_and_installer_present():
    import os
    import subprocess

    repo_root = Path(ROOT)
    patch_file = repo_root / "meshpay/network/wifi6/native/patches/wmediumd_wifi6_ax5.patch"
    installer = repo_root / "scripts/install_wifi6_emulator_stack.sh"

    assert patch_file.is_file()
    patch_text = patch_file.read_text(encoding="utf-8")
    for token in (
        "WMEDIUMD_WIFI6_AX5",
        "WMEDIUMD_SPATIAL_REUSE",
        "WMEDIUMD_SPATIAL_REUSE_CCA_DBM",
        "WMEDIUMD_TRACE_FILE",
        "WMEDIUMD_STATS_FILE",
        "wifi6_he_su_ndbps",
        "wifi6_spatial_reuse",
        "stat_spatial_reuse_deferred_skip",
        "stat_hidden_terminal_overlaps",
        "txop_total_us",
        "(+wifi6-ax5+trace)",
    ):
        assert token in patch_text

    assert installer.is_file()
    assert os.access(installer, os.X_OK)
    installer_text = installer.read_text(encoding="utf-8")
    assert "CONFIG_IEEE80211AC" in installer_text
    assert "CONFIG_IEEE80211AX" in installer_text
    assert "--restore-orig" in installer_text

    proc = subprocess.run(["bash", "-n", str(installer)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_update_slides_table_updates_param_and_compare_blocks(tmp_path):
    from meshpay.experiments.radio.legacy import run_loopback_calibration, update_slides_table

    lb = run_loopback_calibration(trials=2, summary_k=10)
    tex = tmp_path / "full_slides.tex"
    tex.write_text(
        "\n".join(
            [
                "% WIFI6_PARAM_TABLE_BEGIN",
                "old_param",
                "% WIFI6_PARAM_TABLE_END",
                "% WIFI6_CHANNEL_BOX_BEGIN",
                "old_chan",
                "% WIFI6_CHANNEL_BOX_END",
                "% WIFI6_CONFIG_BANNER_BEGIN",
                "old_cfg",
                "% WIFI6_CONFIG_BANNER_END",
                "% WIFI6_EMUL_TABLE_BEGIN",
                "old_emul",
                "% WIFI6_EMUL_TABLE_END",
                "% WIFI6_COMPARE_TABLE_BEGIN",
                "old_cmp",
                "% WIFI6_COMPARE_TABLE_END",
                "% WIFI6_COMPARE_NOTE_BEGIN",
                "old_note",
                "% WIFI6_COMPARE_NOTE_END",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    def _mn_payload(native_ax: bool, wmd_ax5: bool) -> dict:
        return {
            "mode": "mininet",
            "loopback": lb,
            "mininet_2node": {
                "hostapd_native_80211ax": native_ax,
                "wmediumd_wifi6_ax5": wmd_ax5,
                "measured": {
                    "summary_vector": {"durations_ms": [1.18, 1.22]},
                    "transfer_order": {"durations_ms": [1.19, 1.23]},
                    "signed_transfer_order": {"durations_ms": [1.20, 1.24]},
                    "confirmation_order": {"durations_ms": [1.30, 1.36]},
                    "mixed_batch": {"durations_ms": [1.45, 1.55]},
                    "full_exchange": {"durations_ms": [1.50, 1.60]},
                },
            },
            "mininet_3node": {
                "empirical_p_coll": 0.004,
                "measured": {
                    "summary_vector": {"durations_ms": [1.40, 1.44]},
                    "transfer_order": {"durations_ms": [1.41, 1.45]},
                    "signed_transfer_order": {"durations_ms": [1.42, 1.46]},
                    "confirmation_order": {"durations_ms": [1.80, 1.90]},
                    "mixed_batch": {"durations_ms": [2.05, 2.15]},
                    "full_exchange": {"durations_ms": [2.20, 2.30]},
                },
            },
        }

    update_slides_table(tex, _mn_payload(False, False))
    fallback_out = tex.read_text(encoding="utf-8")
    assert "802.11n fallback" in fallback_out
    assert r"\mathbf{54.0\,\mu\text{s}}" in fallback_out
    assert r"\tc $86.0$\,Mb/s cap" not in fallback_out  # sanity: proper \texttt macro
    assert r"\texttt{tc} $86.0$\,Mb/s cap" in fallback_out
    assert r"\textbf{Explaining the Deltas:}" in fallback_out

    update_slides_table(tex, _mn_payload(True, True))
    native_out = tex.read_text(encoding="utf-8")
    assert r"\texttt{ieee80211ax=1} AP" in native_out
    assert r"$13.6\,\mu\text{s}$ (HE-SU)" in native_out
    assert r"$\mathbf{201.5\,\mu\text{s}}$ ($0\,\mu\text{s}$ $\Delta$)" in native_out
    assert r"\texttt{WMEDIUMD\_WIFI6\_AX5=1}" in native_out
    assert r"\texttt{hostapd} \texttt{ieee80211ax=1} + \texttt{wmediumd} HE-SU timing" in native_out
    assert r"\textbf{Model vs.\ Emulation Alignment:}" in native_out


def test_summarize_wmediumd_frame_trace_and_airtime_slide_update(tmp_path):
    from meshpay.experiments.radio.legacy import (
        _summarize_wmediumd_frame_trace,
        run_loopback_calibration,
        update_slides_table,
    )

    trace_path = tmp_path / "wmediumd_frames.jsonl"
    # Synthetic mixed_batch + full_exchange trace including 2-MPDU A-MPDU continuation + standalone TCP ACK
    frames = [
        # summary_vector window [100.000, 100.002]
        {"t_mono": 100.0001, "src_idx": 0, "dst_idx": 1, "freq": 5180, "data_len": 494, "psdu_bytes": 502, "send_time_us": 256, "txop_total_us": 256, "txop_syms": 4, "ampdu_cont": False, "acked": True},
        {"t_mono": 100.0004, "src_idx": 1, "dst_idx": 0, "freq": 5180, "data_len": 494, "psdu_bytes": 502, "send_time_us": 256, "txop_total_us": 256, "txop_syms": 4, "ampdu_cont": False, "acked": True},
        {"t_mono": 100.0007, "src_idx": 0, "dst_idx": 1, "freq": 5180, "data_len": 135, "psdu_bytes": 143, "send_time_us": 229, "txop_total_us": 229, "txop_syms": 2, "ampdu_cont": False, "acked": True},
        {"t_mono": 100.0010, "src_idx": 1, "dst_idx": 0, "freq": 5180, "data_len": 120, "psdu_bytes": 128, "send_time_us": 229, "txop_total_us": 229, "txop_syms": 2, "ampdu_cont": False, "acked": True},
        # full_exchange window [101.000, 101.003] with 2-MPDU A-MPDU batch + pure TCP ACK
        {"t_mono": 101.0001, "src_idx": 0, "dst_idx": 1, "freq": 5180, "data_len": 494, "psdu_bytes": 502, "send_time_us": 256, "txop_total_us": 256, "txop_syms": 4, "ampdu_cont": False, "acked": True},
        {"t_mono": 101.0004, "src_idx": 1, "dst_idx": 0, "freq": 5180, "data_len": 494, "psdu_bytes": 502, "send_time_us": 256, "txop_total_us": 256, "txop_syms": 4, "ampdu_cont": False, "acked": True},
        {"t_mono": 101.0007, "src_idx": 0, "dst_idx": 1, "freq": 5180, "data_len": 1534, "psdu_bytes": 1542, "send_time_us": 351, "txop_total_us": 351, "txop_syms": 11, "ampdu_cont": False, "acked": True},
        {"t_mono": 101.0008, "src_idx": 0, "dst_idx": 1, "freq": 5180, "data_len": 1358, "psdu_bytes": 1366, "send_time_us": 122, "txop_total_us": 473, "txop_syms": 20, "ampdu_cont": True, "acked": True},
        {"t_mono": 101.0012, "src_idx": 1, "dst_idx": 0, "freq": 5180, "data_len": 120, "psdu_bytes": 128, "send_time_us": 229, "txop_total_us": 229, "txop_syms": 2, "ampdu_cont": False, "acked": True},
        {"t_mono": 101.0015, "src_idx": 0, "dst_idx": 1, "freq": 5180, "data_len": 86, "psdu_bytes": 94, "send_time_us": 215, "txop_total_us": 215, "txop_syms": 1, "ampdu_cont": False, "acked": True},
    ]
    trace_path.write_text("\n".join(json.dumps(f) for f in frames) + "\n", encoding="utf-8")

    raw_client = {
        "summary_vector": {"trial_windows_mono": [[100.000, 100.002]]},
        "full_exchange": {"trial_windows_mono": [[101.000, 101.003]]},
    }
    rt = _summarize_wmediumd_frame_trace(trace_path, raw_client, init_idx=0, resp_idx=1)
    assert rt["summary_vector"]["target_txop_airtime_us_median"] == 256.0
    assert rt["summary_vector"]["target_txop_mpdus_median"] == 1
    assert rt["full_exchange"]["exchange_app_airtime_us_median"] == 1214.0
    assert rt["full_exchange"]["exchange_total_airtime_us_median"] == 1429.0
    assert rt["full_exchange"]["app_txop_count_median"] == 4
    assert rt["full_exchange"]["pure_tcp_ack_count_median"] == 1

    lb = run_loopback_calibration(trials=2, summary_k=10)
    tex = tmp_path / "airtime_slides.tex"
    tex.write_text(
        "% WIFI6_AIRTIME_TABLE_BEGIN\nold\n% WIFI6_AIRTIME_TABLE_END\n"
        "% WIFI6_AIRTIME_NOTE_BEGIN\nold_note\n% WIFI6_AIRTIME_NOTE_END\n",
        encoding="utf-8",
    )
    mn_payload = {
        "mode": "mininet",
        "loopback": lb,
        "mininet_2node": {
            "hostapd_native_80211ax": True,
            "wmediumd_wifi6_ax5": True,
            "measured": {
                "summary_vector": {"durations_ms": [1.3], "radio_trace": rt["summary_vector"]},
                "transfer_order": {"durations_ms": [1.3], "radio_trace": {"target_txop_airtime_us_median": 270.0, "target_txop_mpdus_median": 1, "target_txop_psdu_bytes_median": 594}},
                "signed_transfer_order": {"durations_ms": [1.3], "radio_trace": {"target_txop_airtime_us_median": 270.0, "target_txop_mpdus_median": 1, "target_txop_psdu_bytes_median": 619}},
                "confirmation_order": {"durations_ms": [1.4], "radio_trace": {"target_txop_airtime_us_median": 392.0, "target_txop_mpdus_median": 2, "target_txop_psdu_bytes_median": 1942}},
                "mixed_batch": {"durations_ms": [1.6], "radio_trace": {"target_txop_airtime_us_median": 473.0, "target_txop_mpdus_median": 2, "target_txop_psdu_bytes_median": 2908}},
                "full_exchange": {"durations_ms": [1.7], "radio_trace": rt["full_exchange"]},
            },
        },
        "mininet_3node": {
            "measured": {
                "full_exchange": {"durations_ms": [2.7], "radio_trace": {"exchange_app_airtime_us_median": 1560.0}},
            }
        },
    }
    update_slides_table(tex, mn_payload)
    out = tex.read_text(encoding="utf-8")
    assert "$256.0\\,\\mu\\text{s}$ (1 MPDU, 502\\,B)" in out
    assert "$473.0\\,\\mu\\text{s}$ (2 MPDUs, 2{,}908\\,B)" in out
    assert r"\mathbf{1.214\,\text{ms}}" in out
    assert r"\mathbf{1.429\,\text{ms}}" in out
    assert "Traced \\texttt{wmediumd} total medium airtime is $1.429$\\,ms vs.\\ $1.214$\\,ms formula" in out
    assert "$1.214$\\,ms app TXOPs" in out


def test_ensure_5ghz_regdomain_root_and_nonroot(monkeypatch):
    import types
    import meshpay.network.wifi6.emulator as w6

    calls = []
    monkeypatch.setattr(w6.os, "geteuid", lambda: 1000)
    assert w6.ensure_5ghz_regdomain("US") is False

    monkeypatch.setattr(w6.os, "geteuid", lambda: 0)
    monkeypatch.setattr(w6.time, "sleep", lambda _s: None)

    def _fake_run_set(cmd, **_kwargs):
        calls.append(cmd)
        if cmd == ["iw", "reg", "get"]:
            return types.SimpleNamespace(returncode=0, stdout="global\ncountry 00: DFS-UNSET\nphy#0\ncountry FR:\n")
        if cmd == ["iw", "reg", "set", "US"]:
            return types.SimpleNamespace(returncode=0, stdout="")
        raise AssertionError(f"unexpected cmd {cmd}")

    monkeypatch.setattr(w6.subprocess, "run", _fake_run_set)
    assert w6.ensure_5ghz_regdomain("US") is True
    assert calls == [["iw", "reg", "get"], ["iw", "reg", "set", "US"]]

    calls.clear()

    def _fake_run_already(cmd, **_kwargs):
        calls.append(cmd)
        return types.SimpleNamespace(returncode=0, stdout="global\ncountry US: DFS-FCC\n")

    monkeypatch.setattr(w6.subprocess, "run", _fake_run_already)
    assert w6.ensure_5ghz_regdomain("US") is True
    assert calls == [["iw", "reg", "get"]]


def test_verify_adhoc_ibss_joined_passes_and_fails_fast(monkeypatch):
    import types
    import pytest
    import meshpay.network.wifi6.emulator as w6

    class _FakeNode:
        def __init__(self, name, link_output):
            self.name = name
            self.wintfs = {0: types.SimpleNamespace(name=f"{name}-wlan0")}
            self._link_output = link_output

        def cmd(self, command: str) -> str:
            if " link" in command:
                return self._link_output
            if " info" in command:
                return f"Interface {self.name}-wlan0\n\ttype IBSS"
            return ""

    ok_nodes = [
        _FakeNode("sta1", "Joined IBSS 02:ca:ff:ee:ba:01 (on sta1-wlan0)\n\tSSID: meshpayOfflineBench"),
        _FakeNode("auth1", "Joined IBSS 02:ca:ff:ee:ba:01 (on auth1-wlan0)\n\tSSID: meshpayOfflineBench"),
    ]
    w6.verify_adhoc_ibss_joined(ok_nodes, timeout_s=0.1)

    monkeypatch.setattr(w6.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        w6.subprocess,
        "run",
        lambda *_a, **_kw: types.SimpleNamespace(returncode=0, stdout="global\ncountry 00: DFS-UNSET\n"),
    )
    bad_nodes = [
        ok_nodes[0],
        _FakeNode("sta2", "Not connected."),
    ]
    with pytest.raises(RuntimeError, match="failed to join IBSS"):
        w6.verify_adhoc_ibss_joined(bad_nodes, timeout_s=0.05)


def test_reference_reset_and_concurrent_abort_writes(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from meshpay.experiments.radio.legacy import (
        _HistoricalWireRouter, _reset_reference_router, _atomic_write,
    )
    router = _HistoricalWireRouter("sta1", tmp_path / "store")
    b = Bundle.create("sta1", "sta3", {"test": 1})
    router.store.save(b)
    router._peer_known_ids["sta2"] = {b.bundle_id}
    router._peer_epochs["sta2"] = "previous"
    router._peer_inventory_versions["sta2"] = 1
    old_epoch = router._router_epoch
    old_generation = router.store.remove_version
    _reset_reference_router(router)
    assert router.store.is_empty()
    assert router.store.remove_version == old_generation + 1
    assert router._router_epoch != old_epoch
    assert not router._peer_known_ids
    assert not router._peer_epochs
    assert not router._peer_inventory_versions
    target = tmp_path / "abort"
    messages = [f"worker {i}" for i in range(32)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda msg: _atomic_write(target, msg), messages))
    assert target.read_text() in messages
    assert not list(tmp_path.glob(".abort.*.tmp"))


def test_rendered_legacy_worker_helper_definitions_resolve(tmp_path):
    """Compilation alone does not detect unresolved runtime annotations."""
    import ast
    from meshpay.experiments.radio.legacy import (
        _HistoricalWireRouter, _render_mininet_worker_script,
    )

    source = _render_mininet_worker_script(tmp_path)
    tree = ast.parse(source)
    helper = next(node for node in tree.body
                  if isinstance(node, ast.FunctionDef)
                  and node.name == "_load_shared_bundles")
    module = ast.Module(body=[helper], type_ignores=[])
    namespace = {"_HistoricalWireRouter": _HistoricalWireRouter, "Bundle": Bundle}
    exec(compile(module, "<rendered worker helper>", "exec",
                 dont_inherit=True), namespace)
    router = _HistoricalWireRouter("sta1", tmp_path / "store")
    namespace["_load_shared_bundles"](router, 3)
    assert router.store.ids() == {f"{i:024x}" for i in range(3)}
