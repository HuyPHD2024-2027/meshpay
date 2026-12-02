#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0" >&2
  exit 1
fi

cd /home/huydq/PHD2024-2027/meshpay

echo "[$(date -Is)] Waiting for active Mininet-WiFi / Campaign T / Stress runs to finish..."
while pgrep -f "run_campaign_t_replicates|btvn_load_stress|meshpay_benchmark\.py" >/dev/null 2>&1; do
  sleep 30
done

echo "[$(date -Is)] Active emulation finished. Cleaning Mininet and setting 5 GHz regdomain..."
iw reg set US || true
mn -c >/dev/null 2>&1 || true

echo "[$(date -Is)] Step 1/3: Running remaining Campaign T points (N=56,64 & seeds 21-22)..."
PYTHONPATH=. python3 -u -m experiments.run_campaign_t_replicates

echo "[$(date -Is)] Step 2/3: Running 3-seed Byzantine relay stress sweep (48 runs)..."
PYTHONPATH=. python3 -u -m experiments.btvn_load_stress byzantine --compress-payments

echo "[$(date -Is)] Step 3/3: Regenerating Campaign T & Load Stress PNG figures and syncing to Slides/Paper..."
PYTHONPATH=. python3 scripts/plot_btvn_liveness_line_figures.py \
  --suite-root results/btvn_ax5_density_epidemic \
  --output-dir figures/btvn_ax5_density_epidemic \
  --campaign-t-only
PYTHONPATH=. python3 scripts/plot_campaign_t_extras.py
PYTHONPATH=. python3 scripts/plot_btvn_load_stress_figures.py
PYTHONPATH=. python3 scripts/plot_btvn_liveness_advanced.py

SLIDES_LIVE="/home/huydq/PHD2024-2027/Latex/Presentations/Second_Year_PHD_Report_Slides/liveness"
PAPER_LIVE="/home/huydq/PHD2024-2027/Latex/Papers/Paper 2026/Liveness"
cp figures/btvn_ax5_density_epidemic/*.png "${SLIDES_LIVE}/campaign_t/"
cp figures/btvn_load_stress/*.png "${SLIDES_LIVE}/"
cp figures/btvn_load_stress/*.png "${PAPER_LIVE}/"

echo "[$(date -Is)] ALL QUEUED EMULATIONS & FIGURES COMPLETE."

