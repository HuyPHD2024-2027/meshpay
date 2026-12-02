#!/usr/bin/env bash
# Checkpointed master runner for Wi-Fi 6 (ax5) Mininet-WiFi calibration, Campaign T,
# and Contribution 2 liveness suite, followed by automatic slide/figure regeneration.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
SLIDES_DIR="${SLIDES_DIR:-/home/huydq/PHD2024-2027/Latex/Second_Year_PHD_Report_Slides}"

SEEDS_STR="20"
STAGE="all"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --seeds)
            SEEDS_STR="$2"
            shift 2
            ;;
        --stage)
            STAGE="$2"
            shift 2
            ;;
        -h|--help)
            echo "Usage: sudo bash $0 [--seeds \"20\" | \"20 21 22\"] [--stage all|1|2|3]"
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            exit 1
            ;;
    esac
done

if [[ "${EUID}" -ne 0 ]]; then
    echo "Error: Mininet-WiFi emulation requires root privileges." >&2
    echo "Run: sudo bash $0 --seeds \"${SEEDS_STR}\" --stage \"${STAGE}\"" >&2
    exit 1
fi

read -r -a SEEDS_ARR <<< "${SEEDS_STR}"
if [[ "${#SEEDS_ARR[@]}" -eq 0 ]]; then
    echo "Error: --seeds must specify at least one seed." >&2
    exit 1
fi

cd "${REPO_ROOT}"

rebuild_slides() {
    echo "=== Rebuilding PDF in ${SLIDES_DIR} ==="
    (
        cd "${SLIDES_DIR}"
        pdflatex -interaction=nonstopmode main.tex >/dev/null
        pdflatex -interaction=nonstopmode main.tex >/dev/null
        if [[ -f "wifi6_and_scheduling.tex" ]]; then
            pdflatex -interaction=nonstopmode wifi6_and_scheduling.tex >/dev/null
            pdflatex -interaction=nonstopmode wifi6_and_scheduling.tex >/dev/null
        fi
    )
    if [[ -n "${SUDO_USER:-}" ]]; then
        chown -R "${SUDO_USER}:${SUDO_USER}" "${SLIDES_DIR}" "${REPO_ROOT}/figures/btvn_liveness_ax5" "${REPO_ROOT}/results/btvn_suite_ax5" 2>/dev/null || true
    fi
}

if [[ "${STAGE}" == "all" || "${STAGE}" == "1" ]]; then
    echo "=== [Stage 1] Installing (+wifi6-ax5+trace) stack & running live ax5 calibration ==="
    bash "${REPO_ROOT}/scripts/install_wifi6_emulator_stack.sh"
    mn -c >/dev/null 2>&1 || true
    PYTHONPATH=. python3 "${REPO_ROOT}/scripts/calibrate_wifi6_exchange.py" \
        --mode mininet --wifi-mode ax5 --channel 36 --bw-mhz 20 --mcs 7 --trials 10 \
        --output "${REPO_ROOT}/results/wifi6_calibration/mininet_ax5.json" \
        --update-slides "${SLIDES_DIR}/wifi6_and_scheduling.tex"
    if [[ -n "${SUDO_USER:-}" ]]; then
        chown -R "${SUDO_USER}:${SUDO_USER}" "${REPO_ROOT}/results/wifi6_calibration" 2>/dev/null || true
    fi
    rebuild_slides
fi

if [[ "${STAGE}" == "all" || "${STAGE}" == "2" ]]; then
    echo "=== [Stage 2] Running Campaign T (60s Node x Tx Load & Round-Trip Hops, seeds=${SEEDS_STR}) ==="
    bash "${REPO_ROOT}/scripts/install_wifi6_emulator_stack.sh"
    mn -c >/dev/null 2>&1 || true
    PYTHONPATH=. python3 "${REPO_ROOT}/experiments/run_btvn_liveness_suite.py" \
        --campaign T --seeds "${SEEDS_ARR[@]}" --wifi-mode ax5 --channel 36 --bw-mhz 20
    PYTHONPATH=. python3 "${REPO_ROOT}/scripts/update_c2_slides_from_suite.py" \
        --suite-root "${REPO_ROOT}/results/btvn_suite_ax5" \
        --figures-dir "${REPO_ROOT}/figures/btvn_liveness_ax5" \
        --slides-dir "${SLIDES_DIR}" --wifi-mode ax5 --allow-partial
    rebuild_slides
fi

if [[ "${STAGE}" == "all" || "${STAGE}" == "3" ]]; then
    echo "=== [Stage 3] Running Contribution 2 ax5 Slides Suite (seeds=${SEEDS_STR}) ==="
    bash "${REPO_ROOT}/scripts/install_wifi6_emulator_stack.sh"
    mn -c >/dev/null 2>&1 || true
    PYTHONPATH=. python3 "${REPO_ROOT}/experiments/run_btvn_liveness_suite.py" \
        --campaign all --preset slides --seeds "${SEEDS_ARR[@]}" --wifi-mode ax5 --channel 36 --bw-mhz 20
    PYTHONPATH=. python3 "${REPO_ROOT}/scripts/update_c2_slides_from_suite.py" \
        --suite-root "${REPO_ROOT}/results/btvn_suite_ax5" \
        --figures-dir "${REPO_ROOT}/figures/btvn_liveness_ax5" \
        --slides-dir "${SLIDES_DIR}" --wifi-mode ax5
    rebuild_slides
fi

echo "=== All requested ax5 emulation stages & slide updates complete ==="
