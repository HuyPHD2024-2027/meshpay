#!/usr/bin/env python3
"""Update Contribution 2 slide figures and tables from a BTVN suite results directory."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re
import shutil
import statistics
import sys
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.plot_btvn_liveness_line_figures import (
    apply_pub_style,
    generate_c2_packet_drop_table,
    generate_campaign_t_hops_and_drops,
    generate_l1a_uniform_mobility,
    generate_l1b_mixed_mobility,
    generate_l2a_storage_and_bandwidth,
    generate_l2b_load_mobility_ceiling,
    generate_l3_byzantine_placement,
    generate_l3b_byzantine_authorities_and_joint,
    generate_l4_compounding_conditions,
    generate_l5_scalability,
    generate_l6_quorum_weight_accumulation,
    generate_l7_throughput_vs_nodes_and_tx,
    generate_l8_roundtrip_hops,
    load_btvn_suite_runs,
)

DEFAULT_SLIDES_DIR = Path("/home/huydq/PHD2024-2027/Latex/Presentations/Second_Year_PHD_Report_Slides")

FIGURE_STEMS = (
    "L1a_mobility_uniform_survival",
    "L1b_mobility_mixed_survival",
    "L2a_capacity_storage_and_bandwidth",
    "L2b_load_mobility_ceiling",
    "L3_byzantine_relays_and_authorities",
    "L3b_byzantine_authorities_and_joint",
    "L4_three_condition_interaction",
    "L5_node_scalability",
    "L6_quorum_weight_accumulation",
    "L7_throughput_vs_nodes_and_tx",
    "L7a_deadline60s_vs_nodes",
    "L8_roundtrip_hops_scaling",
    "L8a_avg_hops_vs_nodes",
    "L9a_mac_drops_vs_nodes",
    "L9c_payload_drops_vs_nodes",
)


def _replace_marker_block(
    content: str,
    begin_marker: str,
    end_marker: str,
    inner_lines: list[str],
) -> str:
    if begin_marker not in content or end_marker not in content:
        return content
    block = "\n".join([begin_marker, *inner_lines, end_marker])
    pattern = re.compile(
        re.escape(begin_marker) + r".*?" + re.escape(end_marker),
        flags=re.DOTALL,
    )
    return pattern.sub(lambda _m: block, content, count=1)


def _mean_metric(rows: list[dict[str, Any]], key: str) -> float | None:
    vals = [float(r[key]) for r in rows if r.get(key) is not None]
    return statistics.mean(vals) if vals else None


def _uncert_at_t(rows: list[dict[str, Any]], cutoff_s: float) -> float | None:
    vals = []
    for r in rows:
        deltas = r.get("duration_deltas") or []
        if not deltas:
            continue
        vals.append(100.0 * sum(1 for dt, ok in deltas if not (ok and dt <= cutoff_s)) / len(deltas))
    return statistics.mean(vals) if vals else None


def _format_l1a_note(suite: dict[str, list[dict[str, Any]]]) -> list[str] | None:
    low, high = suite.get("m_low", []), suite.get("m_high", [])
    if not low or not high:
        return None
    u_low_10 = _uncert_at_t(low, 10.0)
    u_low_120 = _uncert_at_t(low, 120.0)
    u_high_60 = _uncert_at_t(high, 60.0)
    u_high_120 = _uncert_at_t(high, 120.0)
    if None in (u_low_10, u_low_120, u_high_60, u_high_120):
        return None
    return [
        f"    \\textbf{{Speed Tradeoff:}} Slow nodes finish quickly early on (\\textbf{{{u_low_10:.1f}\\%}} unfinished at $10$\\,s) but leave \\textbf{{{u_low_120:.1f}\\%}} stuck; fast nodes reach peers by $120$\\,s (\\textbf{{{u_high_120:.1f}\\%}} left) vs.\\ \\textbf{{{u_high_60:.1f}\\%}} unfinished at $60$\\,s.}}"
    ]


def _format_l1b_note(suite: dict[str, list[dict[str, Any]]]) -> list[str] | None:
    mixed = suite.get("m_mixed_bimodal", [])
    s_auth = suite.get("m_static_auth_mobile_client", [])
    f_auth = suite.get("m_fast_auth_slow_client", [])
    if not mixed or not s_auth or not f_auth:
        return None
    u_mix_120 = _uncert_at_t(mixed, 120.0)
    u_sa_60 = _uncert_at_t(s_auth, 60.0)
    u_fa_60 = _uncert_at_t(f_auth, 60.0)
    if None in (u_mix_120, u_sa_60, u_fa_60):
        return None
    done_mix = max(0.0, 100.0 - u_mix_120)
    return [
        f"    \\textbf{{Best of Both Worlds:}} Mixing $50\\%$ slow + $50\\%$ fast nodes finishes \\textbf{{{done_mix:.1f}\\%}} of payments by $120$\\,s (\\textbf{{{u_mix_120:.1f}\\%}} stuck); keeping authorities slower beats fast-moving authorities at $60$\\,s (\\textbf{{{u_sa_60:.1f}\\%}} vs.\\ \\textbf{{{u_fa_60:.1f}\\%}} unfinished).}}"
    ]


def _format_l2a_note(suite: dict[str, list[dict[str, Any]]]) -> list[str] | None:
    s8, bw1 = suite.get("c_store_8_medium", []), suite.get("c_bw_1_medium", [])
    if not s8 or not bw1:
        return None
    s8_120 = 100.0 * (_mean_metric(s8, "p_q_120s") or 0.0)
    s8_end = 100.0 * (_mean_metric(s8, "p_q_run_end") or 0.0)
    b1_120 = 100.0 * (_mean_metric(bw1, "p_q_120s") or 0.0)
    b1_end = 100.0 * (_mean_metric(bw1, "p_q_run_end") or 0.0)
    return [
        f"    \\textbf{{Eviction vs.\\ Queueing:}} Small buffers ($8$ bundles) drop messages permanently---waiting past $120$\\,s adds \\textbf{{+{max(0.0, s8_end - s8_120):.1f}\\%}} (${s8_120:.1f}\\% \\to {s8_end:.1f}\\%$); tight links ($1$ bundle/contact) recover \\textbf{{+{max(0.0, b1_end - b1_120):.1f}\\%}} (${b1_120:.1f}\\% \\to {b1_end:.1f}\\%$).}}"
    ]


def _format_l2b_note(suite: dict[str, list[dict[str, Any]]]) -> list[str] | None:
    h010, h050 = suite.get("c_cap_rate010_high", []), suite.get("c_cap_rate050_high", [])
    m010, m050 = suite.get("c_cap_rate010_bimodal", []), suite.get("c_cap_rate050_bimodal", [])
    if not h010 or not h050 or not m010 or not m050:
        return None
    return [
        f"    \\textbf{{Traffic Overload ($3 \\to 8$\\,tx/s):}} Fast nodes drop from \\textbf{{{100*(_mean_metric(h010,'p_q_120s') or 0):.1f}\\% $\\to$ {100*(_mean_metric(h050,'p_q_120s') or 0):.1f}\\%}}; mixing slow and fast nodes sustains \\textbf{{{100*(_mean_metric(m010,'p_q_120s') or 0):.1f}\\% $\\to$ {100*(_mean_metric(m050,'p_q_120s') or 0):.1f}\\%}}.}}"
    ]


def _format_l3_note(suite: dict[str, list[dict[str, Any]]]) -> list[str] | None:
    r6, t6 = suite.get("b_relay_rand_6", []), suite.get("b_relay_top_6", [])
    if not r6 or not t6:
        return None
    mr6 = 100.0 * (_mean_metric(r6, "p_q_120s") or 0.0)
    mt6 = 100.0 * (_mean_metric(t6, "p_q_120s") or 0.0)
    return [
        f"    \\textbf{{Smart Placement Hurts Most ($\\le 6$ of $20$ relays):}} Multiple paths mask $30\\%$ random bad relays (\\textbf{{{mr6:.1f}\\%}} success), whereas compromising the $6$ busiest bridge relays reduces success to \\textbf{{{mt6:.1f}\\%}}.}}"
    ]


def _format_l7_note(l7_csv: Path) -> list[str] | None:
    if not l7_csv.is_file():
        return None
    with l7_csv.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        return None
    deadline_rows = [r for r in rows if r.get("outcome") == "deadline_60s"]
    end_rows = [r for r in rows if r.get("outcome") == "run_end"]
    if not deadline_rows or not end_rows:
        return None
    best_deadline = max(deadline_rows, key=lambda r: float(r["confirmed_per_60s"]))
    best_end = max(end_rows, key=lambda r: float(r["confirmed_per_60s"]))
    dense_hi = [
        r for r in rows
        if r.get("panel") == "vs_offered_tx"
        and r.get("outcome") == "deadline_60s"
        and int(r["nodes"]) == 56
        and int(r["offered_tx_60s"]) == 600
    ]
    dense_end = next((r for r in end_rows if r.get("panel") == "vs_offered_tx"
                      and int(r["nodes"]) == 56 and int(r["offered_tx_60s"]) == 600), None)
    dense_s = (f"; at $N=56$, $600$\\,tx/60s: "
               f"\\textbf{{{float(dense_hi[0]['confirmed_per_60s']):.1f}}} deadline / "
               f"\\textbf{{{float(dense_end['confirmed_per_60s']):.1f}}} run-end"
               if dense_hi and dense_end else "")
    return [
        f"    \\textbf{{Peak Certified Throughput:}} Per-payment $\\leq60$\\,s: "
        f"\\textbf{{{float(best_deadline['confirmed_per_60s']):.1f}}} at $N={best_deadline['nodes']}$; "
        f"by run end: \\textbf{{{float(best_end['confirmed_per_60s']):.1f}}} "
        f"at $N={best_end['nodes']}${dense_s}.}}"
    ]


def _format_l8_note(l8_csv: Path, hops_drops_csv: Path | None = None) -> list[str] | None:
    if l8_csv.is_file():
        with l8_csv.open(encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        vs_nodes = [
            r for r in rows
            if r.get("panel") == "vs_nodes" and "1 tx/s" in r.get("rate_label", "")
        ] or [r for r in rows if r.get("panel") == "vs_nodes"]
        if vs_nodes:
            first = min(vs_nodes, key=lambda r: int(r["nodes"]))
            last = max(vs_nodes, key=lambda r: int(r["nodes"]))
            return [
                f"    \\textbf{{Round-Trip Path Cost:}} Mean total hops ($\\text{{to auth}} + \\text{{back}}$) shift from \\textbf{{{float(first['roundtrip_hops']):.2f}}} ({float(first['hops_to_auth']):.2f}+{float(first['hops_back']):.2f} at $N={first['nodes']}$) to \\textbf{{{float(last['roundtrip_hops']):.2f}}} ({float(last['hops_to_auth']):.2f}+{float(last['hops_back']):.2f} at $N={last['nodes']}$).}}"
            ]
    if hops_drops_csv is not None and hops_drops_csv.is_file():
        with hops_drops_csv.open(encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        l8a_rows = [
            r for r in rows
            if r.get("figure") == "L8a_avg_hops_vs_nodes" and r.get("series") == "1/s"
        ] or [r for r in rows if r.get("figure") == "L8a_avg_hops_vs_nodes"]
        if l8a_rows:
            first = min(l8a_rows, key=lambda r: int(r["nodes"]))
            last = max(l8a_rows, key=lambda r: int(r["nodes"]))
            return [
                f"    \\textbf{{Round-Trip Path Cost:}} Mean total hops ($1$\\,tx/s) shift from \\textbf{{{float(first['mean']):.2f}}} at $N={first['nodes']}$ to \\textbf{{{float(last['mean']):.2f}}} at $N={last['nodes']}$.}}"
            ]
    return None


def update_c2_slides(
    *,
    suite_root: Path,
    figures_dir: Path,
    slides_dir: Path,
    wifi_mode: str = "ax5",
    allow_partial: bool = False,
    skip_plots: bool = False,
) -> dict[str, Any]:
    suite = load_btvn_suite_runs(suite_root)
    if not suite:
        raise RuntimeError(f"No passing BTVN runs found in {suite_root}")

    t_cases = [k for k in suite if k.startswith(("t_scale_", "t_dens_"))]
    if not allow_partial and (len(suite) < 40 or not t_cases):
        raise RuntimeError(
            f"Incomplete suite in {suite_root} ({len(suite)} cases, {len(t_cases)} Campaign T cases); "
            "pass --allow-partial to update available figures anyway."
        )

    figures_dir.mkdir(parents=True, exist_ok=True)
    plot_summary: dict[str, Any] = {}
    if not skip_plots:
        apply_pub_style(plt)
        plot_summary = {
            "L1a": generate_l1a_uniform_mobility(suite, figures_dir),
            "L1b": generate_l1b_mixed_mobility(suite, figures_dir),
            "L2a": generate_l2a_storage_and_bandwidth(suite, figures_dir),
            "L2b": generate_l2b_load_mobility_ceiling(suite, figures_dir),
            "L3": generate_l3_byzantine_placement(suite, figures_dir),
            "L3b": generate_l3b_byzantine_authorities_and_joint(suite, figures_dir),
            "L4": generate_l4_compounding_conditions(suite, figures_dir),
            "L5": generate_l5_scalability(suite, figures_dir),
            "L6": generate_l6_quorum_weight_accumulation(suite, figures_dir),
            "L7": generate_l7_throughput_vs_nodes_and_tx(suite, figures_dir),
            "L8": generate_l8_roundtrip_hops(suite, figures_dir),
            "L8_L9": generate_campaign_t_hops_and_drops(suite, figures_dir),
            "drops_table": generate_c2_packet_drop_table(suite, figures_dir),
        }
    else:
        plot_summary["drops_table"] = generate_c2_packet_drop_table(suite, figures_dir)

    live_figs = slides_dir / "liveness"
    backup_figs = slides_dir / "liveness_g_backup"
    if live_figs.is_dir() and not backup_figs.exists():
        shutil.copytree(live_figs, backup_figs)
    live_figs.mkdir(parents=True, exist_ok=True)

    copied = []
    for stem in FIGURE_STEMS:
        src = figures_dir / f"{stem}.png"
        csv_check = figures_dir / f"{stem}.csv"
        if src.is_file() and (not csv_check.is_file() or csv_check.stat().st_size > 0):
            shutil.copy2(src, live_figs / f"{stem}.png")
            copied.append(stem)

    c2_tex = slides_dir / "contribution_2.tex"
    content = c2_tex.read_text(encoding="utf-8")

    if wifi_mode == "ax5":
        wifi_desc = (
            r"      & Emulator \& Wi-Fi & Mininet-WiFi with \texttt{wmediumd}; "
            r"\texttt{ax5} ($5$\,GHz Ch\,36, $20$\,MHz, $86.0$\,Mb/s HE-SU), $30$\,m range \\"
        )
    else:
        wifi_desc = (
            r"      & Emulator \& Wi-Fi & Mininet-WiFi with \texttt{wmediumd}; "
            rf"\texttt{{{wifi_mode}}} $30$\,m range \\"
        )
    content = _replace_marker_block(
        content, "% C2_SETUP_WIFI_BEGIN", "% C2_SETUP_WIFI_END", [wifi_desc]
    )

    drop_tex = figures_dir / "C2_packet_drops_table.tex"
    if drop_tex.is_file():
        drop_lines = [ln for ln in drop_tex.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if drop_lines:
            content = _replace_marker_block(
                content, "% C2_DROP_TABLE_BEGIN", "% C2_DROP_TABLE_END", drop_lines
            )

    note_updates = [
        ("% C2_L1A_NOTE_BEGIN", "% C2_L1A_NOTE_END", _format_l1a_note(suite)),
        ("% C2_L1B_NOTE_BEGIN", "% C2_L1B_NOTE_END", _format_l1b_note(suite)),
        ("% C2_L2A_NOTE_BEGIN", "% C2_L2A_NOTE_END", _format_l2a_note(suite)),
        ("% C2_L2B_NOTE_BEGIN", "% C2_L2B_NOTE_END", _format_l2b_note(suite)),
        ("% C2_L3_NOTE_BEGIN", "% C2_L3_NOTE_END", _format_l3_note(suite)),
        ("% C2_L7_NOTE_BEGIN", "% C2_L7_NOTE_END", _format_l7_note(figures_dir / "L7_throughput_vs_nodes_and_tx.csv")),
        ("% C2_L8_NOTE_BEGIN", "% C2_L8_NOTE_END", _format_l8_note(
            figures_dir / "L8_roundtrip_hops_scaling.csv",
            figures_dir / "L8_L9_hops_and_drops_vs_nodes_and_tx.csv",
        )),
    ]
    for begin_m, end_m, lines in note_updates:
        if lines is not None:
            content = _replace_marker_block(content, begin_m, end_m, lines)

    c2_tex.write_text(content, encoding="utf-8")
    return {
        "suite_cases": len(suite),
        "campaign_t_cases": len(t_cases),
        "copied_figures": copied,
        "plots": plot_summary,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite-root", type=Path, default=ROOT / "results/btvn_suite_ax5")
    parser.add_argument("--figures-dir", type=Path, default=ROOT / "figures/btvn_liveness_ax5")
    parser.add_argument("--slides-dir", type=Path, default=DEFAULT_SLIDES_DIR)
    parser.add_argument("--wifi-mode", default="ax5")
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--skip-plots", action="store_true")
    args = parser.parse_args()

    out = update_c2_slides(
        suite_root=args.suite_root.resolve(),
        figures_dir=args.figures_dir.resolve(),
        slides_dir=args.slides_dir.resolve(),
        wifi_mode=args.wifi_mode,
        allow_partial=args.allow_partial,
        skip_plots=args.skip_plots,
    )
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
