#!/usr/bin/env python3
"""Generate split Campaign T tables (L2 MAC vs L7 Payload) and 3-panel correlation figure (PNG-only)."""

from __future__ import annotations
import argparse
from experiments.paths import ROOT, FIGURES_ROOT

import os
import json
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


RESULTS_DIR = ROOT / 'results/btvn_ax5_density_epidemic'
OUT_DIR = FIGURES_ROOT / 'btvn_ax5_density_epidemic'


def load_campaign_t_runs() -> list[dict]:
    rows: list[dict] = []
    for path in sorted((RESULTS_DIR / "t").glob("t_dens_*_seed*/btvn_metrics.json")):
        status = json.loads((path.parent / "btvn_run_status.json").read_text())
        if status["status"] == "PASS":
            rows.append(json.loads(path.read_text()))
    return rows


def _draw_table_png(
    headers: list[str],
    table_rows: list[list[str]],
    auth_vals: list[int],
    title: str,
    out_path: Path,
) -> None:
    fig, ax = plt.subplots(figsize=(12.4, 6.2))
    ax.axis("off")
    ax.set_title(title, fontsize=11.5, fontweight="bold", color="#14213D", pad=8)

    tbl = ax.table(
        cellText=table_rows,
        colLabels=headers,
        loc="center",
        cellLoc="center",
    )
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(8.8)
    tbl.scale(1.0, 1.55)

    band_colors = {8: "#EEF1FF", 16: "#EAF8F7", 24: "#FFF8DE"}
    for (r_idx, c_idx), cell in tbl.get_celld().items():
        cell.set_edgecolor("#CBD5E1")
        cell.set_linewidth(0.7)
        if r_idx == 0:
            cell.set_facecolor("#14213D")
            cell.set_text_props(color="white", fontweight="bold", fontsize=8.6)
        else:
            a_val = auth_vals[r_idx - 1]
            cell.set_facecolor(band_colors.get(a_val, "#FFFFFF"))
            if c_idx in (0, 1, 2):
                cell.set_text_props(fontweight="bold", color="#172033")
            else:
                cell.set_text_props(color="#172033")

    fig.tight_layout()
    fig.savefig(out_path, dpi=300, bbox_inches="tight")
    plt.close(fig)


