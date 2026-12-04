#!/usr/bin/env python3
"""Analyze Campaign T (216 runs) collisions, mid-contact exchange aborts, and Wi-Fi 6 airtime gap."""

from __future__ import annotations
import argparse

import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


from experiments.paths import ROOT, FIGURES_ROOT
RESULTS_DIR = ROOT / "results" / "btvn_ax5_density_epidemic" / "t"
OUT_DIR = FIGURES_ROOT / "campaign_t" / "wifi6_validation"

# Single-link Wi-Fi 6 (ax5: 20 MHz, MCS 7, 86.0 Mb/s) exchange constants from wifi6_and_scheduling.tex
WIFI6_EXCHANGE_MS_2NODE = 1.214
WIFI6_EXCHANGE_MS_3NODE_BIANCHI = 1.561
BIANCHI_PC_3NODE = 0.178

PHASE_KEYS = ("connect", "sv_recv", "batch_send", "batch_recv", "ack_recv")


def _load_runs() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for metrics_path in sorted(RESULTS_DIR.glob("t_dens_*_seed*/btvn_metrics.json")):
        data = json.loads(metrics_path.read_text(encoding="utf-8"))
        rows.append(data)
    if len(rows) != 216:
        print(f"WARNING: expected 216 Campaign T runs, found {len(rows)} in {RESULTS_DIR}")
    return rows


def _extract_row_metrics(r: dict[str, Any]) -> dict[str, float]:
    n_nodes = float(r["network_nodes"])
    a_val = float(r["authorities"])
    rate = float(r["payment_rate"])
    mac_tx = float(r.get("mac_unicast_tx_frames", 0))
    ht_overlaps = float(r.get("mac_hidden_terminal_overlaps", 0))
    retries = float(r.get("mac_unicast_tx_retries", 0))
    interf_drops = float(r.get("mac_rx_interference_drops", 0))
    per_drops = float(r.get("mac_rx_per_drops", 0))
    noack_drops = float(r.get("mac_unicast_tx_failed", 0))
    total_mac_drops = float(r.get("mac_total_drops", 0))

    ev = r.get("transport_events", {})
    ph = r.get("transport_failure_phases", {})
    def_r = r.get("exchange_deferred_reasons", {})

    ex_ok = float(r.get("dtn_exchanges_ok", ev.get("exchange", 0)))
    contact_missed = float(ev.get("contact_missed", 0))
    ex_failed = float(r.get("dtn_exchanges_failed", ev.get("exchange_failed", 0)))
    total_attempts = ex_ok + contact_missed + ex_failed
    abort_pct = 100.0 * (contact_missed + ex_failed) / total_attempts if total_attempts > 0 else 0.0
    ex_deferred = float(ev.get("exchange_deferred", 0)) + float(ev.get("incoming_exchange_deferred", 0))

    p_connect = float(ph.get("contact_missed:connect", 0)) + float(ph.get("exchange_failed:connect", 0))
    p_sv = float(ph.get("contact_missed:sv_recv", 0)) + float(ph.get("exchange_failed:sv_recv", 0))
    p_bsend = float(ph.get("contact_missed:batch_send", 0)) + float(ph.get("exchange_failed:batch_send", 0))
    p_brecv = float(ph.get("contact_missed:batch_recv", 0)) + float(ph.get("exchange_failed:batch_recv", 0))
    p_ack = float(ph.get("contact_missed:ack_recv", 0)) + float(ph.get("exchange_failed:ack_recv", 0))

    ex_med_ms = float(r.get("exchange_duration_ms_median") or 0.0)
    ex_p95_ms = float(r.get("exchange_duration_ms_p95") or 0.0)
    conn_p95_ms = float(r.get("connect_duration_ms_p95") or 0.0)

    return {
        "authorities": a_val,
        "network_nodes": n_nodes,
        "density": n_nodes / 3.2,
        "payment_rate": rate,
        "cert_60s_pct": 100.0 * float(r.get("p_q_60s", 0.0)),
        "mac_tx": mac_tx,
        "ht_overlaps": ht_overlaps,
        "overlaps_per_100_tx": (100.0 * ht_overlaps / mac_tx) if mac_tx > 0 else 0.0,
        "mac_retries": retries,
        "retry_ratio": (retries / mac_tx) if mac_tx > 0 else 0.0,
        "interf_drops": interf_drops,
        "per_drops": per_drops,
        "noack_drops": noack_drops,
        "total_mac_drops": total_mac_drops,
        "ex_ok": ex_ok,
        "contact_missed": contact_missed,
        "ex_failed": ex_failed,
        "ex_aborts_total": contact_missed + ex_failed,
        "abort_rate_pct": abort_pct,
        "ex_deferred": ex_deferred,
        "def_workers": float(def_r.get("max_scheduled_workers_reached", 0)),
        "def_inbound": float(def_r.get("max_inbound_exchanges_reached", 0)),
        "phase_connect": p_connect,
        "phase_sv_recv": p_sv,
        "phase_batch_send": p_bsend,
        "phase_batch_recv": p_brecv,
        "phase_ack_recv": p_ack,
        "capacity_drops": float(r.get("capacity_drops_total", 0)),
        "dup_sup_drops": float(r.get("dtn_bundle_ttl_or_dup_drops", 0)),
        "ex_med_ms": ex_med_ms,
        "ex_p95_ms": ex_p95_ms,
        "conn_p95_ms": conn_p95_ms,
        "inflation_med_vs_wifi6": ex_med_ms / WIFI6_EXCHANGE_MS_2NODE if ex_med_ms > 0 else 0.0,
    }


