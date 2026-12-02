#!/usr/bin/env bash
# Background runner for:
#   1) Campaign T in larger constant-density area (300x240 m base at N=28, sqrt(N/28) scaling)
#      + 4 vs-nodes figures (L7a, L8a, L9a, L9c) & full diagnostics table.
#   2) BTVN liveness campaigns (M, C, B, X, S; slides preset) + full liveness figures.
#   3) Slide update (figures + notes + drop table) & pdflatex rebuild of main.pdf.
#
# Recommended lid-closed tmux launch command (from repo root):
#   sudo -v && sudo tmux new-session -d -s meshpay_btvn \
#     "systemd-inhibit --what=handle-lid-switch:sleep:idle --who='meshpay-btvn' --why='Campaign T and BTVN liveness suite' bash -c 'bash scripts/run_campaign_t_and_liveness_bg.sh 2>&1 | tee results/bg_run.log'"
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

SEEDS="${SEEDS:-20}"
WIFI_MODE="${WIFI_MODE:-ax5}"
REGDOMAIN="${REGDOMAIN:-US}"
T_OUT="${T_OUT:-results/btvn_ax5_density_epidemic}"
T_FIGS="${T_FIGS:-figures/btvn_ax5_density_epidemic}"
L_OUT="${L_OUT:-results/btvn_liveness_ax5_fix1_sr}"
L_FIGS="${L_FIGS:-figures/btvn_liveness_ax5_fix1_sr}"
SLIDES_DIR="${SLIDES_DIR:-/home/huydq/PHD2024-2027/Latex/Presentations/Second_Year_PHD_Report_Slides}"

ensure_regdomain() {
  if [[ "${WIFI_MODE}" == "ax5" || "${WIFI_MODE}" == "ax" ]] && command -v iw >/dev/null 2>&1; then
    iw reg set "${REGDOMAIN}" || echo "Warning: iw reg set ${REGDOMAIN} failed"
    echo "--- Active regdomain ---"
    iw reg get | head -n 10 || true
  fi
}

echo "=== [$(date -Is)] Starting Stage 1: Campaign T (200x160 m density sweep, epidemic) -> ${T_OUT} ==="
ensure_regdomain
PYTHONPATH=. python3 experiments/run_btvn_liveness_suite.py \
  --campaign T \
  --seeds ${SEEDS} \
  --wifi-mode "${WIFI_MODE}" \
  --output-root "${T_OUT}"

echo "=== [$(date -Is)] Plotting Stage 1 figures & summary table -> ${T_FIGS} ==="
PYTHONPATH=. python3 scripts/plot_btvn_liveness_line_figures.py \
  --suite-root "${T_OUT}" \
  --output-dir "${T_FIGS}" \
  --campaign-t-only

echo "=== [$(date -Is)] Starting Stage 2: BTVN Liveness Suite (M, C, B, X, S; slides preset) -> ${L_OUT} ==="
for camp in M C B X S; do
  echo "--- [$(date -Is)] Running Campaign ${camp} ---"
  ensure_regdomain
  PYTHONPATH=. python3 experiments/run_btvn_liveness_suite.py \
    --campaign "${camp}" \
    --preset slides \
    --seeds ${SEEDS} \
    --wifi-mode "${WIFI_MODE}" \
    --output-root "${L_OUT}"
done

echo "=== [$(date -Is)] Plotting Stage 2 liveness figures -> ${L_FIGS} ==="
PYTHONPATH=. python3 scripts/plot_btvn_liveness_line_figures.py \
  --suite-root "${L_OUT}" \
  --output-dir "${L_FIGS}"

echo "=== [$(date -Is)] Starting Stage 3: Updating slides & recompiling PDF -> ${SLIDES_DIR} ==="
PYTHONPATH=. python3 scripts/update_c2_slides_from_suite.py \
  --suite-root "${T_OUT}" \
  --figures-dir "${T_FIGS}" \
  --slides-dir "${SLIDES_DIR}" \
  --wifi-mode "${WIFI_MODE}" \
  --allow-partial \
  --skip-plots

PYTHONPATH=. python3 scripts/update_c2_slides_from_suite.py \
  --suite-root "${L_OUT}" \
  --figures-dir "${L_FIGS}" \
  --slides-dir "${SLIDES_DIR}" \
  --wifi-mode "${WIFI_MODE}" \
  --allow-partial \
  --skip-plots

if command -v pdflatex >/dev/null 2>&1; then
  (
    cd "${SLIDES_DIR}"
    pdflatex -interaction=nonstopmode main.tex
    pdflatex -interaction=nonstopmode main.tex
  )
else
  echo "Warning: pdflatex not found; skipped compiling main.tex"
fi

if [[ -n "${SUDO_USER:-}" ]]; then
  chown -R "${SUDO_USER}:${SUDO_USER}" "${T_OUT}" "${T_FIGS}" "${L_OUT}" "${L_FIGS}" "${SLIDES_DIR}" || true
fi

echo "=== [$(date -Is)] ALL STAGES COMPLETE ==="