def generate_split_tables(rows: list[dict]) -> None:
    """Split Campaign T 1.0 tx/s table into L2 MAC table and L7 DTN Payload table (3-seed mean)."""
    by_key: dict[tuple[int, int], list[dict]] = {}
    for r in rows:
        if r.get("payment_rate") == 1.0 and r.get("network_nodes") in (32, 40, 48, 56, 64):
            by_key.setdefault((int(r["network_nodes"]), int(r["authorities"])), []).append(r)

    mac_headers = [
        "Density\n(N)", "Auth\n(A)", "Cert ≤60s\n(%)",
        "L2 MAC TX\n(k frames)", "MAC Retries\n(Ret/TX)",
        "Interf.\nDrops", "L2 MAC Drops\n(Total / % TX)",
    ]
    pay_headers = [
        "Density\n(N)", "Auth\n(A)", "Cert ≤60s\n(%)",
        "Avg Latency\n(s)", "TO / STO\nDeliv. (%)",
        "Exch.\nOK / Fail", "Delivered\nBundles",
    ]

    mac_rows, pay_rows, auth_vals = [], [], []
    for n_nodes, a_val in sorted(by_key):
        rs = by_key[(n_nodes, a_val)]
        dens = n_nodes / 3.2  # 200x160 m = 3.2e4 m^2 -> n / 10^4 m^2
        cert60 = float(np.mean([100.0 * float(r["p_q_60s"]) for r in rs]))

        # L2 MAC metrics (3-seed mean)
        mac_tx = float(np.mean([int(r.get("mac_unicast_tx_frames", 0)) for r in rs]))
        mac_ret = float(np.mean([int(r.get("mac_unicast_tx_retries", 0)) for r in rs]))
        ret_ratio = (mac_ret / mac_tx) if mac_tx > 0 else 0.0
        interf = float(np.mean([int(r.get("mac_rx_interference_drops", 0)) for r in rs]))
        mac_drop = float(np.mean([int(r.get("mac_total_drops", 0)) for r in rs]))
        mac_drop_pct = (100.0 * mac_drop / mac_tx) if mac_tx > 0 else 0.0

        mac_rows.append([
            f"{dens:.1f} ({n_nodes})",
            f"{a_val}",
            f"{cert60:.1f}%",
            f"{mac_tx/1e3:.1f}k",
            f"{mac_ret/1e3:.1f}k ({ret_ratio:.2f})",
            f"{int(round(interf)):,}",
            f"{int(round(mac_drop)):,} ({mac_drop_pct:.2f}%)",
        ])

        # L7 DTN Application Layer metrics (3-seed mean)
        lat_vals = [float(np.mean(r["ttq_samples_s"])) for r in rs if r.get("ttq_samples_s")]
        avg_lat = float(np.mean(lat_vals)) if lat_vals else 0.0
        to_deliv = float(np.mean([
            100.0 * int(r.get("n_to_deliveries", 0)) / max(1, int(r.get("n_created", 1)) * a_val)
            for r in rs
        ]))
        sto_deliv = float(np.mean([
            100.0 * int(r.get("n_sto_deliveries", 0)) / max(1, int(r.get("n_created", 1)) * a_val)
            for r in rs
        ]))
        ex_ok = float(np.mean([int(r.get("dtn_exchanges_ok", 0)) for r in rs]))
        ex_fail = float(np.mean([int(r.get("dtn_exchanges_failed", 0)) for r in rs]))
        deliv_bundles = float(np.mean([
            int(r.get("n_to_deliveries", 0)) + int(r.get("n_sto_deliveries", 0))
            for r in rs
        ]))

        pay_rows.append([
            f"{dens:.1f} ({n_nodes})",
            f"{a_val}",
            f"{cert60:.1f}%",
            f"{avg_lat:.1f} s",
            f"{to_deliv:.0f}% / {sto_deliv:.0f}%",
            f"{int(round(ex_ok)):,} / {int(round(ex_fail)):,}",
            f"{int(round(deliv_bundles)):,}",
        ])
        auth_vals.append(a_val)

    _draw_table_png(
        mac_headers,
        mac_rows,
        auth_vals,
        "Table 1 (L2 Wireless / MAC Layer at 1.0 tx/s, 3-Seed Mean): Frames, Retries & Radio Drops",
        OUT_DIR / "T_compare_auth_mac_table.png",
    )
    _draw_table_png(
        pay_headers,
        pay_rows,
        auth_vals,
        "Table 2 (L7 DTN Application Layer at 1.0 tx/s, 3-Seed Mean): Latency, Deliveries & Peer Exchanges",
        OUT_DIR / "T_compare_auth_payload_table.png",
    )


