#!/usr/bin/env python3
"""Historical summary-vector wire fixture for v1 Wi-Fi timing comparisons.

This is not a measurement of the current production receipt-history protocol.
Use radio-calibration and radio-run for current native trace validation.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Any

from meshpay.paths import ROOT
from meshpay.dtn.routing.epidemic import EpidemicRouter
from uuid import uuid4

from meshpay.models.radio.legacy import (
    WiFi6Params,
    bianchi_collision_prob,
    build_reference_messages,
    exchange_time_us,
    predict_summary_vector_bytes,
    psdu_breakdown,
    serialized_exchange_time_us,
    txop_time_us,
)


LEGACY_WIRE_PROFILE = "historical_summary_vector_fixture_v1"


class _HistoricalWireRouter(EpidemicRouter):
    """Calibration-only wire adapter; never registered as a production router.

    Reproduce the historical reference's exact message framing over the current
    TCP exchange engine. All trials use synthetic bundles and complete inventory
    summaries, not the current receipt-history protocol.
    """

    def _summary_message(self, peer_node, local_bundles, local_ids):
        return {
            "type": "summary", "node": self.node, "epoch": self._router_epoch,
            "ids": sorted(local_ids), "store_count": len(local_ids),
            "summary_complete": True, "routing": self.summary_metadata(),
        }

    def _send(self, writer, msg):
        # The old framing had neither retention generations nor ACK inventory.
        # This adapter is deliberately restricted to the controlled fixture.
        msg = dict(msg)
        if msg.get("type") == "bundle_batch":
            msg.pop("ack_inventory", None)
        elif msg.get("type") == "exchange_ack":
            msg.pop("epoch", None)
            msg.pop("inventory_version", None)
        return super()._send(writer, msg)


def _reset_reference_router(r):
    """Reset an isolated, barrier-synchronized fixture between trials.

    Respect the inventory -> store lock order used by the current router.
    Rotate the epoch because synthetic bundle IDs are reused between trials.
    Do not reset counters or persistent TCP connections.
    """
    with r._inventory_mu:
        with r.store._lock:
            if r.store._bundles:
                r.store._remove_version += 1
            r.store._bundles.clear()
            r.store._bundle_order_ids.clear()
            r.store._confirmed_order_ids.clear()
            r.store._delivered_ids.clear()
            r.store.new_bundle_event.clear()
            r._history_local_remove_version = r.store._remove_version
        r._router_epoch = uuid4().hex
        r._peer_known_ids.clear()
        r._peer_epochs.clear()
        r._peer_inventory_versions.clear()


def _atomic_write(path: Path, text: str) -> None:
    # Each worker needs its own temporary file, including simultaneous aborts.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=f".{path.name}.", suffix=".tmp",
                                     delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(text)
            stream.flush()
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_tcp_ready(host: str, port: int, timeout_s: float = 5.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.02)
    raise TimeoutError(f"TCP port {host}:{port} did not become ready within {timeout_s}s")


def _run_loopback_subprocess_pair(
    *,
    trials: int,
    summary_k: int,
    wire_encoding: str = "compact_json",
) -> dict[str, Any]:
    """Run paired 2-process loopback calibration over 127.0.0.1 persistent TCP."""
    with tempfile.TemporaryDirectory(prefix="meshpay_wifi6_lb_") as tmp:
        tmp_path = Path(tmp)
        worker_script = tmp_path / "lb_exchange_worker.py"
        worker_script.write_text(
            _render_mininet_worker_script(tmp_path, wire_encoding=wire_encoding),
            encoding="utf-8",
        )

        p1, p2 = _free_tcp_port(), _free_tcp_port()
        while p1 == p2:
            p2 = _free_tcp_port()

        sta2_out = tmp_path / "sta2.json"
        sta1_out = tmp_path / "sta1.json"
        sta2_log = tmp_path / "sta2.log"
        sta1_log = tmp_path / "sta1.log"

        with sta2_log.open("w", encoding="utf-8") as f2, sta1_log.open("w", encoding="utf-8") as f1:
            sta2_proc = subprocess.Popen(
                [
                    sys.executable,
                    str(worker_script),
                    "sta2",
                    str(p2),
                    "127.0.0.1",
                    str(p1),
                    str(sta2_out),
                    str(trials),
                    str(summary_k),
                    "sta1",
                ],
                stdout=f2,
                stderr=subprocess.STDOUT,
            )
            sta1_proc = subprocess.Popen(
                [
                    sys.executable,
                    str(worker_script),
                    "sta1",
                    str(p1),
                    "127.0.0.1",
                    str(p2),
                    str(sta1_out),
                    str(trials),
                    str(summary_k),
                    "sta1",
                ],
                stdout=f1,
                stderr=subprocess.STDOUT,
            )
            try:
                sta1_rc = sta1_proc.wait(timeout=120)
            except Exception:
                (tmp_path / "abort").write_text("loopback parent wait timeout")
                sta1_proc.kill()
                sta2_proc.kill()
                sta1_proc.wait(timeout=5)
                sta2_proc.wait(timeout=5)
                raise
            finally:
                (tmp_path / "all_done").write_text("done")

            try:
                sta2_rc = sta2_proc.wait(timeout=30)
            except Exception:
                sta2_proc.kill()
                sta2_proc.wait(timeout=5)
                raise

        failures = []
        for rname, rc, logp in (
            ("sta2", sta2_rc, sta2_log),
            ("sta1", sta1_rc, sta1_log),
        ):
            if rc != 0:
                failures.append(f"{rname} rc={rc}:\n{logp.read_text(errors='replace')}")
        if failures:
            raise RuntimeError("Loopback worker failed:\n" + "\n---\n".join(failures))

        return json.loads(sta1_out.read_text(encoding="utf-8"))


def _build_case_specs(wb: dict[str, int]) -> list[tuple[str, str, int, int, bool]]:
    return [
        ("summary_vector", "Summary Vector (k=10)", wb["summary_vector"], 0, False),
        ("transfer_order", "TransferOrder", wb["transfer_order"], 1, False),
        ("signed_transfer_order", "SignedTransferOrder", wb["signed_transfer_order"], 1, False),
        ("confirmation_order", "ConfirmationOrder (6 votes)", wb["confirmation_order"], 1, False),
        ("mixed_batch", "Mixed Batch (1 TO+1 STO+1 CO)", wb["mixed_batch"], 3, False),
        ("full_exchange", "Full Exchange (k=10, mixed)", wb["mixed_batch"], 3, True),
    ]


def _expected_sent_bytes_for_case(
    kind: str,
    wb: dict[str, int],
    expected_msg_bytes: int,
    expected_sent: int,
    summary_k: int,
    node_name: str = "sta1",
) -> int:
    sv_k = summary_k if kind in {"summary_vector", "full_exchange"} else expected_sent
    sv_for_n = predict_summary_vector_bytes(sv_k, node_name=node_name)
    if kind == "summary_vector":
        return sv_for_n + len('{"type":"bundle_batch","bundles":[],"ack_ids":[]}\n')
    if kind in {"mixed_batch", "full_exchange"}:
        return sv_for_n + wb["mixed_batch"]
    # Single-bundle outgoing_batch also carries ,"ack_ids":[] (+13 B over standalone batch)
    return sv_for_n + expected_msg_bytes + 13


def _case_full_exchange_air_us(
    kind: str,
    wb: dict[str, int],
    summary_k: int,
    params: WiFi6Params,
    p_coll: float = 0.0,
) -> float:
    """Compute full 4-TXOP piggybacked exchange airtime for each benchmark case."""
    empty_b = len('{"type":"bundle_batch","bundles":[]}\n')
    empty_a = len('{"type":"bundle_batch","bundles":[],"ack_ids":[]}\n')
    ack0 = len('{"type":"exchange_ack","ids":[]}\n')
    ack1 = len('{"type":"exchange_ack","ids":["' + "0" * 24 + '"]}\n')
    ack3 = wb["exchange_ack"]

    if kind == "summary_vector":
        sv_a = predict_summary_vector_bytes(summary_k, "sta1")
        sv_b = predict_summary_vector_bytes(summary_k, "sta2") + empty_b
        batch_a = empty_a
        ack_b = ack0
    elif kind in {"transfer_order", "signed_transfer_order", "confirmation_order"}:
        sv_a = predict_summary_vector_bytes(1, "sta1")
        sv_b = predict_summary_vector_bytes(0, "sta2") + empty_b
        batch_a = wb[kind] + 13
        ack_b = ack1
    elif kind == "mixed_batch":
        sv_a = predict_summary_vector_bytes(3, "sta1")
        sv_b = predict_summary_vector_bytes(0, "sta2") + empty_b
        batch_a = wb["mixed_batch"]
        ack_b = ack3
    else:
        sv_a = wb["summary_vector"]
        sv_b = wb["sv_b_plus_empty_batch"]
        batch_a = wb["mixed_batch"]
        ack_b = ack3

    return exchange_time_us(
        sv_a,
        sv_b,
        batch_a,
        ack_b,
        params,
        new_tcp=False,
        n_tcp_acks=0,
        p_coll=p_coll,
    )


def _compute_phase_medians(phase_rows: list[dict[str, Any]] | None) -> dict[str, float]:
    """Compute per-phase median milliseconds from trial phase timing rows."""
    phase_medians: dict[str, float] = {}
    if not phase_rows:
        return phase_medians
    for pk in sorted(phase_rows[0]):
        vals = [float(r[pk]) for r in phase_rows if pk in r]
        if vals:
            phase_medians[pk] = round(statistics.median(vals), 4)
    return phase_medians


def run_loopback_calibration(trials: int = 10, summary_k: int = 10) -> dict[str, Any]:
    """Measure the historical wire fixture over live 2-process loopback TCP."""
    params_20 = WiFi6Params(band="5ghz", bw_mhz=20, mcs=7, nss=1)
    params_40 = WiFi6Params(band="5ghz", bw_mhz=40, mcs=7, nss=1)
    refs = build_reference_messages(summary_k=summary_k, wire_encoding="compact_json")
    wb = refs["wire_bytes"]
    cases = _build_case_specs(wb)
    raw = _run_loopback_subprocess_pair(
        trials=trials, summary_k=summary_k, wire_encoding="compact_json"
    )

    summary: dict[str, Any] = {}
    for kind, label, expected_msg_bytes, expected_sent, is_full in cases:
        entry = raw[kind]
        durations_ms = list(entry["durations_ms"])
        expected_sent_total = _expected_sent_bytes_for_case(
            kind, wb, expected_msg_bytes, expected_sent, summary_k
        )

        sent_bytes_vals = list(entry["sent_bytes"])
        recv_bytes_vals = list(entry.get("received_bytes") or [])
        phase_medians = _compute_phase_medians(entry.get("phase_timings"))

        full_20_us = _case_full_exchange_air_us(kind, wb, summary_k, params_20)
        full_40_us = _case_full_exchange_air_us(kind, wb, summary_k, params_40)
        if is_full:
            model_20_us = full_20_us
            model_40_us = full_40_us
        else:
            model_20_us = txop_time_us(expected_msg_bytes, params_20)
            model_40_us = txop_time_us(expected_msg_bytes, params_40)

        seg_20, psdu_20, sym_20 = psdu_breakdown(expected_msg_bytes, params_20)
        summary[kind] = {
            "label": label,
            "trials": trials,
            "expected_msg_bytes": expected_msg_bytes,
            "mpdu_segments": seg_20,
            "psdu_bytes": psdu_20,
            "ofdm_symbols_20mhz": sym_20,
            "observed_sent_bytes": sent_bytes_vals,
            "observed_received_bytes": recv_bytes_vals,
            "sent_bytes_deterministic": len(sent_bytes_vals) == 1,
            "wire_byte_error": (
                abs(sent_bytes_vals[0] - expected_sent_total)
                if len(sent_bytes_vals) == 1
                else -1
            ),
            "loopback_exchange_ms_mean": round(statistics.mean(durations_ms), 4),
            "loopback_exchange_ms_median": round(statistics.median(durations_ms), 4),
            "loopback_exchange_ms_p95": round(sorted(durations_ms)[max(0, int(0.95 * len(durations_ms)) - 1)], 4),
            "phase_medians_ms": phase_medians,
            "model_air_20mhz_us": round(model_20_us, 1),
            "model_air_40mhz_us": round(model_40_us, 1),
            "model_full_exchange_20mhz_us": round(full_20_us, 1),
            "model_full_exchange_40mhz_us": round(full_40_us, 1),
        }

    _, p3 = bianchi_collision_prob(3)
    return {
        "mode": "loopback",
        "wire_profile": LEGACY_WIRE_PROFILE,
        "wire_encoding": "compact_json",
        "n_tcp_acks": 0,
        "loopback_harness": "two_process_persistent_tcp",
        "summary_k": summary_k,
        "params_20mhz": asdict(params_20),
        "params_40mhz": asdict(params_40),
        "bianchi_3node_p_coll": round(p3, 5),
        "model_3node_full_20mhz_us": round(
            _case_full_exchange_air_us("full_exchange", wb, summary_k, params_20, p_coll=p3), 1
        ),
        "model_3node_full_40mhz_us": round(
            _case_full_exchange_air_us("full_exchange", wb, summary_k, params_40, p_coll=p3), 1
        ),
        "cases": summary,
    }


def _parse_station_retries(station_dump: str) -> tuple[int, int]:
    tx_packets = 0
    tx_retries = 0
    for line in station_dump.splitlines():
        m_pkt = re.search(r"tx packets:\s*(\d+)", line)
        if m_pkt:
            tx_packets += int(m_pkt.group(1))
        m_ret = re.search(r"tx retries:\s*(\d+)", line)
        if m_ret:
            tx_retries += int(m_ret.group(1))
    return tx_packets, tx_retries


def _render_mininet_worker_script(tmp_path: Path, *, wire_encoding: str = "compact_json") -> str:
    return f"""
