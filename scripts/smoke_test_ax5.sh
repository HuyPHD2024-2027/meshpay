#!/usr/bin/env bash
# Fast (~90 s) Mininet-WiFi ax5 pre-flight smoke test before running the full suite.
# Verifies updated wmediumd binary, static 28-node multi-hop delivery + low MAC loss,
# mobile 14-node DTN+hops+drop extraction, and L7/L8/drop-table plot generation.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
SMOKE_ROOT="/tmp/meshpay_ax5_smoke"

if [[ "${EUID}" -ne 0 ]]; then
    echo "Error: Mininet-WiFi smoke test requires root privileges." >&2
    echo "Run: sudo bash ${0}" >&2
    exit 1
fi

cd "${REPO_ROOT}"

echo "=== [Smoke 1/4] Installing latest (+wifi6-ax5+trace) emulator stack ==="
bash "${REPO_ROOT}/scripts/install_wifi6_emulator_stack.sh"

# Archive any pre-fix runs in results/btvn_suite_ax5/t/ outside the live suite directory
T_DIR="${REPO_ROOT}/results/btvn_suite_ax5/t"
if [[ -d "${T_DIR}" ]]; then
    ARCHIVE_DIR="${REPO_ROOT}/results/btvn_suite_ax5_archives/_pre_fix_archive/$(date +%Y%m%d_%H%M%S)"
    for run_path in "${T_DIR}"/*; do
        [[ -d "${run_path}" ]] || continue
        status_f="${run_path}/btvn_run_status.json"
        metrics_f="${run_path}/btvn_metrics.json"
        if [[ ! -f "${status_f}" ]] || [[ ! -f "${metrics_f}" ]] || ! grep -q '"mac_out_of_range_cca"' "${metrics_f}"; then
            mkdir -p "${ARCHIVE_DIR}"
            mv "${run_path}" "${ARCHIVE_DIR}/"
            echo "Archived pre-fix/incomplete run: $(basename "${run_path}") -> ${ARCHIVE_DIR}/"
        fi
    done
fi

rm -rf "${SMOKE_ROOT}"
mkdir -p "${SMOKE_ROOT}/static_grid" "${SMOKE_ROOT}/mobile_14n" "${SMOKE_ROOT}/figs"

echo "=== [Smoke 2/4] Static 28-node 24 m multi-hop grid (ax5 Ch 36, ~35 s) ==="
mn -c >/dev/null 2>&1 || true
PYTHONPATH=. python3 "${REPO_ROOT}/examples/meshpay_benchmark.py" \
    --routing spray-and-wait \
    --medium adhoc \
    --wifi-mode ax5 \
    --channel 36 \
    --bw-mhz 20 \
    --no-mobility \
    --static-topology compact_grid_28 \
    --clients 20 \
    --authorities 8 \
    --area-width 180 \
    --area-height 120 \
    --warmup 5 \
    --duration 10 \
    --settle-time 15 \
    --payment-rate 1.0 \
    --seed 20 \
    --log-dir "${SMOKE_ROOT}/static_grid" \
    --trace

echo "=== [Smoke 3/4] Mobile 14-node OppNet 10c+4a (ax5 Ch 36, ~45 s) ==="
mn -c >/dev/null 2>&1 || true
PYTHONPATH=. python3 "${REPO_ROOT}/examples/meshpay_benchmark.py" \
    --routing spray-and-wait \
    --medium adhoc \
    --wifi-mode ax5 \
    --channel 36 \
    --bw-mhz 20 \
    --clients 10 \
    --authorities 4 \
    --min-velocity 3.0 \
    --max-velocity 5.0 \
    --area-width 200 \
    --area-height 160 \
    --warmup 5 \
    --duration 15 \
    --settle-time 20 \
    --payment-rate 1.0 \
    --seed 20 \
    --log-dir "${SMOKE_ROOT}/mobile_14n" \
    --trace

echo "=== [Smoke 4/4] Verifying metrics, multi-layer drops, round-trip hops & plots ==="
PYTHONPATH=. python3 - "${SMOKE_ROOT}" <<'PY'
import json
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from experiments.run_btvn_liveness_suite import BtvnCaseSpec, extract_btvn_metrics
from scripts.plot_btvn_liveness_line_figures import (
    apply_pub_style,
    generate_c2_packet_drop_table,
    generate_l7_throughput_vs_nodes_and_tx,
    generate_l8_roundtrip_hops,
)

smoke_root = Path(sys.argv[1])
static_spec = BtvnCaseSpec(
    "m_static_compact",
    "M",
    "Smoke static compact 28-node grid",
    clients=20,
    authorities=8,
    no_mobility=True,
    static_topology="compact_grid_28",
    area_width=180.0,
    area_height=120.0,
    duration=10.0,
    settle_time=15.0,
    payment_rate=1.0,
)
mobile_spec = BtvnCaseSpec(
    "t_scale_10c_4a_r010",
    "T",
    "Smoke mobile 14-node 10c+4a",
    clients=10,
    authorities=4,
    area_width=200.0,
    area_height=160.0,
    duration=15.0,
    settle_time=20.0,
    payment_rate=1.0,
)

m_static = extract_btvn_metrics(smoke_root / "static_grid", static_spec, seed=20)
m_mobile = extract_btvn_metrics(smoke_root / "mobile_14n", mobile_spec, seed=20)

suite = {
    "m_static_compact": [m_static],
    "t_scale_10c_4a_r010": [m_mobile],
    "m_medium": [m_mobile],
}
figs_dir = smoke_root / "figs"
apply_pub_style(plt)
l7 = generate_l7_throughput_vs_nodes_and_tx(suite, figs_dir)
l8 = generate_l8_roundtrip_hops(suite, figs_dir)
dt = generate_c2_packet_drop_table(suite, figs_dir)

def fmt_hops(m):
    if m.get("avg_roundtrip_hops") is None:
        return "n/a"
    return f"{m['avg_hops_to_auth']:.2f}+{m['avg_hops_back']:.2f}={m['avg_roundtrip_hops']:.2f}"

print("\n=== ax5 Pre-Flight Smoke Summary ===")
header = (
    f"{'Scenario':<20} | {'Cert/Off':<14} | {'Hops (to+back=RT)':<19} | "
    f"{'MAC Ucast Ack/Tx':<16} | {'MAC Retx':<8} | {'MAC InRngDrop':<13} | "
    f"{'NET Drop':<8} | {'DTN ExFail/Buf/TTL'}"
)
print(header)
print("-" * len(header))
for label, m in (("static_grid_28n", m_static), ("mobile_14n", m_mobile)):
    n_off = max(1, m["n_created"])
    n_cert = m["n_confirmed"]
    pct = 100.0 * n_cert / n_off
    u_tx = m["mac_unicast_tx_frames"]
    u_fail = m["mac_unicast_tx_failed"]
    u_ack = max(0, u_tx - u_fail)
    dtn_s = f"{m['dtn_exchanges_failed']}/{m['capacity_drops_total']}/{m['dtn_bundle_ttl_or_dup_drops']}"
    print(
        f"{label:<20} | {f'{n_cert}/{n_off} ({pct:.0f}%)':<14} | {fmt_hops(m):<19} | "
        f"{f'{u_ack}/{u_tx}':<16} | {m['mac_unicast_tx_retries']:<8} | {m['mac_total_drops']:<13} | "
        f"{m['net_total_drops']:<8} | {dtn_s}"
    )

print(f"\nSample figures written under: {figs_dir} (L7 pts={l7['points']}, L8 pts={l8['points']}, Drop rows={dt['rows']})")

u_tx_s = m_static["mac_unicast_tx_frames"]
u_fail_s = m_static["mac_unicast_tx_failed"]
drop_frac_s = (u_fail_s / u_tx_s) if u_tx_s > 0 else 1.0
cert_frac_s = (m_static["n_confirmed"] / max(1, m_static["n_created"]))

ok = True
reasons = []
if not m_static.get("mac_stats_available") or u_tx_s <= 0:
    ok = False
    reasons.append("wmediumd_stats missing or zero unicast frames on static grid")
if cert_frac_s < 0.80:
    ok = False
    reasons.append(f"static grid certification rate {cert_frac_s:.1%} < 80%")
if drop_frac_s >= 0.15:
    ok = False
    reasons.append(f"static grid MAC unicast drop rate {drop_frac_s:.1%} >= 15%")
for p in (
    figs_dir / "L7_throughput_vs_nodes_and_tx.png",
    figs_dir / "L8_roundtrip_hops_scaling.png",
    figs_dir / "C2_packet_drops_table.tex",
):
    if not p.is_file():
        ok = False
        reasons.append(f"missing smoke output {p.name}")

if not ok:
    print("\nSMOKE TEST FAILED:", "; ".join(reasons), file=sys.stderr)
    sys.exit(1)

print("\nALL SMOKE CHECKS PASSED")
PY

if [[ -n "${SUDO_USER:-}" ]]; then
    chown -R "${SUDO_USER}:${SUDO_USER}" "${REPO_ROOT}/results/btvn_suite_ax5" 2>/dev/null || true
    chown -R "${SUDO_USER}:${SUDO_USER}" "${SMOKE_ROOT}" 2>/dev/null || true
fi