def generate_correlation_lines_and_heatmap(rows: list[dict]) -> None:
    """Generate (1) side-by-side 1.0 tx/s line plots and (2) 60-run Pearson r correlation heatmap."""
    palette = {8: "#1B2A4A", 16: "#0072B2", 24: "#D55E00"}
    markers = {8: "o", 16: "s", 24: "^"}

    # --- 1. Side-by-side line plots at 1.0 tx/s across Node Density (averaged per (A, N)) ---
    sub = [r for r in rows if r.get("payment_rate") == 1.0]
    fig, axes = plt.subplots(1, 3, figsize=(13.2, 4.1))

    for a_val in (8, 16, 24):
        by_n: dict[int, list[dict]] = {}
        for r in sub:
            if int(r["authorities"]) == a_val:
                by_n.setdefault(int(r["network_nodes"]), []).append(r)
        xs, m_cert, s_cert, m_sto, s_sto, m_conn, s_conn = [], [], [], [], [], [], []
        for n_nodes in sorted(by_n):
            rs = by_n[n_nodes]
            xs.append(n_nodes / 3.2)
            v_cert = [100.0 * float(r["p_q_60s"]) for r in rs]
            v_sto = [100.0 * int(r["n_sto_deliveries"]) / max(1, int(r["n_created"]) * a_val) for r in rs]
            v_conn = [max(1.0, float(r.get("connect_duration_ms_p95") or 1.0)) for r in rs]
            m_cert.append(float(np.mean(v_cert))); s_cert.append(float(np.std(v_cert)))
            m_sto.append(float(np.mean(v_sto))); s_sto.append(float(np.std(v_sto)))
            m_conn.append(float(np.mean(v_conn))); s_conn.append(float(np.std(v_conn)))

        kw = dict(color=palette[a_val], marker=markers[a_val], lw=2.0, ms=6.0, capsize=2.8, capthick=1.0, elinewidth=1.0, label=f"A = {a_val}")
        axes[0].errorbar(xs, m_cert, yerr=s_cert, **kw)
        axes[1].errorbar(xs, m_sto, yerr=s_sto, **kw)
        axes[2].errorbar(xs, m_conn, yerr=s_conn, **kw)

    axes[0].set_ylabel("Certified ≤ 60 s [%]", fontsize=9.5)
    axes[0].set_ylim(-4, 106)
    axes[0].set_title("(a) Timely Certification at 1.0 tx/s", fontsize=10.0, fontweight="bold", color="#14213D")

    axes[1].set_ylabel("Return-Path STO Delivery [%]", fontsize=9.5)
    axes[1].set_ylim(0, 85)
    axes[1].set_title("(b) Return-Path STO Delivery ($r=+0.88$)", fontsize=10.0, fontweight="bold", color="#14213D")

    axes[2].set_yscale("log")
    axes[2].set_ylabel("TCP Connect p95 [ms]", fontsize=9.5)
    axes[2].axhline(100.0, color="#D94A4A", ls=":", lw=1.4, label="100 ms stall")
    axes[2].set_title("(c) MAC/TCP Handshake Stall ($r=-0.84$)", fontsize=10.0, fontweight="bold", color="#14213D")

    for ax in axes:
        ax.set_xlabel(r"Node Density [nodes / $10^4\ \mathrm{m}^2$]", fontsize=9.2)
        ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.35)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    axes[0].legend(loc="lower left", frameon=True, edgecolor="#CBD5E1", facecolor="white", fontsize=8.2)
    axes[2].legend(loc="lower right", frameon=True, edgecolor="#CBD5E1", facecolor="white", fontsize=8.2)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "T_compare_correlations_lines.png", dpi=300, bbox_inches="tight")
    plt.close(fig)

    # --- 2. Annotated Pearson r Correlation Matrix Heatmap across all 60 runs ---
    metric_defs = [
        ("Cert ≤60s", lambda r: 100.0 * float(r["p_q_60s"])),
        ("STO Deliv.", lambda r: 100.0 * int(r["n_sto_deliveries"]) / max(1, int(r["n_created"]) * int(r["authorities"]))),
        ("TO Deliv.", lambda r: 100.0 * int(r["n_to_deliveries"]) / max(1, int(r["n_created"]) * int(r["authorities"]))),
        ("Connect p95", lambda r: float(r.get("connect_duration_ms_p95") or 0.0)),
        ("Exch. OK", lambda r: float(r.get("dtn_exchanges_ok", 0))),
        ("MAC Retries", lambda r: float(r.get("mac_unicast_tx_retries", 0))),
        ("Buf. Evict", lambda r: float(r.get("capacity_drops_total", 0))),
        ("Avg RT Hops", lambda r: float(r.get("avg_roundtrip_hops") or 0.0)),
        ("N×A×λ", lambda r: float(r["network_nodes"]) * float(r["authorities"]) * float(r["payment_rate"])),
    ]
    labels = [m[0] for m in metric_defs]
    mat = np.array([[fn(r) for r in rows] for _, fn in metric_defs], dtype=float)
    corr = np.corrcoef(mat)

    fig, ax = plt.subplots(figsize=(8.0, 6.4))
    im = ax.imshow(corr, cmap="RdBu_r", vmin=-1.0, vmax=1.0, aspect="auto")
    ax.set_xticks(range(len(labels)), labels, rotation=32, ha="right", fontsize=8.8)
    ax.set_yticks(range(len(labels)), labels, fontsize=8.8)
    ax.set_title(f"Campaign T ({len(rows)} Runs, 3 Seeds): Pearson Correlation Matrix", fontsize=11.0, fontweight="bold", color="#14213D", pad=10)

    for i in range(len(labels)):
        for j in range(len(labels)):
            val = corr[i, j]
            txt_col = "white" if abs(val) > 0.55 else "#172033"
            ax.text(j, i, f"{val:+.2f}", ha="center", va="center", fontsize=8.0, fontweight="bold", color=txt_col)

    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    cbar.set_label("Pearson Correlation r", fontsize=9.0)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "T_compare_correlation_heatmap.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def generate_latency_and_goodput_figures(rows: list[dict]) -> None:
    """Generate 3-seed Average Latency and Timely Certified Goodput figures across density, auth, & rate."""
    rate_defs = [
        (0.5, "0.5/s", "#5B657A", "v", ":"),
        (1.0, "1/s", "#1B2A4A", "o", "-"),
        (2.0, "2/s", "#0072B2", "s", "-"),
        (5.0, "5/s", "#D55E00", "^", "-."),
    ]

    def _collect(a_val: int, rate: float, metric_fn):
        by_n: dict[int, list[float]] = {}
        for r in rows:
            if int(r["authorities"]) == a_val and float(r["payment_rate"]) == rate:
                v = metric_fn(r)
                if v is not None:
                    by_n.setdefault(int(r["network_nodes"]), []).append(v)
        xs = [n / 3.2 for n in sorted(by_n)]
        ms = [float(np.mean(by_n[n])) for n in sorted(by_n)]
        ss = [float(np.std(by_n[n])) for n in sorted(by_n)]
        return xs, ms, ss

    def _avg_lat_s(r: dict) -> float | None:
        s = r.get("ttq_samples_s")
        return float(np.mean(s)) if s else None

    def _goodput_tps(r: dict) -> float:
        return float(r.get("n_certified_60s", 0)) / 60.0

    def _unconfirmed_pct(r: dict) -> float | None:
        created = int(r.get("n_created") or 0)
        return 100.0 * (created - int(r.get("n_certified_60s") or 0)) / created if created else None

    def _unaccepted_pct(r: dict) -> float | None:
        created = int(r.get("n_created") or 0)
        return 100.0 * (created - int(r.get("n_accepted") or 0)) / created if created else None

    def _density_ticks(a_val: int) -> list[float]:
        return sorted({int(r["network_nodes"]) / 3.2 for r in rows
                       if int(r["authorities"]) == a_val})

    def _plot_rates(ax, a_val: int, metric_fn) -> None:
        for rate, lbl, col, mk, ls in rate_defs:
            xs, ms, ss = _collect(a_val, rate, metric_fn)
            if xs:
                ax.errorbar(xs, ms, yerr=ss, color=col, marker=mk, ls=ls,
                            lw=1.9, ms=5.8, capsize=2.6, capthick=1.0,
                            elinewidth=1.0, label=lbl)
        ax.set_xticks(_density_ticks(a_val))
        ax.tick_params(axis="x", labelrotation=45)
        ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.35)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    # Individual A={8,16,24} Average Latency figures
    for a_val in (8, 16, 24):
        fig, (ax, fail_ax, end_ax) = plt.subplots(3, 1, figsize=(7.1, 8.6), sharex=True)
        _plot_rates(ax, a_val, _avg_lat_s)
        ax.tick_params(axis="x", labelbottom=False)
        ax.axhline(60.0, color="#D94A4A", ls="--", lw=1.2, label="60 s deadline")
        ax.set_ylabel("Mean latency of confirmed payments [s]")
        ax.set_ylim(0, 72)
        ax.legend(loc="upper left", fontsize=8.2, ncol=2)
        _plot_rates(fail_ax, a_val, _unconfirmed_pct)
        fail_ax.tick_params(axis="x", labelbottom=False)
        fail_ax.set_ylim(0, 105)
        fail_ax.set_ylabel("Unconfirmed within 60 s [%]")
        _plot_rates(end_ax, a_val, _unaccepted_pct)
        end_ax.set_ylim(0, 105)
        end_ax.set_ylabel("Not accepted by run end [%]")
        end_ax.set_xlabel(rf"Node density [nodes / $10^4\ \mathrm{{m}}^2$] ($A={a_val}$)")
        end_ax.tick_params(axis="x", labelbottom=True)
        fig.tight_layout()
        fig.savefig(OUT_DIR / f"T_A{a_val}_avg_latency_vs_density.png", dpi=300, bbox_inches="tight")
        plt.close(fig)

    # Side-by-side 3-panel Average Latency & Goodput figures
    for fname, metric_fn, ylabel, title, ylim, add_60 in (
        ("T_compare_goodput_vs_density.png", _goodput_tps,
         "Timely Certified Goodput (≤ 60 s) [tx/s]",
         "Timely Certified Goodput Across Density, Committee Size & Offered Rate (3 Seeds)",
         (0, 3.8), False),
    ):
        fig, axes = plt.subplots(1, 3, figsize=(13.2, 4.15), sharey=True)
        for ax, a_val in zip(axes, (8, 16, 24)):
            _plot_rates(ax, a_val, metric_fn)
            if add_60:
                ax.axhline(60.0, color="#D94A4A", ls="--", lw=1.2, label="T = 60 s")
            ax.set_title(f"A = {a_val} Authorities", fontsize=10.2, fontweight="bold", color="#14213D")
            ax.set_xlabel(r"Node Density [nodes / $10^4\ \mathrm{m}^2$]", fontsize=9.2)
            ax.set_ylim(*ylim)
            ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.35)
            ax.spines["top"].set_visible(False)
            ax.spines["right"].set_visible(False)
        axes[0].set_ylabel(ylabel, fontsize=9.5)
        axes[0].legend(loc="upper left" if add_60 else "upper right", frameon=True,
                       edgecolor="#CBD5E1", facecolor="white", fontsize=8.0, ncol=2)
        fig.suptitle(title, fontsize=11.0, fontweight="bold", color="#14213D", y=1.02)
        fig.tight_layout()
        fig.savefig(OUT_DIR / fname, dpi=300, bbox_inches="tight")
        plt.close(fig)

    fig, axes = plt.subplots(3, 3, figsize=(14.5, 9.5), sharey="row")
    for col, a_val in enumerate((8, 16, 24)):
        top, middle, bottom = axes[:, col]
        _plot_rates(top, a_val, _avg_lat_s)
        top.tick_params(axis="x", labelbottom=False)
        top.axhline(60, color="#D94A4A", ls="--", lw=1.2)
        top.set_ylim(0, 72)
        top.set_title(f"A = {a_val} authorities")
        _plot_rates(middle, a_val, _unconfirmed_pct)
        middle.tick_params(axis="x", labelbottom=False)
        middle.set_ylim(0, 105)
        _plot_rates(bottom, a_val, _unaccepted_pct)
        bottom.set_ylim(0, 105)
        bottom.set_xlabel(r"Density [nodes / $10^4\ \mathrm{m}^2$]")
        bottom.tick_params(axis="x", labelbottom=True)
    axes[0, 0].set_ylabel("Confirmed latency [s]")
    axes[1, 0].set_ylabel("Unconfirmed within 60 s [%]")
    axes[2, 0].set_ylabel("Not accepted by run end [%]")
    axes[0, 0].legend(loc="upper left", fontsize=8, ncol=2)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "T_compare_avg_latency_vs_density.png", dpi=300, bbox_inches="tight")
    plt.close(fig)

    data_path = OUT_DIR / "source_tables/latency_per_seed.csv"
    data_path.parent.mkdir(parents=True, exist_ok=True)
    fields = ("authorities", "clients", "network_nodes", "density_nodes_per_10000_m2",
              "payment_rate", "seed", "n_created", "n_certified_60s", "n_accepted",
              "mean_confirmed_latency_s", "unconfirmed_60s_pct", "unaccepted_run_end_pct")
    with data_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for r in rows:
            writer.writerow({
                "authorities": r["authorities"], "clients": r["clients"],
                "network_nodes": r["network_nodes"],
                "density_nodes_per_10000_m2": int(r["network_nodes"]) / 3.2,
                "payment_rate": r["payment_rate"], "seed": r["seed"],
                "n_created": r.get("n_created"),
                "n_certified_60s": r.get("n_certified_60s"),
                "n_accepted": r.get("n_accepted"),
                "mean_confirmed_latency_s": _avg_lat_s(r),
                "unconfirmed_60s_pct": _unconfirmed_pct(r),
                "unaccepted_run_end_pct": _unaccepted_pct(r),
            })




def main() -> int:
    global RESULTS_DIR, OUT_DIR
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=RESULTS_DIR)
    parser.add_argument('--output-dir',type=Path,default=FIGURES_ROOT / 'report_slides')
    args=parser.parse_args()
    RESULTS_DIR=args.root
    OUT_DIR=args.output_dir

    rows = load_campaign_t_runs()
    if not rows:
        raise RuntimeError(f"No Campaign T runs found in {RESULTS_DIR}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    generate_split_tables(rows)
    generate_correlation_lines_and_heatmap(rows)
    generate_latency_and_goodput_figures(rows)
    print(f"Generated Campaign T publication outputs from {len(rows)} runs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