def _aggregate(extracted: list[dict[str, float]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[int, int, float], list[dict[str, float]]] = defaultdict(list)
    for row in extracted:
        grouped[(int(row["authorities"]), int(row["network_nodes"]), float(row["payment_rate"]))].append(row)

    metric_names = [
        k for k in extracted[0].keys() if k not in ("authorities", "network_nodes", "density", "payment_rate")
    ]
    summary: list[dict[str, Any]] = []
    for (a_val, n_nodes, rate) in sorted(grouped):
        rs = grouped[(a_val, n_nodes, rate)]
        rec: dict[str, Any] = {
            "authorities": a_val,
            "network_nodes": n_nodes,
            "density_per_10k_m2": round(n_nodes / 3.2, 2),
            "payment_rate_tps": rate,
            "n_seeds": len(rs),
        }
        for m in metric_names:
            vals = [x[m] for x in rs]
            rec[f"{m}_mean"] = float(np.mean(vals))
            rec[f"{m}_std"] = float(np.std(vals))
        summary.append(rec)
    return summary


def _write_csv_and_md(summary: list[dict[str, Any]], total_runs: int) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = OUT_DIR / "campaign_t_wifi6_validation.csv"
    fieldnames = list(summary[0].keys())
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(summary)

    md_path = OUT_DIR / "campaign_t_wifi6_validation.md"
    r1 = [r for r in summary if abs(r["payment_rate_tps"] - 1.0) < 1e-9]
    lines = [
        f"# Campaign T Wi-Fi 6 Collisions, Contact Aborts & Airtime Gap ({total_runs} Runs, 3 Seeds)",
        "",
        "Reference single-link Wi-Fi 6 (`ax5`, 20 MHz, MCS 7, 86.0 Mb/s) formula values:",
        f"- 2-node 4-TXOP exchange: `{WIFI6_EXCHANGE_MS_2NODE:.3f} ms`",
        f"- 3-node saturated Bianchi bound (`p_c = {BIANCHI_PC_3NODE:.3f}`): `{WIFI6_EXCHANGE_MS_3NODE_BIANCHI:.3f} ms`",
        f"- Buffer evictions across all 216 Campaign T runs (`capacity_drops_total`, `max_store_bundles = 1024`): "
        f"`{int(sum(r['capacity_drops_mean'] * r['n_seeds'] for r in summary)):,}`.",
        "",
        "## 1.0 tx/s Summary Across Density & Committee Size (3-Seed Means)",
        "",
        "| A | N | Dens | Cert <=60s | HT Overlaps | Ret/TX | MAC Drops (NoACK/Intf/PER) | Exch OK | Aborts (Miss+Fail, %) | Phases (Conn/SV/BSend/BRecv/Ack) | Exch Med (ms) | Exch p95 (ms) | Conn p95 (ms) | Med/1.214ms |",
        "|---:|---:|---:|---:|---:|---:|---|---:|---:|---|---:|---:|---:|---:|",
    ]
    for r in r1:
        phases = (
            f"{r['phase_connect_mean']:.0f}/{r['phase_sv_recv_mean']:.0f}/"
            f"{r['phase_batch_send_mean']:.0f}/{r['phase_batch_recv_mean']:.0f}/{r['phase_ack_recv_mean']:.0f}"
        )
        drops = (
            f"{r['noack_drops_mean']:.0f}/{r['interf_drops_mean']:.0f}/{r['per_drops_mean']:.0f}"
        )
        lines.append(
            f"| {r['authorities']} | {r['network_nodes']} | {r['density_per_10k_m2']:.1f} | "
            f"{r['cert_60s_pct_mean']:.1f}% | {r['ht_overlaps_mean']:,.0f} | {r['retry_ratio_mean']:.3f} | "
            f"{drops} | {r['ex_ok_mean']:,.0f} | {r['ex_aborts_total_mean']:,.0f} ({r['abort_rate_pct_mean']:.1f}%) | "
            f"{phases} | {r['ex_med_ms_mean']:.1f} | {r['ex_p95_ms_mean']:.0f} | "
            f"{r['conn_p95_ms_mean']:.1f} | {r['inflation_med_vs_wifi6_mean']:.1f}x |"
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _plot_collisions(summary: list[dict[str, Any]]) -> None:
    r1 = [r for r in summary if abs(r["payment_rate_tps"] - 1.0) < 1e-9]
    fig, axes = plt.subplots(2, 3, figsize=(13.5, 6.8), sharex="col", sharey="row")
    auths = (8, 16, 24)

    for col, a_val in enumerate(auths):
        sub = sorted([r for r in r1 if r["authorities"] == a_val], key=lambda x: x["network_nodes"])
        xs = np.arange(len(sub))
        xlabels = [f"{r['density_per_10k_m2']:.1f}\n(N={r['network_nodes']})" for r in sub]

        # Top row: Hidden-terminal overlaps (bars, left) + Retry ratio (line, right)
        ax_top = axes[0, col]
        ht_k = [r["ht_overlaps_mean"] / 1e3 for r in sub]
        ht_k_std = [r["ht_overlaps_std"] / 1e3 for r in sub]
        bars = ax_top.bar(xs, ht_k, yerr=ht_k_std, width=0.52, color="#CBD5E1", edgecolor="#475569",
                          capsize=2.5, label="HT overlaps (k)")
        ax_top.set_title(f"A = {a_val} Authorities (1.0 tx/s)", fontsize=10.5, fontweight="bold", color="#14213D")
        ax_top.set_ylim(0, 52)
        ax_top.grid(True, axis="y", linestyle="--", linewidth=0.5, alpha=0.35)
        ax_top.spines["top"].set_visible(False)

        ax_r = ax_top.twinx()
        ret = [r["retry_ratio_mean"] for r in sub]
        ret_std = [r["retry_ratio_std"] for r in sub]
        l1 = ax_r.errorbar(xs, ret, yerr=ret_std, color="#1D4ED8", marker="o", lw=2.0, ms=5.5,
                           capsize=2.5, label="Retry ratio (Ret/TX)")
        l2 = ax_r.axhline(BIANCHI_PC_3NODE, color="#DC2626", ls="--", lw=1.3,
                          label=f"3-node Bianchi p_c={BIANCHI_PC_3NODE:.3f}")
        ax_r.set_ylim(0, 0.30)
        if col < 2:
            ax_r.set_yticklabels([])
        else:
            ax_r.set_ylabel("L2 Retry Ratio (Ret / TX)", fontsize=9.2, color="#1D4ED8")
        ax_r.spines["top"].set_visible(False)
        if col == 0:
            ax_top.set_ylabel("Hidden-Terminal Overlaps [k]", fontsize=9.2, color="#334155")
            handles = [bars, l1, l2]
            labels = ["HT overlaps (k)", "Retry ratio (Ret/TX)", f"Bianchi 3-node p_c={BIANCHI_PC_3NODE:.3f}"]
            ax_top.legend(handles, labels, loc="upper left", fontsize=7.6, frameon=True,
                          facecolor="white", edgecolor="#CBD5E1")

        # Bottom row: L2 MAC Drop Components (No-ACK, Interference, PER)
        ax_bot = axes[1, col]
        noack = np.array([r["noack_drops_mean"] / 1e3 for r in sub])
        interf = np.array([r["interf_drops_mean"] / 1e3 for r in sub])
        per = np.array([r["per_drops_mean"] / 1e3 for r in sub])
        ax_bot.bar(xs, noack, width=0.52, color="#EA580C", label="No-ACK TX drops")
        ax_bot.bar(xs, interf, bottom=noack, width=0.52, color="#0284C7", label="RX interference drops")
        ax_bot.bar(xs, per, bottom=noack + interf, width=0.52, color="#64748B", label="Channel PER drops")
        ax_bot.set_xticks(xs, xlabels, fontsize=7.8)
        ax_bot.set_xlabel(r"Node Density [nodes / $10^4\ \mathrm{m}^2$]", fontsize=9.0)
        ax_bot.set_ylim(0, 6.2)
        ax_bot.grid(True, axis="y", linestyle="--", linewidth=0.5, alpha=0.35)
        ax_bot.spines["top"].set_visible(False)
        ax_bot.spines["right"].set_visible(False)
        if col == 0:
            ax_bot.set_ylabel("L2 MAC Frame Drops [k]", fontsize=9.2)
            ax_bot.legend(loc="upper left", fontsize=7.8, frameon=True, facecolor="white", edgecolor="#CBD5E1")

    fig.suptitle("Campaign T L2 Wireless Collisions & Drop Causes (1.0 tx/s, 3-Seed Mean)",
                 fontsize=11.5, fontweight="bold", color="#14213D", y=0.99)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "T_wifi6_collisions_vs_density.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def _plot_contact_aborts_by_phase(summary: list[dict[str, Any]]) -> None:
    r1 = [r for r in summary if abs(r["payment_rate_tps"] - 1.0) < 1e-9]
    fig, axes = plt.subplots(1, 3, figsize=(13.6, 4.4), sharey=True)
    phase_spec = [
        ("phase_connect_mean", "1. TCP connect", "#334155"),
        ("phase_sv_recv_mean", "2. SV exchange", "#0284C7"),
        ("phase_batch_send_mean", "3a. Batch send", "#0D9488"),
        ("phase_batch_recv_mean", "3b. Batch recv", "#D97706"),
        ("phase_ack_recv_mean", "4. Exchange ACK", "#DC2626"),
    ]

    for col, a_val in enumerate((8, 16, 24)):
        sub = sorted([r for r in r1 if r["authorities"] == a_val], key=lambda x: x["network_nodes"])
        xs = np.arange(len(sub))
        xlabels = [f"{r['density_per_10k_m2']:.1f}\n(N={r['network_nodes']})" for r in sub]
        ax = axes[col]

        bottom = np.zeros(len(sub))
        bar_handles = []
        for key, lbl, color in phase_spec:
            vals = np.array([r[key] for r in sub])
            b = ax.bar(xs, vals, bottom=bottom, width=0.54, color=color, label=lbl)
            bar_handles.append(b)
            bottom += vals

        ax.set_title(f"A = {a_val} Authorities (1.0 tx/s)", fontsize=10.3, fontweight="bold", color="#14213D")
        ax.set_xticks(xs, xlabels, fontsize=7.6)
        ax.set_xlabel(r"Node Density [nodes / $10^4\ \mathrm{m}^2$]", fontsize=9.0)
        ax.set_ylim(0, 4100)
        ax.grid(True, axis="y", linestyle="--", linewidth=0.5, alpha=0.35)
        ax.spines["top"].set_visible(False)

        ax_r = ax.twinx()
        abort_pct = [r["abort_rate_pct_mean"] for r in sub]
        abort_std = [r["abort_rate_pct_std"] for r in sub]
        l_ab = ax_r.errorbar(xs, abort_pct, yerr=abort_std, color="#111827", marker="D", lw=1.9,
                             ms=5.0, ls="-", capsize=2.5, label="Abort rate (%)")
        ax_r.set_ylim(0, 82)
        if col < 2:
            ax_r.set_yticklabels([])
        else:
            ax_r.set_ylabel("Exchange Abort Rate [%]", fontsize=9.2, color="#111827")
        ax_r.spines["top"].set_visible(False)

        if col == 0:
            ax.set_ylabel("Aborted Exchanges (Miss + Fail)", fontsize=9.2)
            ax.legend(bar_handles + [l_ab], [lbl for _, lbl, _ in phase_spec] + ["Abort rate (%)"],
                      loc="upper left", fontsize=7.4, ncol=2, frameon=True,
                      facecolor="white", edgecolor="#CBD5E1")

    fig.suptitle("Campaign T Mid-Contact / Exchange Aborts Mapped to 4-Stage Wi-Fi 6 Protocol (1.0 tx/s)",
                 fontsize=11.3, fontweight="bold", color="#14213D", y=1.01)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "T_wifi6_contact_aborts_by_phase.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def _plot_airtime_vs_exchange_duration(summary: list[dict[str, Any]]) -> None:
    r1 = [r for r in summary if abs(r["payment_rate_tps"] - 1.0) < 1e-9]
    fig, axes = plt.subplots(1, 3, figsize=(13.6, 4.4), sharey=True)

    for col, a_val in enumerate((8, 16, 24)):
        sub = sorted([r for r in r1 if r["authorities"] == a_val], key=lambda x: x["network_nodes"])
        xs = np.array([r["density_per_10k_m2"] for r in sub])
        ax = axes[col]

        ex_p95 = [max(0.5, r["ex_p95_ms_mean"]) for r in sub]
        conn_p95 = [max(0.5, r["conn_p95_ms_mean"]) for r in sub]
        ex_med = [max(0.5, r["ex_med_ms_mean"]) for r in sub]

        ax.errorbar(xs, ex_p95, yerr=[r["ex_p95_ms_std"] for r in sub], color="#B91C1C",
                    marker="^", lw=2.0, ms=5.8, capsize=2.5, label="Exchange p95 [ms]")
        ax.errorbar(xs, conn_p95, yerr=[r["conn_p95_ms_std"] for r in sub], color="#D97706",
                    marker="s", lw=1.8, ms=5.2, capsize=2.5, ls="-.", label="TCP connect p95 [ms]")
        ax.errorbar(xs, ex_med, yerr=[r["ex_med_ms_std"] for r in sub], color="#1D4ED8",
                    marker="o", lw=2.0, ms=5.5, capsize=2.5, label="Exchange median [ms]")

        ax.axhline(WIFI6_EXCHANGE_MS_2NODE, color="#15803D", ls="--", lw=1.6,
                   label=f"Wi-Fi 6 formula (2-node): {WIFI6_EXCHANGE_MS_2NODE:.3f} ms")
        ax.axhline(WIFI6_EXCHANGE_MS_3NODE_BIANCHI, color="#0F766E", ls=":", lw=1.4,
                   label=f"Bianchi 3-node bound: {WIFI6_EXCHANGE_MS_3NODE_BIANCHI:.3f} ms")
        ax.axhline(3000.0, color="#64748B", ls="--", lw=1.1, label="Connect timeout (3,000 ms)")

        ax.set_yscale("log")
        ax.set_ylim(0.7, 12000)
        ax.set_title(f"A = {a_val} Authorities (1.0 tx/s)", fontsize=10.3, fontweight="bold", color="#14213D")
        ax.set_xlabel(r"Node Density [nodes / $10^4\ \mathrm{m}^2$]", fontsize=9.0)
        ax.set_xticks(xs)
        ax.tick_params(axis="x", labelrotation=35)
        ax.grid(True, which="both", linestyle="--", linewidth=0.45, alpha=0.35)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

        if col == 0:
            ax.set_ylabel("Duration [ms] (log scale)", fontsize=9.2)
            ax.legend(loc="lower right", bbox_to_anchor=(0.99, 0.08), fontsize=7.2,
                      frameon=True, facecolor="white", edgecolor="#CBD5E1")

    fig.suptitle("Single-Link Wi-Fi 6 Formula (1.214 ms) vs. Live Campaign T Exchange Durations (1.0 tx/s)",
                 fontsize=11.3, fontweight="bold", color="#14213D", y=1.01)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "T_wifi6_airtime_vs_exchange_duration.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    global RESULTS_DIR, OUT_DIR
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=RESULTS_DIR)
    parser.add_argument('--output-dir',type=Path,default=FIGURES_ROOT / 'report_slides/legacy_radio')
    args=parser.parse_args()
    RESULTS_DIR=args.root
    OUT_DIR=args.output_dir

    runs = _load_runs()
    extracted = [_extract_row_metrics(r) for r in runs]
    summary = _aggregate(extracted)
    _write_csv_and_md(summary, len(runs))
    _plot_collisions(summary)
    _plot_contact_aborts_by_phase(summary)
    _plot_airtime_vs_exchange_duration(summary)
    print(f"Analyzed {len(runs)} Campaign T runs -> {OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