import hashlib, json, os, socket, sys, threading, time
from pathlib import Path

os.environ["MESHPAY_WIRE_ENCODING"] = {wire_encoding!r}
sys.path.insert(0, {str(ROOT)!r})

from meshpay.experiments.radio.legacy import _HistoricalWireRouter, _reset_reference_router, _atomic_write
from meshpay.dtn.bundle import Bundle
from meshpay.models.radio.legacy import build_reference_messages

role = sys.argv[1]
port = int(sys.argv[2])
peer_ip = sys.argv[3]
peer_port = int(sys.argv[4])
out_file = Path(sys.argv[5])
trials = int(sys.argv[6])
k = int(sys.argv[7])
active_clients = [c for c in sys.argv[8].split(",") if c]
work_dir = out_file.parent

KINDS = (
    "summary_vector",
    "transfer_order",
    "signed_transfer_order",
    "confirmation_order",
    "mixed_batch",
    "full_exchange",
)


def _load_shared_bundles(r: _HistoricalWireRouter, count: int) -> None:
    for i in range(count):
        b = Bundle.create("sta1", "sta3", {{"seq": i}}, ttl=120.0)
        b.bundle_id = f"{{i:024x}}"
        r.store.save(b)


def _clone_for_role(b: Bundle, role_name: str) -> Bundle:
    d = json.loads(json.dumps(b.to_dict()))
    if role_name != "sta1":
        raw = json.dumps(d).replace(
            "11111111-2222-4333-8444-55555555555",
            "11111111-2222-4333-8444-66666666666",
        )
        d = json.loads(raw)
        d["bundle_id"] = hashlib.sha256(f"{{role_name}}:{{d['bundle_id']}}".encode("utf-8")).hexdigest()[:24]
    # A relay fixture must not inject a bundle at its own final destination.
    # sta4 is the same encoded length as sta1/sta3. The opaque payment payload
    # stays unchanged: these are synthetic wire-size fixtures, not payments.
    if d["dst"] == role_name:
        d["dst"] = "sta4"
        d["bundle_id"] = hashlib.sha256(f"relay:{{d['bundle_id']}}".encode("utf-8")).hexdigest()[:24]
    return Bundle.from_dict(d)


