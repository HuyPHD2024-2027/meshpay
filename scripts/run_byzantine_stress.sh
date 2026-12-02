#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0" >&2
  exit 1
fi

cd /home/huydq/PHD2024-2027/meshpay

iw reg set US || true
mn -c >/dev/null 2>&1 || true

echo "[$(date -Is)] Running 3-seed Byzantine relay stress sweep (48 runs)..."
PYTHONPATH=. python3 -u -m experiments.btvn_load_stress byzantine --compress-payments

echo "[$(date -Is)] Regenerating Load Stress & Advanced Liveness PNGs..."
PYTHONPATH=. python3 scripts/plot_btvn_load_stress_figures.py
PYTHONPATH=. python3 scripts/plot_btvn_liveness_advanced.py

SLIDES_LIVE="/home/huydq/PHD2024-2027/Latex/Presentations/Second_Year_PHD_Report_Slides/liveness"
PAPER_LIVE="/home/huydq/PHD2024-2027/Latex/Papers/Paper 2026/Liveness"
cp figures/btvn_load_stress/*.png "${SLIDES_LIVE}/"
cp figures/btvn_load_stress/*.png "${PAPER_LIVE}/"

echo "[$(date -Is)] BYZANTINE STRESS SWEEP & FIGURES COMPLETE."

