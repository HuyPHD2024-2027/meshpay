#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
paper="../Latex/Papers/Paper 2026"
test -f "$paper/scripts/three_baseline.py"
python3 -c 'import numpy, matplotlib'
sudo /usr/bin/python3 -m meshpay.experiments.mobility.icdcs_three --suite baseline --include-pilots --run
python3 "$paper/scripts/three_baseline.py" results/icdcs27/three-protocol-v1/baseline.json "$paper/figures/three-protocol-v1"