def _wait_paths(paths: list[Path], timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    abort_path = work_dir / "abort"
    while True:
        if abort_path.exists():
            raise RuntimeError(f"worker aborted: {{abort_path.read_text(errors='replace')}}")
        if all(p.exists() for p in paths):
            return
        if time.monotonic() >= deadline:
            missing = [p.name for p in paths if not p.exists()]
            raise TimeoutError(f"timed out waiting for {{missing}}")
        time.sleep(0.0005)


def _wait_until_monotonic(target_s: float) -> None:
    while True:
        rem = target_s - time.monotonic()
        if rem <= 0.0:
            return
        if rem > 0.002:
            time.sleep(rem - 0.0015)


router = _HistoricalWireRouter(
    role,
    {str(tmp_path)!r} + "/" + role,
    exchange_port=port,
    discovery_interval=60.0,
    max_inbound_exchanges=8,
)
router.store.max_events = 256
srv_thread = threading.Thread(target=router.tcp_server, daemon=True)
srv_thread.start()

try:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except OSError:
            time.sleep(0.02)

    if role == "sta2":
        trial_shared_ids = set()
        if len(active_clients) > 1:
            _orig_select = router.select_bundles_for_peer

            def _isolated_select(peer_ids, peer_node, local_snapshot=None):
                return [
                    b
                    for b in _orig_select(peer_ids, peer_node, local_snapshot=local_snapshot)
                    if b.bundle_id in trial_shared_ids
                ]

            router.select_bundles_for_peer = _isolated_select
        _atomic_write(work_dir / "sta2.listening", "listening")
        _wait_paths([work_dir / f"warm_{{c}}" for c in active_clients], timeout_s=30.0)
        for kind in KINDS:
            n_shared = k if kind == "summary_vector" else (max(0, k - 3) if kind == "full_exchange" else 0)
            for t in range(trials):
                _reset_reference_router(router)
                trial_shared_ids.clear()
                trial_shared_ids.update(f"{{i:024x}}" for i in range(n_shared))
                _load_shared_bundles(router, n_shared)
                _wait_paths([work_dir / f"ready_{{c}}_{{kind}}_{{t}}" for c in active_clients], timeout_s=30.0)
                lead_s = 0.015 if len(active_clients) > 1 else 0.002
                _atomic_write(work_dir / f"go_{{kind}}_{{t}}", f"{{time.monotonic() + lead_s:.9f}}")
                _wait_paths([work_dir / f"done_{{c}}_{{kind}}_{{t}}" for c in active_clients], timeout_s=30.0)
        out_file.write_text(json.dumps({{"role": role, "status": "ok"}}))
        _wait_paths([work_dir / "all_done"], timeout_s=30.0)
    else:
        _wait_paths([work_dir / "sta2.listening"], timeout_s=15.0)
        refs = build_reference_messages(summary_k=k, wire_encoding={wire_encoding!r})
        # Warmup persistent TCP session & minstrel_ht rate control
        for _ in range(5):
            router.exchange_with_peer("sta2", peer_ip, peer_port, force=True)
        _atomic_write(work_dir / f"warm_{{role}}", "warm")

        results = {{}}
        for kind in KINDS:
            n_shared = k if kind == "summary_vector" else (max(0, k - 3) if kind == "full_exchange" else 0)
            durs = []
            sent_b = []
            recv_b = []
            sent_counts = []
            phase_rows = []
            trial_windows = []
            for t in range(trials):
                _reset_reference_router(router)
                _load_shared_bundles(router, n_shared)
                if kind in ("transfer_order", "signed_transfer_order", "confirmation_order"):
                    router.store.save(_clone_for_role(refs["bundles"][kind], role))
                elif kind in ("mixed_batch", "full_exchange"):
                    for key in ("transfer_order", "signed_transfer_order", "confirmation_order"):
                        router.store.save(_clone_for_role(refs["bundles"][key], role))
                _atomic_write(work_dir / f"ready_{{role}}_{{kind}}_{{t}}", "ready")
                go_path = work_dir / f"go_{{kind}}_{{t}}"
                _wait_paths([go_path], timeout_s=30.0)
                t_go = float(go_path.read_text().strip())
                _wait_until_monotonic(t_go)
                t_w0 = time.monotonic()
                router.exchange_with_peer("sta2", peer_ip, peer_port, force=True)
                t_w1 = time.monotonic()
                trial_windows.append([round(t_w0, 6), round(t_w1, 6)])
                ev = [e for e in router.store.events if e.get("event") == "exchange"][-1]
                durs.append(ev["exchange_duration_ms"])
                sent_b.append(ev["sent_bytes"])
                recv_b.append(ev["received_bytes"])
                expected_count = 0 if kind == "summary_vector" else (3 if kind in ("mixed_batch", "full_exchange") else 1)
                if ev.get("sent") != expected_count:
                    raise RuntimeError(f"{{kind}}: expected {{expected_count}} sent bundles, got {{ev.get('sent')}}")
                sent_counts.append(ev["sent"])
                if isinstance(ev.get("phase_timings_ms"), dict):
                    phase_rows.append(ev["phase_timings_ms"])
                _atomic_write(work_dir / f"done_{{role}}_{{kind}}_{{t}}", "done")
            results[kind] = {{
                "durations_ms": durs,
                "sent_bytes": sorted(set(sent_b)),
                "received_bytes": sorted(set(recv_b)),
                "sent_counts": sorted(set(sent_counts)),
                "phase_timings": phase_rows,
                "trial_windows_mono": trial_windows,
            }}
        out_file.write_text(json.dumps(results))
except Exception as exc:
    _atomic_write(work_dir / "abort", f"{{role}}: {{exc!r}}")
    raise
finally:
    router.running = False
"""


def _summarize_mininet_measured(
    raw: dict[str, Any],
    wb: dict[str, int],
    summary_k: int,
    node_name: str = "sta1",
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for kind, _label, expected_msg_bytes, expected_sent, _is_full in _build_case_specs(wb):
        entry = raw[kind]
        durs = list(entry["durations_ms"])
        sent_b = list(entry["sent_bytes"])
        expected_sent_total = _expected_sent_bytes_for_case(
            kind, wb, expected_msg_bytes, expected_sent, summary_k, node_name=node_name
        )
        phase_medians = _compute_phase_medians(entry.get("phase_timings"))
        out[kind] = {
            "durations_ms": durs,
            "sent_bytes": sent_b,
            "expected_sent_bytes": expected_sent_total,
            "wire_byte_error": abs(sent_b[0] - expected_sent_total) if len(sent_b) == 1 else -1,
            "median_ms": round(statistics.median(durs), 4),
            "mean_ms": round(statistics.mean(durs), 4),
            "p95_ms": round(sorted(durs)[max(0, int(0.95 * len(durs)) - 1)], 4),
            "phase_medians_ms": phase_medians,
        }
    return out


def _group_trace_txops(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate A-MPDU continuation segments emitted by wmediumd into TXOP records."""
    txops: list[dict[str, Any]] = []
    for frame in frames:
        if frame.get("ampdu_cont") and txops:
            prev = txops[-1]
            if prev["src_idx"] == frame["src_idx"] and prev["dst_idx"] == frame["dst_idx"]:
                prev["air_us"] = float(frame["txop_total_us"])
                prev["mpdus"] += 1
                prev["psdu_bytes"] += int(frame["psdu_bytes"])
                prev["syms"] = int(frame["txop_syms"])
                continue
        txops.append(
            {
                "src_idx": int(frame["src_idx"]),
                "dst_idx": int(frame["dst_idx"]),
                "air_us": float(frame["send_time_us"]),
                "mpdus": 1,
                "psdu_bytes": int(frame["psdu_bytes"]),
                "syms": int(frame["txop_syms"]),
            }
        )
    return txops


def _summarize_wmediumd_frame_trace(
    trace_path: Path,
    raw_client: dict[str, Any],
    *,
    init_idx: int = 0,
    resp_idx: int = 1,
) -> dict[str, dict[str, Any]]:
    """Summarize per-frame wmediumd airtime and MPDU counts matched to worker windows."""
    if not trace_path.is_file():
        return {}
    all_frames: list[dict[str, Any]] = []
    for line in trace_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            all_frames.append(json.loads(line))
        except ValueError:
            continue
    if not all_frames:
        return {}

    pair_set = {init_idx, resp_idx}
    summaries: dict[str, dict[str, Any]] = {}
    for kind, entry in raw_client.items():
        windows = list(entry.get("trial_windows_mono") or [])
        target_air_samples: list[float] = []
        target_mpdu_samples: list[int] = []
        target_psdu_samples: list[int] = []
        exchange_app_samples_us: list[float] = []
        exchange_total_samples_us: list[float] = []
        app_txop_counts: list[int] = []
        pure_ack_counts: list[int] = []

        for t_w0, t_w1 in windows:
            lo, hi = float(t_w0) - 0.0002, float(t_w1) + 0.001
            win_frames = [
                f for f in all_frames
                if lo <= float(f.get("t_mono", -1.0)) <= hi
                and int(f.get("src_idx", -1)) in pair_set
                and int(f.get("dst_idx", -1)) in pair_set
            ]
            if not win_frames:
                continue
            app_frames = [f for f in win_frames if int(f.get("data_len", 0)) > 100]
            pure_acks = [f for f in win_frames if int(f.get("data_len", 0)) <= 100]
            txops = _group_trace_txops(app_frames)
            if not txops:
                continue

            app_air_us = sum(t["air_us"] for t in txops)
            total_air_us = app_air_us + sum(float(f["send_time_us"]) for f in pure_acks)
            exchange_app_samples_us.append(app_air_us)
            exchange_total_samples_us.append(total_air_us)
            app_txop_counts.append(len(txops))
            pure_ack_counts.append(len(pure_acks))

            init_txops = [t for t in txops if t["src_idx"] == init_idx]
            if kind == "summary_vector" and init_txops:
                tgt = init_txops[0]
                target_air_samples.append(tgt["air_us"])
                target_mpdu_samples.append(tgt["mpdus"])
                target_psdu_samples.append(tgt["psdu_bytes"])
            elif kind in ("transfer_order", "signed_transfer_order", "confirmation_order", "mixed_batch") and len(init_txops) >= 2:
                tgt = init_txops[1]
                target_air_samples.append(tgt["air_us"])
                target_mpdu_samples.append(tgt["mpdus"])
                target_psdu_samples.append(tgt["psdu_bytes"])
            elif kind == "full_exchange":
                target_air_samples.append(app_air_us)
                target_mpdu_samples.append(sum(t["mpdus"] for t in txops))
                target_psdu_samples.append(sum(t["psdu_bytes"] for t in txops))

        if target_air_samples:
            summaries[kind] = {
                "samples": len(target_air_samples),
                "target_txop_airtime_us_median": round(statistics.median(target_air_samples), 1),
                "target_txop_airtime_us_p95": round(sorted(target_air_samples)[max(0, int(0.95 * len(target_air_samples)) - 1)], 1),
                "target_txop_mpdus_median": int(round(statistics.median(target_mpdu_samples))),
                "target_txop_psdu_bytes_median": int(round(statistics.median(target_psdu_samples))),
                "exchange_app_airtime_us_median": round(statistics.median(exchange_app_samples_us), 1),
                "exchange_total_airtime_us_median": round(statistics.median(exchange_total_samples_us), 1),
                "app_txop_count_median": int(round(statistics.median(app_txop_counts))),
                "pure_tcp_ack_count_median": int(round(statistics.median(pure_ack_counts))),
            }
    return summaries


def _run_mininet_pair_case(
    *,
    wifi_mode: str,
    channel: int,
    bw_mhz: int,
    mcs: int,
    topology: str,
    n_nodes: int,
    trials: int,
    summary_k: int,
) -> dict[str, Any]:
    from meshpay.network.wifi6.emulator import (
        WiFi6EmulationConfig,
        create_wifi6_network,
        hostapd_supports_80211ax,
        wifi6_params_from_config,
        wmediumd_supports_trace,
        wmediumd_supports_wifi6_ax5,
    )
    from mn_wifi.clean import Cleanup

    Cleanup.kill_mod_proc()
    cfg = WiFi6EmulationConfig(
        wifi_mode=wifi_mode,
        channel=channel,
        bw_mhz=bw_mhz,
        mcs=mcs,
        topology=topology,
        n_nodes=n_nodes,
    )
    params = wifi6_params_from_config(cfg)
    with tempfile.TemporaryDirectory(prefix="meshpay_wifi6_mn_") as tmp:
        tmp_path = Path(tmp)
        trace_path = tmp_path / "wmediumd_frames.jsonl"
        stats_path = tmp_path / "wmediumd_stats.json"
        net, nodes = create_wifi6_network(cfg, trace_file=trace_path, stats_file=stats_path)
        sta1_raw: dict[str, Any] = {}
        sta3_raw: dict[str, Any] = {}
        result: dict[str, Any] = {}
        try:
            sta1 = net.get("sta1")
            sta2 = net.get("sta2")
            active_clients = "sta1,sta3" if n_nodes >= 3 else "sta1"

            worker_script = tmp_path / "mn_exchange_worker.py"
            worker_script.write_text(_render_mininet_worker_script(tmp_path))

            sta2_out = tmp_path / "sta2.json"
            sta1_out = tmp_path / "sta1.json"
            sta3_out = tmp_path / "sta3.json"
            sta2_log = tmp_path / "sta2.log"
            sta1_log = tmp_path / "sta1.log"
            sta3_log = tmp_path / "sta3.log"

            procs: list[tuple[str, Any, Path]] = []
            with (
                sta2_log.open("w") as f2,
                sta1_log.open("w") as f1,
                sta3_log.open("w") as f3,
            ):
                sta2_proc = sta2.popen(
                    [
                        sys.executable,
                        str(worker_script),
                        "sta2",
                        "46666",
                        "10.0.0.1",
                        "46667",
                        str(sta2_out),
                        str(trials),
                        str(summary_k),
                        active_clients,
                    ],
                    stdout=f2,
                    stderr=subprocess.STDOUT,
                )
                procs.append(("sta2", sta2_proc, sta2_log))
                sta1_proc = sta1.popen(
                    [
                        sys.executable,
                        str(worker_script),
                        "sta1",
                        "46667",
                        "10.0.0.2",
                        "46666",
                        str(sta1_out),
                        str(trials),
                        str(summary_k),
                        active_clients,
                    ],
                    stdout=f1,
                    stderr=subprocess.STDOUT,
                )
                procs.append(("sta1", sta1_proc, sta1_log))
                sta3_proc = None
                if n_nodes >= 3:
                    sta3 = net.get("sta3")
                    sta3_proc = sta3.popen(
                        [
                            sys.executable,
                            str(worker_script),
                            "sta3",
                            "46668",
                            "10.0.0.2",
                            "46666",
                            str(sta3_out),
                            str(trials),
                            str(summary_k),
                            active_clients,
                        ],
                        stdout=f3,
                        stderr=subprocess.STDOUT,
                    )
                    procs.append(("sta3", sta3_proc, sta3_log))

                try:
                    sta1_rc = sta1_proc.wait(timeout=180)
                    sta3_rc = sta3_proc.wait(timeout=180) if sta3_proc is not None else 0
                finally:
                    (tmp_path / "all_done").write_text("done")

                sta2_rc = sta2_proc.wait(timeout=30)

            failures = []
            for rname, proc, logp in procs:
                rc = proc.returncode
                if rc != 0:
                    failures.append(f"{rname} rc={rc}:\n{logp.read_text(errors='replace')}")
            if failures:
                raise RuntimeError("Mininet worker failed:\n" + "\n---\n".join(failures))

            dump_sta1 = sta1.cmd("iw dev sta1-wlan0 station dump")
            link_info = sta1.cmd("iw dev sta1-wlan0 link")
            tx_pkts, tx_retries = _parse_station_retries(dump_sta1)
            emp_p_coll = (tx_retries / (tx_pkts + tx_retries)) if (tx_pkts + tx_retries) > 0 else 0.0
            _, bianchi_p = bianchi_collision_prob(n_nodes)

            refs = build_reference_messages(summary_k=summary_k, wire_encoding="compact_json")
            wb = refs["wire_bytes"]
            sta1_raw = json.loads(sta1_out.read_text())
            measured = _summarize_mininet_measured(
                sta1_raw,
                wb,
                summary_k,
                node_name="sta1",
            )
            if n_nodes >= 3 and sta3_out.exists():
                sta3_raw = json.loads(sta3_out.read_text())
                sta3_measured = _summarize_mininet_measured(
                    sta3_raw,
                    wb,
                    summary_k,
                    node_name="sta3",
                )
            else:
                sta3_measured = None

            model_full_us = exchange_time_us(
                wb["summary_vector"],
                wb["sv_b_plus_empty_batch"],
                wb["mixed_batch"],
                wb["exchange_ack"],
                params,
                new_tcp=False,
                n_tcp_acks=0,
                p_coll=emp_p_coll,
            )
            model_serialized_us = serialized_exchange_time_us(
                wb["summary_vector"],
                wb["sv_b_plus_empty_batch"],
                wb["mixed_batch"],
                wb["exchange_ack"],
                params,
                n_concurrent_clients=max(1, n_nodes - 1),
                new_tcp=False,
                n_tcp_acks=0,
                p_coll=emp_p_coll,
            )
            result = {
                "n_nodes": n_nodes,
                "wire_profile": LEGACY_WIRE_PROFILE,
                "topology": topology,
                "wifi_mode": wifi_mode,
                "bw_mhz": bw_mhz,
                "hostapd_native_80211ax": hostapd_supports_80211ax(),
                "wmediumd_wifi6_ax5": wmediumd_supports_wifi6_ax5() and (wifi_mode == "ax5"),
                "wmediumd_trace_enabled": wmediumd_supports_trace(),
                "iw_link": link_info.strip(),
                "tx_packets": tx_pkts,
                "tx_retries": tx_retries,
                "empirical_p_coll": round(emp_p_coll, 5),
                "bianchi_p_coll": round(bianchi_p, 5),
                "model_full_air_ms": round(model_full_us / 1000.0, 4),
                "model_serialized_air_ms": round(model_serialized_us / 1000.0, 4),
                "measured": measured,
            }
            if sta3_measured is not None:
                result["sta3_measured"] = sta3_measured
        finally:
            net.stop()

        # Parse wmediumd frame trace and stats after net.stop() flushes and closes wmediumd.
        if sta1_raw and trace_path.is_file():
            rt1 = _summarize_wmediumd_frame_trace(trace_path, sta1_raw, init_idx=0, resp_idx=1)
            for k, rt_vals in rt1.items():
                if k in result.get("measured", {}):
                    result["measured"][k]["radio_trace"] = rt_vals
        if sta3_raw and trace_path.is_file() and "sta3_measured" in result:
            rt3 = _summarize_wmediumd_frame_trace(trace_path, sta3_raw, init_idx=2, resp_idx=1)
            for k, rt_vals in rt3.items():
                if k in result["sta3_measured"]:
                    result["sta3_measured"][k]["radio_trace"] = rt_vals
        if stats_path.is_file():
            try:
                result["wmediumd_stats"] = json.loads(stats_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        return result


def _run_mininet_case_subprocess(args: argparse.Namespace, n_nodes: int, out_file: Path) -> dict[str, Any]:
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--wifi-mode",
        args.wifi_mode,
        "--channel",
        str(args.channel),
        "--bw-mhz",
        str(args.bw_mhz),
        "--mcs",
        str(args.mcs),
        "--topology",
        args.topology,
        "--trials",
        str(args.trials),
        "--summary-k",
        str(args.summary_k),
        "--mininet-worker-nodes",
        str(n_nodes),
        "--mininet-worker-out",
        str(out_file),
    ]
    subprocess.run(cmd, check=True)
    return json.loads(out_file.read_text(encoding="utf-8"))


def run_mininet_calibration(args: argparse.Namespace) -> dict[str, Any]:
    if os.geteuid() != 0:
        raise SystemExit(
            "Mininet-WiFi calibration requires root privileges.\n"
            f"Run: sudo PYTHONPATH=. python3 {Path(__file__).name} --mode mininet --output {args.output}"
        )
    loopback = run_loopback_calibration(trials=args.trials, summary_k=args.summary_k)
    with tempfile.TemporaryDirectory(prefix="meshpay_mn_cases_") as tmp:
        tmp_path = Path(tmp)
        pair = _run_mininet_case_subprocess(args, 2, tmp_path / "mininet_2node.json")
        triad = _run_mininet_case_subprocess(args, 3, tmp_path / "mininet_3node.json")

    lb_full_ms = loopback["cases"]["full_exchange"]["loopback_exchange_ms_median"]
    mn2_full_ms = pair["measured"]["full_exchange"]["median_ms"]
    mn3_full_ms = triad["measured"]["full_exchange"]["median_ms"]
    model_air_ms = pair["model_full_air_ms"]
    comparison = {
        "model_full_air_20mhz_ms": model_air_ms,
        "model_3node_serialized_air_ms": triad["model_serialized_air_ms"],
        "loopback_full_os_ms": lb_full_ms,
        "predicted_full_2node_ms": round(model_air_ms + lb_full_ms, 4),
        "measured_mininet_2node_full_ms": mn2_full_ms,
        "measured_mininet_3node_full_ms": mn3_full_ms,
        "contention_ratio_3vs2": round(mn3_full_ms / mn2_full_ms, 4) if mn2_full_ms > 0 else None,
        "mininet_2node_empirical_p_coll": pair["empirical_p_coll"],
        "mininet_3node_empirical_p_coll": triad["empirical_p_coll"],
        "bianchi_2node_p_coll": round(bianchi_collision_prob(2)[1], 5),
        "bianchi_3node_p_coll": triad["bianchi_p_coll"],
    }
    return {
        "mode": "mininet",
        "wire_profile": LEGACY_WIRE_PROFILE,
        "loopback": loopback,
        "mininet_2node": pair,
        "mininet_3node": triad,
        "comparison": comparison,
    }


def _fmt_latex_int(value: int) -> str:
    return f"{value:,}".replace(",", "{,}")


def _fmt_pair_air(v1: float, v2: float) -> str:
    if abs(v1 - v2) < 0.05:
        return f"${v1:.1f}\\,\\mu\\text{{s}}$"
    return f"${v1:.1f}$ / ${v2:.1f}\\,\\mu\\text{{s}}$"


def _stats_med_p95(entry: dict[str, Any]) -> tuple[float, float]:
    durs = list(entry.get("durations_ms") or [])
    if durs:
        med = float(entry.get("median_ms", statistics.median(durs)))
        p95 = float(
            entry.get("p95_ms", sorted(durs)[max(0, int(0.95 * len(durs)) - 1)])
        )
        return med, p95
    med = float(entry["loopback_exchange_ms_median"])
    p95 = float(entry.get("loopback_exchange_ms_p95", med))
    return med, p95


def _replace_marker_block(
    content: str,
    begin_marker: str,
    end_marker: str,
    inner_lines: list[str],
) -> str:
    block = "\n".join([begin_marker, *inner_lines, end_marker])
    pattern = re.compile(
        re.escape(begin_marker) + r".*?" + re.escape(end_marker),
        flags=re.DOTALL,
    )
    updated, count = pattern.subn(lambda _m: block, content, count=1)
    if count != 1:
        raise RuntimeError(f"failed to replace slide marker block {begin_marker}")
    return updated


def _fmt_diff_cell(emul_ms: float, pred_ms: float) -> str:
    diff = emul_ms - pred_ms
    pct = (100.0 * diff / pred_ms) if pred_ms > 0 else 0.0
    if abs(diff) < 0.005:
        return f"$0.00$\\,ms (${pct:+.1f}\\%$)"
    return f"${diff:+.2f}$\\,ms (${pct:+.1f}\\%$)"


def _format_emul_table_rows(results: dict[str, Any]) -> list[str]:
    is_mininet = results.get("mode") == "mininet"
    lb_root = results["loopback"] if is_mininet else results
    cases = lb_root["cases"]
    mn2 = results["mininet_2node"]["measured"] if is_mininet else {}
    mn3 = (results.get("mininet_3node") or {}).get("measured") or {} if is_mininet else {}
    labels = [
        ("summary_vector", "Summary Vector ($k=10$)"),
        ("transfer_order", r"\texttt{TransferOrder}"),
        ("signed_transfer_order", r"\texttt{SignedTransferOrder}"),
        ("confirmation_order", r"\texttt{ConfirmationOrder} (6 votes)"),
        ("mixed_batch", r"Mixed Batch (\texttt{TO+STO+CO})"),
        ("full_exchange", r"\textbf{Full Exchange} (Persistent TCP)"),
    ]
    def cell(value: float | None) -> str:
        return f"${value:.2f}$\\,ms" if value is not None else r"\textit{pending sudo}"

    rows = []
    for kind, label in labels:
        if kind == "full_exchange":
            rows.append("    \\midrule")
        entry = cases[kind]
        wire_bytes = _fmt_latex_int(int(entry["observed_sent_bytes"][0]))
        loopback_ms = _stats_med_p95(entry)[0]
        mininet_2_ms = _stats_med_p95(mn2[kind])[0] if kind in mn2 else None
        mininet_3_ms = _stats_med_p95(mn3[kind])[0] if kind in mn3 else None
        rows.append(
            f"    {label} & ${wire_bytes}$\\,B & {cell(loopback_ms)} & "
            f"{cell(mininet_2_ms)} & {cell(mininet_3_ms)} \\\\"
        )
    return rows


def _resolve_airtime_context(results: dict[str, Any]) -> tuple[dict[str, Any], Any, float]:
    """Return ``(lb_root, air_ms_fn, air3_ms)`` shared across comparison formatters."""
    lb_root = results["loopback"] if results.get("mode") == "mininet" else results
    cases = lb_root["cases"]
    summary_k = int(lb_root.get("summary_k", 10))
    params_20 = WiFi6Params(band="5ghz", bw_mhz=20, mcs=7, nss=1)
    wb = build_reference_messages(summary_k=summary_k, wire_encoding="compact_json")["wire_bytes"]
    use_cached_air = lb_root.get("n_tcp_acks") == 0

    def _air_ms(kind: str) -> float:
        entry = cases[kind]
        val = entry.get("model_full_exchange_20mhz_us") if use_cached_air else None
        if val is not None:
            return float(val) / 1000.0
        return _case_full_exchange_air_us(kind, wb, summary_k, params_20) / 1000.0

    _, p3 = bianchi_collision_prob(3)
    air3_us = lb_root.get("model_3node_full_20mhz_us") if use_cached_air else None
    air3_ms = (
        float(air3_us) / 1000.0
        if air3_us is not None
        else _case_full_exchange_air_us("full_exchange", wb, summary_k, params_20, p_coll=p3) / 1000.0
    )
    return lb_root, _air_ms, air3_ms


def _format_compare_table_rows(results: dict[str, Any]) -> list[str]:
    is_mininet = results.get("mode") == "mininet"
    lb_root, _air_ms, air3_ms = _resolve_airtime_context(results)
    cases = lb_root["cases"]

    cf = cases["full_exchange"]
    mn2 = results["mininet_2node"]["measured"] if is_mininet else {}
    mn3 = (results.get("mininet_3node") or {}).get("measured") or {} if is_mininet else {}

    rows = []
    single_defs = [
        ("summary_vector", "Summary Vector Sync ($k=10$)"),
        ("transfer_order", r"\texttt{TransferOrder}"),
        ("signed_transfer_order", r"\texttt{SignedTransferOrder}"),
        ("confirmation_order", r"\texttt{ConfirmationOrder} (6 votes)"),
        ("mixed_batch", r"Mixed Batch (\texttt{TO + STO + CO})"),
    ]
    for kind, label in single_defs:
        c = cases[kind]
        t_air = _air_ms(kind)
        t_os = _stats_med_p95(c)[0]
        pred = t_air + t_os
        if not is_mininet:
            emul_s, diff_s = r"\textit{pending}", r"\textit{pending}"
        else:
            em = _stats_med_p95(mn2[kind])[0]
            emul_s = f"${em:.2f}$\\,ms"
            diff_s = _fmt_diff_cell(em, pred)
        rows.append(
            f"    {label} & ${t_air:.2f}$\\,ms & ${t_os:.2f}$\\,ms & "
            f"${pred:.2f}$\\,ms & {emul_s} & {diff_s} \\\\"
        )

    rows.append("    \\midrule")
    # 2-node full exchange + 3-node contention full exchange
    t_air2 = _air_ms("full_exchange")
    t_os_full = _stats_med_p95(cf)[0]
    pred2 = t_air2 + t_os_full
    pred3 = air3_ms + t_os_full
    if not is_mininet:
        em2_s, df2_s = r"\textit{pending}", r"\textit{pending}"
        em3_s, df3_s = r"\textit{pending}", r"\textit{pending}"
    else:
        em2 = _stats_med_p95(mn2["full_exchange"])[0]
        em2_s = f"$\\mathbf{{{em2:.2f}\\,\\text{{ms}}}}$"
        df2_s = _fmt_diff_cell(em2, pred2)
        if "full_exchange" in mn3:
            em3 = _stats_med_p95(mn3["full_exchange"])[0]
            em3_s = f"$\\mathbf{{{em3:.2f}\\,\\text{{ms}}}}$"
            df3_s = _fmt_diff_cell(em3, pred3)
        else:
            em3_s, df3_s = "---", "---"

    rows.append(
        f"    \\textbf{{Full Exchange}} (2-Node, $p_c=0$) & ${t_air2:.2f}$\\,ms & "
        f"${t_os_full:.2f}$\\,ms & $\\mathbf{{{pred2:.2f}\\,\\text{{ms}}}}$ & {em2_s} & {df2_s} \\\\"
    )
    rows.append(
        f"    \\textbf{{Full Exchange}} (3-Node, Bianchi) & ${air3_ms:.2f}$\\,ms & "
        f"${t_os_full:.2f}$\\,ms & $\\mathbf{{{pred3:.2f}\\,\\text{{ms}}}}$ & {em3_s} & {df3_s} \\\\"
    )
    return rows


def _format_airtime_table_rows(results: dict[str, Any]) -> list[str]:
    """Format Slide 12 per-frame radio airtime rows comparing Formula vs. wmediumd trace."""
    is_mininet = results.get("mode") == "mininet"
    mn2 = (results.get("mininet_2node") or {}).get("measured") or {} if is_mininet else {}
    mn3 = (results.get("mininet_3node") or {}).get("measured") or {} if is_mininet else {}
    has_trace = bool(is_mininet and isinstance(mn2.get("full_exchange", {}).get("radio_trace"), dict))
    iw_link = str((results.get("mininet_2node") or {}).get("iw_link") or "") if is_mininet else ""

    rows_spec = [
        ("summary_vector", "Summary Vector (408 B)", 255.9),
        ("transfer_order", r"\texttt{TransferOrder} (500 B)", 269.5),
        ("signed_transfer_order", r"\texttt{SignedTransferOrder} (525 B)", 269.5),
        ("confirmation_order", r"\texttt{ConfirmationOrder} (1,754 B)", 391.9),
        ("mixed_batch", r"Mixed Batch (2,720 B)", 473.5),
    ]
    if not has_trace:
        link_note = "Link snapshot: VHT-MCS 1, $13.0$\\,Mb/s" if "VHT-MCS 1" in iw_link else "Medium trace pending reinstall"
        rows = [
            f"    Link rate used & HE MCS 7, $86.0$\\,Mb/s & {link_note} & --- \\\\",
        ]
        for _k, lbl, f_us in rows_spec:
            rows.append(f"    {lbl} & ${f_us:.1f}\\,\\mu\\text{{s}}$ & Radio airtime trace pending & --- \\\\")
        rows.extend([
            "    \\midrule",
            r"    4-TXOP exchange, 2 nodes & $1.214$\,ms & Radio airtime trace pending & --- \\",
            r"    4-TXOP exchange, 3 nodes & $1.561$\,ms & Radio airtime trace pending & --- \\",
        ])
        return rows

    wmd_ax5 = bool((results.get("mininet_2node") or {}).get("wmediumd_wifi6_ax5"))
    rate_str = r"\texttt{wmediumd} HE-SU ($86.0$\,Mb/s)" if wmd_ax5 else r"\texttt{wmediumd} 11a ($54$\,Mb/s)"
    rows = [f"    Medium rate model & HE MCS 7 ($86.0$\\,Mb/s) & {rate_str} & Match \\\\"]
    for k, lbl, f_us in rows_spec:
        rt = (mn2.get(k) or {}).get("radio_trace")
        if not isinstance(rt, dict):
            rows.append(f"    {lbl} & ${f_us:.1f}\\,\\mu\\text{{s}}$ & --- & --- \\\\")
            continue
        obs_us = float(rt["target_txop_airtime_us_median"])
        mpdus = int(rt["target_txop_mpdus_median"])
        psdu_b = _fmt_latex_int(int(rt["target_txop_psdu_bytes_median"]))
        diff_us = obs_us - f_us
        pct = (100.0 * diff_us / f_us) if f_us > 0 else 0.0
        mp_word = "MPDU" if mpdus == 1 else "MPDUs"
        rows.append(
            f"    {lbl} & ${f_us:.1f}\\,\\mu\\text{{s}}$ & ${obs_us:.1f}\\,\\mu\\text{{s}}$ ({mpdus} {mp_word}, {psdu_b}\\,B) & ${diff_us:+.1f}\\,\\mu\\text{{s}}$ ({pct:+.1f}\\%) \\\\"
        )

    rows.append("    \\midrule")
    rt2 = mn2["full_exchange"]["radio_trace"]
    obs2_ms = float(rt2.get("exchange_total_airtime_us_median", rt2["exchange_app_airtime_us_median"])) / 1000.0
    tx2_cnt = int(rt2["app_txop_count_median"])
    ack2_cnt = int(rt2.get("pure_tcp_ack_count_median", 0))
    desc2 = f"{tx2_cnt} TXOPs + {ack2_cnt} ACK" if ack2_cnt > 0 else f"{tx2_cnt} TXOPs"
    rows.append(
        f"    \\textbf{{4-TXOP exchange, 2 nodes}} & $\\mathbf{{1.214\\,\\text{{ms}}}}$ & $\\mathbf{{{obs2_ms:.3f}\\,\\text{{ms}}}}$ ({desc2}) & {_fmt_diff_cell(obs2_ms, 1.214)} \\\\"
    )
    rt3 = (mn3.get("full_exchange") or {}).get("radio_trace")
    rt3_pair = ((results.get("mininet_3node") or {}).get("sta3_measured") or {}).get("full_exchange", {}).get("radio_trace")
    if isinstance(rt3, dict) and isinstance(rt3_pair, dict):
        tot3_ms = (
            float(rt3.get("exchange_total_airtime_us_median", rt3["exchange_app_airtime_us_median"]))
            + float(rt3_pair.get("exchange_total_airtime_us_median", rt3_pair["exchange_app_airtime_us_median"]))
        ) / 1000.0
        rows.append(
            f"    \\textbf{{3-node channel airtime (2 pairs)}} & $\\mathbf{{2.428\\,\\text{{ms}}}}$ ($2\\times T_{{\\text{{air}}}}$) & $\\mathbf{{{tot3_ms:.3f}\\,\\text{{ms}}}}$ (\\texttt{{sta1+sta3}}) & {_fmt_diff_cell(tot3_ms, 2.428)} \\\\"
        )
    elif isinstance(rt3, dict):
        obs3_ms = float(rt3.get("exchange_total_airtime_us_median", rt3["exchange_app_airtime_us_median"])) / 1000.0
        rows.append(
            f"    \\textbf{{4-TXOP exchange, 3 nodes}} & $\\mathbf{{1.561\\,\\text{{ms}}}}$ (Bianchi) & $\\mathbf{{{obs3_ms:.3f}\\,\\text{{ms}}}}$ (per-client trace) & {_fmt_diff_cell(obs3_ms, 1.561)} \\\\"
        )
    else:
        rows.append(r"    \textbf{4-TXOP exchange, 3 nodes} & $\mathbf{1.561\,\text{ms}}$ (Bianchi) & --- & --- \\")
    return rows


def _format_airtime_note_lines(results: dict[str, Any]) -> list[str]:
    is_mininet = results.get("mode") == "mininet"
    mn2 = (results.get("mininet_2node") or {}).get("measured") or {} if is_mininet else {}
    rt2 = (mn2.get("full_exchange") or {}).get("radio_trace")
    if not isinstance(rt2, dict):
        return [
            r"    \textbf{Comparison status:} Re-run calibration with \texttt{+wifi6-ax5+trace} \texttt{wmediumd} enabled to fill per-frame traced TXOP airtime alongside router elapsed time."
        ]
    app2_ms = float(rt2["exchange_app_airtime_us_median"]) / 1000.0
    tot2_ms = float(rt2.get("exchange_total_airtime_us_median", rt2["exchange_app_airtime_us_median"])) / 1000.0
    diff_pct = 100.0 * (tot2_ms - 1.214) / 1.214
    ack_cnt = int(rt2.get("pure_tcp_ack_count_median", 0))
    return [
        f"    \\textbf{{Medium trace verified:}} Traced \\texttt{{wmediumd}} total medium airtime is ${tot2_ms:.3f}$\\,ms vs.\\ $1.214$\\,ms formula (${diff_pct:+.1f}\\%$; ${app2_ms:.3f}$\\,ms app TXOPs across 4 TXOPs + {ack_cnt} standalone TCP ACK); kernel \\texttt{{iw link}} reports legacy rate metadata while \\texttt{{wmediumd}} enforces HE-SU timing on every 5\\,GHz frame."
    ]


def _extract_emulator_caps(results: dict[str, Any]) -> tuple[bool, bool]:
    if results.get("mode") != "mininet":
        return False, False
    mn2 = results.get("mininet_2node") or {}
    return bool(mn2.get("hostapd_native_80211ax")), bool(mn2.get("wmediumd_wifi6_ax5"))


def _format_param_table_rows(results: dict[str, Any]) -> list[str]:
    hostapd_native, wmd_ax5 = _extract_emulator_caps(results)
    link_col = r"\texttt{ieee80211ax=1} AP" if hostapd_native else "802.11n fallback"
    if wmd_ax5:
        rate_col = r"$86.0$\,Mb/s ($1{,}170$\,b)"
        sym_col = r"$13.6\,\mu\text{s}$ (HE-SU)"
        pre_col = r"$44+8 = 52\,\mu\text{s}$"
        bo_col = r"$67.5\,\mu\text{s}$ (all TXOPs)"
        ack_col = r"A-MPDU + BA ($32\,\mu\text{s}$)"
        tfixed_col = r"$\mathbf{201.5\,\mu\text{s}}$ ($0\,\mu\text{s}$ $\Delta$)"
    else:
        rate_col = (
            r"$86$ TX / $54$\,Mb/s \texttt{wmd}"
            if hostapd_native
            else r"$65$ TX / $54$\,Mb/s \texttt{wmd}"
        )
        sym_col = r"$4.0\,\mu\text{s}$ (11a OFDM)"
        pre_col = r"$20\,\mu\text{s}$ (11a)"
        bo_col = r"$0\,\mu\text{s}$ clean ($67.5$ retry)"
        ack_col = r"No aggr.; $0$ clean ($60$ retry)"
        tfixed_col = r"$\mathbf{54.0\,\mu\text{s}}$ ($-147.5\,\mu\text{s}$)"

    return [
        r"        Band / Ch. & 5\,GHz Ch\,36, 20\,MHz & 5\,GHz Ch\,36, 20\,MHz \\",
        f"        Link Mode & 802.11ax & {link_col} \\\\",
        f"        PHY Rate & $86.0$\\,Mb/s ($1{{,}}170$\\,b) & {rate_col} \\\\",
        f"        Symbol $T_{{\\text{{sym}}}}$ & $13.6\\,\\mu\\text{{s}}$ (GI $0.8$) & {sym_col} \\\\",
        f"        Preamble & $44+8 = 52\\,\\mu\\text{{s}}$ & {pre_col} \\\\",
        r"        $\sigma$/SIFS/DIFS & $9$ / $16$ / $34\,\mu\text{s}$ & $9$ / $16$ / $34\,\mu\text{s}$ \\",
        f"        Backoff ($CW_{{\\min}}$) & $67.5\\,\\mu\\text{{s}}$ (all TXOPs) & {bo_col} \\\\",
        f"        Ack / Aggr. & A-MPDU + BA ($32\\,\\mu\\text{{s}}$) & {ack_col} \\\\",
        "        \\midrule",
        f"        \\textbf{{Clean $T_{{\\text{{fixed}}}}$}} & $\\mathbf{{201.5\\,\\mu\\text{{s}}}}$ & {tfixed_col} \\\\",
    ]


def _format_channel_box_lines(results: dict[str, Any]) -> list[str]:
    _, wmd_ax5 = _extract_emulator_caps(results)
    if wmd_ax5:
        return [
            r"        \textbf{\texttt{wmediumd} Channel \& Timing:} \texttt{interference}, \texttt{logNormalShadowing} ($\alpha = 3.2$), $30$\,m range ($10$\,m spacing), $-91$\,dBm noise, \texttt{signal\_table\_ieee80211}, \texttt{WMEDIUMD\_WIFI6\_AX5=1}."
        ]
    return [
        r"        \textbf{\texttt{wmediumd} Channel \& Shaping:} \texttt{interference}, \texttt{logNormalShadowing} ($\alpha = 3.2$), $30$\,m range ($10$\,m spacing), $-91$\,dBm noise, \texttt{signal\_table\_ieee80211}, \texttt{tc} $86.0$\,Mb/s cap."
    ]


def _format_config_banner_lines(results: dict[str, Any]) -> list[str]:
    hostapd_native, wmd_ax5 = _extract_emulator_caps(results)
    if hostapd_native and wmd_ax5:
        return [
            r"    \textbf{Mininet-WiFi \texttt{ax5} Config:} 5\,GHz Ch\,36 ($20$\,MHz), \texttt{hostapd} \texttt{ieee80211ax=1} + \texttt{wmediumd} HE-SU timing ($86.0$\,Mb/s, $T_{\text{fixed}}=201.5\,\mu\text{s}$, A-MPDU), $30$\,m range, $10$\,m spacing, compact JSON."
        ]
    if hostapd_native:
        return [
            r"    \textbf{Mininet-WiFi \texttt{ax5} Config:} 5\,GHz Ch\,36 ($20$\,MHz), native \texttt{hostapd} 802.11ax HE (\texttt{wmediumd} 11a $54$\,Mb/s PHY, \texttt{tc} $86.0$\,Mb/s cap), $30$\,m range, $10$\,m spacing, compact JSON."
        ]
    return [
        r"    \textbf{Mininet-WiFi \texttt{ax5} Config:} 5\,GHz Ch\,36 ($20$\,MHz), Soft-AP P2P ($65$\,Mb/s fallback, \texttt{wmediumd} $54$\,Mb/s PHY, \texttt{tc} $86.0$\,Mb/s cap), $30$\,m range, $10$\,m spacing, compact JSON."
    ]


def _format_compare_note_lines(results: dict[str, Any]) -> list[str]:
    if results.get("mode") != "mininet":
        return [
            r"    \textbf{Status:} Analytical airtime and 2-process Loopback $T_{\text{OS}}$ calibrated; run Mininet-WiFi with \texttt{sudo} to populate emulated wireless rows."
        ]
    _, wmd_ax5 = _extract_emulator_caps(results)
    lb_root, _air_ms, air3_ms = _resolve_airtime_context(results)
    cf = lb_root["cases"]["full_exchange"]
    t_os_full = _stats_med_p95(cf)[0]
    t_air2 = _air_ms("full_exchange")
    mn2 = results["mininet_2node"]["measured"]
    mn3 = (results.get("mininet_3node") or {}).get("measured") or {}
    pred2 = t_air2 + t_os_full
    em2 = _stats_med_p95(mn2["full_exchange"])[0]
    pct2 = ((em2 - pred2) / pred2 * 100.0) if pred2 > 0 else 0.0
    pred3 = air3_ms + t_os_full
    if "full_exchange" in mn3:
        em3 = _stats_med_p95(mn3["full_exchange"])[0]
        pct3 = ((em3 - pred3) / pred3 * 100.0) if pred3 > 0 else 0.0
        cmp3_s = f"${em3:.2f}$\\,ms vs.\\ ${pred3:.2f}$\\,ms Bianchi (${pct3:+.1f}\\%$)"
        ser_ms = (results.get("comparison") or {}).get("model_3node_serialized_air_ms")
        if ser_ms is not None:
            pred_ser = float(ser_ms) + t_os_full
            pct_ser = (em3 - pred_ser) / pred_ser * 100.0 if pred_ser > 0 else 0.0
            cmp3_s += f" / ${pred_ser:.2f}$\\,ms serialized (${pct_ser:+.1f}\\%$)"
    else:
        cmp3_s = r"\textit{pending 3-node}"

    if wmd_ax5:
        return [
            f"    \\textbf{{Model vs.\\ Emulation Alignment:}} With \\texttt{{wmediumd}} HE-SU timing ($T_{{\\text{{fixed}}}}=201.5\\,\\mu\\text{{s}}$, A-MPDU), 2-node Full Exchange measures ${em2:.2f}$\\,ms vs.\\ ${pred2:.2f}$\\,ms (${pct2:+.1f}\\%$); 3-node contention gives {cmp3_s}."
        ]
    return [
        f"    \\textbf{{Explaining the Deltas:}} In 2-node runs, \\texttt{{wmediumd}} omits clean $CW_{{\\min}}$ ($67.5\\,\\mu\\text{{s}}$), SIFS+BA ($48\\,\\mu\\text{{s}}$), and HE preamble ($32\\,\\mu\\text{{s}}$), giving $-147.5\\,\\mu\\text{{s}}$/TXOP below model (${pct2:+.1f}\\%$); 3-node serialization yields {cmp3_s}."
    ]


def _replace_optional_marker_block(
    content: str,
    begin_marker: str,
    end_marker: str,
    inner_lines: list[str],
) -> str:
    if begin_marker in content and end_marker in content:
        return _replace_marker_block(content, begin_marker, end_marker, inner_lines)
    return content


def _has_slide_markers(content: str) -> bool:
    has_dual = (
        "% WIFI6_EMUL_TABLE_BEGIN" in content
        and "% WIFI6_EMUL_TABLE_END" in content
        and "% WIFI6_COMPARE_TABLE_BEGIN" in content
        and "% WIFI6_COMPARE_TABLE_END" in content
    )
    has_legacy = "% WIFI6_TABLE_BEGIN" in content and "% WIFI6_TABLE_END" in content
    has_radio_only = (
        "% WIFI6_PARAM_TABLE_BEGIN" in content
        and "% WIFI6_PARAM_TABLE_END" in content
        and "% WIFI6_CHANNEL_BOX_BEGIN" in content
        and "% WIFI6_CHANNEL_BOX_END" in content
    )
    has_airtime = "% WIFI6_AIRTIME_TABLE_BEGIN" in content and "% WIFI6_AIRTIME_TABLE_END" in content
    return has_dual or has_legacy or has_radio_only or has_airtime


def _resolve_slide_marker_file(tex_path: Path) -> Path:
    """Resolve the .tex file containing Wi-Fi 6 slide markers, following \\input{...}."""
    content = tex_path.read_text(encoding="utf-8")
    if _has_slide_markers(content):
        return tex_path

    for match in re.finditer(r"^[^%\n]*\\(?:input|include)\{([^}]+)\}", content, flags=re.MULTILINE):
        inc = match.group(1).strip()
        cand = tex_path.parent / (inc if inc.endswith(".tex") else f"{inc}.tex")
        if cand.is_file() and _has_slide_markers(cand.read_text(encoding="utf-8")):
            return cand

    raise ValueError(
        f"Slide markers (% WIFI6_PARAM_TABLE_*, % WIFI6_EMUL_TABLE_* / "
        f"% WIFI6_COMPARE_TABLE_*, or % WIFI6_TABLE_*) "
        f"not found in {tex_path} or its \\input files"
    )


def update_slides_table(tex_path: Path, results: dict[str, Any]) -> None:
    target_path = _resolve_slide_marker_file(tex_path)
    content = target_path.read_text(encoding="utf-8")
    has_dual = (
        "% WIFI6_EMUL_TABLE_BEGIN" in content
        and "% WIFI6_EMUL_TABLE_END" in content
        and "% WIFI6_COMPARE_TABLE_BEGIN" in content
        and "% WIFI6_COMPARE_TABLE_END" in content
    )
    has_legacy = "% WIFI6_TABLE_BEGIN" in content and "% WIFI6_TABLE_END" in content
    has_radio_only = (
        "% WIFI6_PARAM_TABLE_BEGIN" in content
        and "% WIFI6_PARAM_TABLE_END" in content
        and "% WIFI6_CHANNEL_BOX_BEGIN" in content
        and "% WIFI6_CHANNEL_BOX_END" in content
    )

    updated = content
    if has_dual:
        updated = _replace_marker_block(
            updated,
            "% WIFI6_EMUL_TABLE_BEGIN",
            "% WIFI6_EMUL_TABLE_END",
            _format_emul_table_rows(results),
        )
        updated = _replace_marker_block(
            updated,
            "% WIFI6_COMPARE_TABLE_BEGIN",
            "% WIFI6_COMPARE_TABLE_END",
            _format_compare_table_rows(results),
        )
        updated = _replace_optional_marker_block(
            updated,
            "% WIFI6_PARAM_TABLE_BEGIN",
            "% WIFI6_PARAM_TABLE_END",
            _format_param_table_rows(results),
        )
        updated = _replace_optional_marker_block(
            updated,
            "% WIFI6_CHANNEL_BOX_BEGIN",
            "% WIFI6_CHANNEL_BOX_END",
            _format_channel_box_lines(results),
        )
        updated = _replace_optional_marker_block(
            updated,
            "% WIFI6_CONFIG_BANNER_BEGIN",
            "% WIFI6_CONFIG_BANNER_END",
            _format_config_banner_lines(results),
        )
        updated = _replace_optional_marker_block(
            updated,
            "% WIFI6_COMPARE_NOTE_BEGIN",
            "% WIFI6_COMPARE_NOTE_END",
            _format_compare_note_lines(results),
        )
        updated = _replace_optional_marker_block(
            updated,
            "% WIFI6_AIRTIME_TABLE_BEGIN",
            "% WIFI6_AIRTIME_TABLE_END",
            _format_airtime_table_rows(results),
        )
        updated = _replace_optional_marker_block(
            updated,
            "% WIFI6_AIRTIME_NOTE_BEGIN",
            "% WIFI6_AIRTIME_NOTE_END",
            _format_airtime_note_lines(results),
        )

    elif has_radio_only:
        updated = _replace_marker_block(
            updated,
            "% WIFI6_PARAM_TABLE_BEGIN",
            "% WIFI6_PARAM_TABLE_END",
            _format_param_table_rows(results),
        )
        updated = _replace_marker_block(
            updated,
            "% WIFI6_CHANNEL_BOX_BEGIN",
            "% WIFI6_CHANNEL_BOX_END",
            _format_channel_box_lines(results),
        )
        updated = _replace_optional_marker_block(
            updated,
            "% WIFI6_AIRTIME_TABLE_BEGIN",
            "% WIFI6_AIRTIME_TABLE_END",
            _format_airtime_table_rows(results),
        )
        updated = _replace_optional_marker_block(
            updated,
            "% WIFI6_AIRTIME_NOTE_BEGIN",
            "% WIFI6_AIRTIME_NOTE_END",
            _format_airtime_note_lines(results),
        )
    elif "% WIFI6_AIRTIME_TABLE_BEGIN" in updated and "% WIFI6_AIRTIME_TABLE_END" in updated:
        updated = _replace_marker_block(
            updated,
            "% WIFI6_AIRTIME_TABLE_BEGIN",
            "% WIFI6_AIRTIME_TABLE_END",
            _format_airtime_table_rows(results),
        )
        updated = _replace_optional_marker_block(
            updated,
            "% WIFI6_AIRTIME_NOTE_BEGIN",
            "% WIFI6_AIRTIME_NOTE_END",
            _format_airtime_note_lines(results),
        )

    if has_legacy:
        mode = results.get("mode")
        if mode == "mininet":
            cases = results["loopback"]["cases"]
            mn2 = results["mininet_2node"]["measured"]
            lb_full = cases["full_exchange"]["loopback_exchange_ms_median"]
            mn_full = statistics.median(mn2["full_exchange"]["durations_ms"])
            sv, to, sto, co, mb, cf = (
                cases["summary_vector"],
                cases["transfer_order"],
                cases["signed_transfer_order"],
                cases["confirmation_order"],
                cases["mixed_batch"],
                cases["full_exchange"],
            )
            sv_med = statistics.median(mn2["summary_vector"]["durations_ms"])
            to_med = statistics.median(mn2["transfer_order"]["durations_ms"])
            sto_med = statistics.median(mn2["signed_transfer_order"]["durations_ms"])
            co_med = statistics.median(mn2["confirmation_order"]["durations_ms"])
            mb_med = statistics.median(mn2["mixed_batch"]["durations_ms"])
            legacy_lines = [
                f"    Summary Vector ($k=10$ bundle IDs) & ${_fmt_latex_int(sv['expected_msg_bytes'])}$\\,B & ${sv['model_air_20mhz_us']:.1f}\\,\\mu\\text{{s}}$ & ${sv['model_air_40mhz_us']:.1f}\\,\\mu\\text{{s}}$ & ${sv_med:.2f}$\\,ms (LB ${sv['loopback_exchange_ms_median']:.2f}$) \\\\",
                f"    \\texttt{{TransferOrder}} / \\texttt{{STO}} & ${to['expected_msg_bytes']}$ / ${sto['expected_msg_bytes']}$\\,B & {_fmt_pair_air(to['model_air_20mhz_us'], sto['model_air_20mhz_us'])} & {_fmt_pair_air(to['model_air_40mhz_us'], sto['model_air_40mhz_us'])} & ${to_med:.2f}$/${sto_med:.2f}$\\,ms (0\\,B) \\\\",
                f"    \\texttt{{ConfirmationOrder}} (6 votes) & ${_fmt_latex_int(co['expected_msg_bytes'])}$\\,B & ${co['model_air_20mhz_us']:.1f}\\,\\mu\\text{{s}}$ & ${co['model_air_40mhz_us']:.1f}\\,\\mu\\text{{s}}$ & ${co_med:.2f}$\\,ms (LB ${co['loopback_exchange_ms_median']:.2f}$) \\\\",
                f"    Mixed Batch (\\texttt{{TO + STO + CO}}) & ${_fmt_latex_int(mb['expected_msg_bytes'])}$\\,B & ${mb['model_air_20mhz_us']:.1f}\\,\\mu\\text{{s}}$ & ${mb['model_air_40mhz_us']:.1f}\\,\\mu\\text{{s}}$ & ${mb_med:.2f}$\\,ms (LB ${mb['loopback_exchange_ms_median']:.2f}$) \\\\",
                "    \\midrule",
                f"    \\textbf{{Full Exchange}} (2-node, $k=10$) & $4$ TXOPs & $\\mathbf{{{cf['model_air_20mhz_us']/1000.0:.3f}\\,\\text{{ms}}}}$ & $\\mathbf{{{cf['model_air_40mhz_us']/1000.0:.3f}\\,\\text{{ms}}}}$ & $\\mathbf{{{mn_full:.2f}\\,\\text{{ms}}}}$ (LB ${lb_full:.2f}$) \\\\",
            ]
        else:
            cases = results["cases"]
            sv, to, sto, co, mb, cf = (
                cases["summary_vector"],
                cases["transfer_order"],
                cases["signed_transfer_order"],
                cases["confirmation_order"],
                cases["mixed_batch"],
                cases["full_exchange"],
            )
            legacy_lines = [
                f"    Summary Vector ($k=10$ bundle IDs) & ${_fmt_latex_int(sv['expected_msg_bytes'])}$\\,B & ${sv['model_air_20mhz_us']:.1f}\\,\\mu\\text{{s}}$ & ${sv['model_air_40mhz_us']:.1f}\\,\\mu\\text{{s}}$ & 0\\,B err (${sv['loopback_exchange_ms_median']:.2f}$\\,ms LB) \\\\",
                f"    \\texttt{{TransferOrder}} / \\texttt{{STO}} & ${to['expected_msg_bytes']}$ / ${sto['expected_msg_bytes']}$\\,B & {_fmt_pair_air(to['model_air_20mhz_us'], sto['model_air_20mhz_us'])} & {_fmt_pair_air(to['model_air_40mhz_us'], sto['model_air_40mhz_us'])} & 0\\,B err (${to['loopback_exchange_ms_median']:.2f}$/${sto['loopback_exchange_ms_median']:.2f}$\\,ms LB) \\\\",
                f"    \\texttt{{ConfirmationOrder}} (6 votes) & ${_fmt_latex_int(co['expected_msg_bytes'])}$\\,B & ${co['model_air_20mhz_us']:.1f}\\,\\mu\\text{{s}}$ & ${co['model_air_40mhz_us']:.1f}\\,\\mu\\text{{s}}$ & 0\\,B err (${co['loopback_exchange_ms_median']:.2f}$\\,ms LB) \\\\",
                f"    Mixed Batch (\\texttt{{TO + STO + CO}}) & ${_fmt_latex_int(mb['expected_msg_bytes'])}$\\,B & ${mb['model_air_20mhz_us']:.1f}\\,\\mu\\text{{s}}$ & ${mb['model_air_40mhz_us']:.1f}\\,\\mu\\text{{s}}$ & 0\\,B err (${mb['loopback_exchange_ms_median']:.2f}$\\,ms LB) \\\\",
                "    \\midrule",
                f"    \\textbf{{Full Exchange}} (Persistent TCP, $k=10$) & $4$ TXOPs & $\\mathbf{{{cf['model_air_20mhz_us']/1000.0:.3f}\\,\\text{{ms}}}}$ & $\\mathbf{{{cf['model_air_40mhz_us']/1000.0:.3f}\\,\\text{{ms}}}}$ & 0\\,B err (${cf['loopback_exchange_ms_median']:.2f}$\\,ms LB) \\\\",
            ]
        updated = _replace_marker_block(
            updated, "% WIFI6_TABLE_BEGIN", "% WIFI6_TABLE_END", legacy_lines
        )

    target_path.write_text(updated, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["loopback", "mininet"], default="loopback")
    parser.add_argument("--wifi-mode", choices=["ax2", "ax5", "ax", "g"], default="ax5")
    parser.add_argument("--channel", type=int, default=36)
    parser.add_argument("--bw-mhz", type=int, choices=[20, 40, 80], default=20)
    parser.add_argument("--mcs", type=int, default=7)
    parser.add_argument("--topology", choices=["softap_p2p", "adhoc_calibrated"], default="softap_p2p")
    parser.add_argument("--trials", type=int, default=10)
    parser.add_argument("--summary-k", type=int, default=10)
    parser.add_argument("--output", type=Path, default=ROOT / "results/wifi6_calibration/loopback_baseline.json")
    parser.add_argument("--update-slides", type=Path, default=None, help="Path to main.tex to update Slide 9 table")
    parser.add_argument("--results-json", type=Path, default=None, help="Existing JSON to load when only updating slides")
    parser.add_argument("--mininet-worker-nodes", type=int, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--mininet-worker-out", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.mininet_worker_nodes is not None:
        if os.geteuid() != 0:
            raise SystemExit("Mininet-WiFi worker requires root privileges")
        if args.mininet_worker_out is None:
            raise SystemExit("--mininet-worker-out is required with --mininet-worker-nodes")
        pair_res = _run_mininet_pair_case(
            wifi_mode=args.wifi_mode,
            channel=args.channel,
            bw_mhz=args.bw_mhz,
            mcs=args.mcs,
            topology=args.topology,
            n_nodes=args.mininet_worker_nodes,
            trials=args.trials,
            summary_k=args.summary_k,
        )
        args.mininet_worker_out.write_text(json.dumps(pair_res), encoding="utf-8")
        return 0

    if args.results_json is not None:
        results = json.loads(args.results_json.read_text(encoding="utf-8"))
    elif args.mode == "loopback":
        results = run_loopback_calibration(trials=args.trials, summary_k=args.summary_k)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    else:
        results = run_mininet_calibration(args)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    if args.update_slides is not None:
        update_slides_table(args.update_slides, results)

    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
