#!/usr/bin/env bash
# Run from the MeshPay checkout, using the existing seed20/21 raw run directories.
set -euo pipefail
if [[ $# != 3 ]]; then
  echo "Usage: bash scripts/run_final_performance.sh CALIBRATION_RUN DEVELOPMENT_RUN NEW_OUTPUT_ROOT" >&2
  exit 2
fi
cd "$(git rev-parse --show-toplevel)"
export PYTHONPATH="$PWD"
CAL="$(realpath "$1")"
DEV="$(realpath "$2")"
FINAL="$(realpath -m "$3")"
[[ ${EUID} == 0 && -n "${WMEDIUMD_DIR:-}" ]] || { echo "Run with sudo env WMEDIUMD_DIR=..."; exit 2; }
[[ ! -e "$FINAL" ]] || { echo "Output root must not exist: $FINAL"; exit 2; }
[[ -z "$(git status --porcelain)" ]] || { echo "Clean committed checkout required"; exit 2; }
mkdir -p "$FINAL"
git rev-parse HEAD > "$FINAL/source_commit.txt"
# Recreate the same distance samples; keep prior results untouched.
python3 -m meshpay.analysis.contact_distance "$CAL" --output "$FINAL/distance"
python3 -m meshpay.analysis.service_calibration "$CAL" --output "$FINAL/service_calibration.json"
# Freeze settings before running the new emulations. No optimization on payment outcomes.
python3 - "$FINAL" <<'PY'
import hashlib,json,sys
from pathlib import Path
p=Path(sys.argv[1])
c=json.loads((p/"service_calibration.json").read_text())
print("Refusal audit:",c["refusal_reasons"],"matched:",c["matched_refusals"],"unmatched:",c["unmatched"])
if sum(c["refusal_reasons"].values())!=1329 or sum(v["admitted"] for v in c["bins"].values())!=5926:
    raise SystemExit("Unexpected seed20 calibration counts; inspect before running.")
if sum(c["matched_refusals"].values())!=1329:
    raise SystemExit("Refusals missing or unsupported; inspect before running.")
f=dict(calibration_run=c["run"],source_commit=(p/"source_commit.txt").read_text().strip(),
    deadline=60,trials=10,batch=32,certificate_gap_s=.001261549,
    evaluation_cases=["mobile2_seed22","mobile2_seed23","mobile2_seed24"],
    calibration_sha256={str(x.relative_to(p)):hashlib.sha256(x.read_bytes()).hexdigest()
        for x in (p/"service_calibration.json",p/"distance/attempts.csv")})
(p/"frozen_model.json").write_text(json.dumps(f,indent=2)+"\n")
PY
COMMON=( "$FINAL/distance/attempts.csv" --service-calibration "$FINAL/service_calibration.json" --deadline 60 --trials 10 --batch 32 --certificate-gap .001261549 )
python3 -m meshpay.analysis.capacity_service "${COMMON[@]}" "$CAL" "$DEV" --output "$FINAL/development_results.json"
python3 -m meshpay.experiments.benchmark.phase1 run --cases mobile2_seed22 mobile2_seed23 mobile2_seed24 --output-root "$FINAL/emulation" --keep-raw
python3 - "$FINAL" <<'PY'
import hashlib,json,sys
from pathlib import Path
p=Path(sys.argv[1])
f=json.loads((p/"frozen_model.json").read_text())
rows=json.loads((p/"emulation/analysis/phase1_report.json").read_text())
if {r["run_id"] for r in rows}!=set(f["evaluation_cases"]) or any(r["status"]!="observed" or not r.get("baseline_comparable") or r.get("validity_errors") for r in rows):
    raise SystemExit("Evaluation validity gate failed; inspect phase1_report.json; do not score invalid runs.")
for name,sha in f["calibration_sha256"].items():
    if hashlib.sha256((p/name).read_bytes()).hexdigest()!=sha:
        raise SystemExit("Frozen calibration changed")
PY
python3 -m meshpay.analysis.payment_delivery "$CAL" --output "$FINAL/payment_delivery_mobile2"
python3 -m meshpay.analysis.payment_delivery "$DEV" --output "$FINAL/payment_delivery_mobile2_seed21"
for CASE in mobile2_seed22 mobile2_seed23 mobile2_seed24; do
  python3 -m meshpay.analysis.payment_delivery "$FINAL/emulation/$CASE" --output "$FINAL/payment_delivery_$CASE"
done
python3 -m meshpay.analysis.capacity_service "${COMMON[@]}" "$FINAL/emulation/mobile2_seed22" "$FINAL/emulation/mobile2_seed23" "$FINAL/emulation/mobile2_seed24" --output "$FINAL/evaluation_results.json"
python3 -m meshpay.analysis.final_performance_figures "$FINAL"
echo "Final comparison: $FINAL/final_comparison.csv"
