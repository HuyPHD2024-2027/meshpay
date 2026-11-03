# MeshPay Scale-28 Experiment Execution Guide (E0–E4)

**Document Status:** Complete operational guide for executing the 28-node (20 clients, 8 authorities) evaluation protocol.
**Calibrated Baseline:** `results/conditional_liveness/scale28/e0_bootstrap_seed20_attempt02` (Preflight PASS, Trace PASS, 18/18 certified, 100% acceptance, $p_{50}$ TTQ = 5.44 s).

---

## 1. Overview and Pre-flight Verification

Each run in this study uses **20 client nodes** and **8 authority nodes** (total 28 stations) on IEEE 802.11 ad-hoc (channel 5). Quorum threshold requires **6 out of 8 equal-weight approvals** ($> 2/3$).

### Baseline Sanity Check
Before launching the batch, verify that the calibrated baseline exists and passes all checks:
```bash
python3 scripts/validate_meshpay_experiment.py \
  --run-dir results/conditional_liveness/scale28/e0_bootstrap_seed20_attempt02 \
  --strict
```

---

## 2. Directory Structure and Execution Rules

1. **Root Privilege:** Mininet-WiFi creates Linux network namespaces and virtual interfaces; all scenario executions require `sudo`.
2. **Fresh Directories:** Never overwrite an existing run directory. Each run must be placed in a dedicated, fresh path.
3. **Paired Attack Controls:** Attack scenarios require a passing benign control run using the exact same mobility and topology seed. Pass `--control <path_to_control>` when launching attack scenarios.
4. **Baseline Reference:** Pass `--baseline results/conditional_liveness/scale28/e0_bootstrap_seed20_attempt02` for all scenario runs.

---

## 3. Experiment E0 — Workload and Topology Calibration

### E0 Compact Grid (Seeds 20–24)
Evaluates baseline liveness on a 7 × 4 compact grid (24 m spacing, 180 × 120 m area, static).

```bash
BASELINE="results/conditional_liveness/scale28/e0_bootstrap_seed20_attempt02"
OUTPUT_BASE="results/conditional_liveness/scale28/e0"

for seed in 20 21 22 23 24; do
  sudo python3 scripts/run_meshpay_scenario.py \
    --scenario e0_compact_static --profile scale28 --seed $seed \
    --baseline $BASELINE \
    --outcome-only \
    --run-dir ${OUTPUT_BASE}/compact_seed${seed}
done
```

### E0 Sparse Stress Line (Seeds 20–24)
Evaluates physical reachability limits on a 60 m-spaced line topology (1670 × 120 m area, static).
```bash
for seed in 20 21 22 23 24; do
  sudo python3 scripts/run_meshpay_scenario.py \
    --scenario e0_sparse_static --profile scale28 --seed $seed \
    --baseline $BASELINE \
    --outcome-only \
    --run-dir ${OUTPUT_BASE}/sparse_seed${seed}
done
```

---

## 4. Experiment E1 — Mobility-Induced Short Contacts

Evaluates temporal reachability as contact durations shorten with velocity.
Speeds: `e1_low` (0.5–2.0 m/s), `e1_medium` (3.0–5.0 m/s), `e1_high` (8.0–12.0 m/s).

```bash
OUTPUT_BASE="results/conditional_liveness/scale28/e1"

for scenario in e1_low e1_medium e1_high; do
  for seed in 20 21 22 23 24; do
    sudo python3 scripts/run_meshpay_scenario.py \
      --scenario $scenario --profile scale28 --seed $seed \
      --baseline $BASELINE \
      --outcome-only \
      --run-dir ${OUTPUT_BASE}/${scenario}_seed${seed}
  done
done
```

---

## 5. Experiment E2 — Strategic Byzantine Relays & Bridge Cuts

Evaluates quorum degradation when an intermediate transit relay drops messages across a two-cluster bridge (4 authorities per side; 6 required for quorum).

### Step 5.1: Run Paired Bridge Controls (Without `--outcome-only` to collect contact probes)
```bash
OUTPUT_BASE="results/conditional_liveness/scale28/e2"

for seed in 20 21 22 23 24; do
  sudo python3 scripts/run_meshpay_scenario.py \
    --scenario e2_bridge_control --profile scale28 --seed $seed \
    --baseline $BASELINE \
    --run-dir ${OUTPUT_BASE}/bridge_control_seed${seed}
done
```

### Step 5.2: Run Random vs. Strategic Relay Cuts
```bash
for seed in 20 21 22 23 24; do
  CONTROL="${OUTPUT_BASE}/bridge_control_seed${seed}"
  
  # Random relay drop
  sudo python3 scripts/run_meshpay_scenario.py \
    --scenario e2_bridge_random --profile scale28 --seed $seed \
    --baseline $BASELINE --control $CONTROL \
    --run-dir ${OUTPUT_BASE}/bridge_random_seed${seed}
    
  # Strategic vertex-cut relay drop (sta2)
  sudo python3 scripts/run_meshpay_scenario.py \
    --scenario e2_bridge_strategic --profile scale28 --seed $seed \
    --baseline $BASELINE --control $CONTROL \
    --run-dir ${OUTPUT_BASE}/bridge_strategic_seed${seed}
done
```

---

## 6. Experiment E3 — Selective Message Suppression

Evaluates stage-funnel failures by isolating request drops (`drop_transfer_order`) versus return approval drops (`drop_signed_transfer_order`), delay, and probabilistic drops.

```bash
OUTPUT_BASE="results/conditional_liveness/scale28/e3"

for scenario in e3_drop_request e3_drop_approval e3_prob_25 e3_prob_50 e3_prob_75 e3_delay; do
  for seed in 20 21 22 23 24; do
    CONTROL="results/conditional_liveness/scale28/e2/bridge_control_seed${seed}"
    sudo python3 scripts/run_meshpay_scenario.py \
      --scenario $scenario --profile scale28 --seed $seed \
      --baseline $BASELINE --control $CONTROL \
      --run-dir ${OUTPUT_BASE}/${scenario}_seed${seed}
  done
done
```

---

## 7. Experiment E4 — Mobility × Byzantine Interference

Evaluates whether mobility restores quorum progress by creating alternate temporal paths around Byzantine relays.

```bash
OUTPUT_BASE="results/conditional_liveness/scale28/e4"

# 1. Static diamond controls and attacks
for seed in 20 21 22 23 24; do
  # Diamond benign control
  sudo python3 scripts/run_meshpay_scenario.py \
    --scenario e4_static_control --profile scale28 --seed $seed \
    --baseline $BASELINE \
    --run-dir ${OUTPUT_BASE}/diamond_control_seed${seed}
    
  CONTROL="${OUTPUT_BASE}/diamond_control_seed${seed}"
  
  # One relay cut (alternate path remains active)
  sudo python3 scripts/run_meshpay_scenario.py \
    --scenario e4_static_1relay --profile scale28 --seed $seed \
    --baseline $BASELINE --control $CONTROL \
    --run-dir ${OUTPUT_BASE}/diamond_1relay_seed${seed}
    
  # Two relay cut (both paths blocked)
  sudo python3 scripts/run_meshpay_scenario.py \
    --scenario e4_static_2relay --profile scale28 --seed $seed \
    --baseline $BASELINE --control $CONTROL \
    --run-dir ${OUTPUT_BASE}/diamond_2relay_seed${seed}
done

# 2. Factorial Mobile Scenarios (low, medium, high speeds x attack severity)
for speed in low medium high; do
  for seed in 20 21 22 23 24; do
    # Mobile benign control
    sudo python3 scripts/run_meshpay_scenario.py \
      --scenario e4_${speed}_0 --profile scale28 --seed $seed \
      --baseline $BASELINE \
      --run-dir ${OUTPUT_BASE}/mobile_${speed}_0_seed${seed}
      
    CONTROL="${OUTPUT_BASE}/mobile_${speed}_0_seed${seed}"
    
    for attack in 1 2; do
      sudo python3 scripts/run_meshpay_scenario.py \
        --scenario e4_${speed}_${attack} --profile scale28 --seed $seed \
        --baseline $BASELINE --control $CONTROL \
        --run-dir ${OUTPUT_BASE}/mobile_${speed}_${attack}_seed${seed}
    done
  done
done
```

---

## 8. Validation and Figure Generation

### Validating a Run
Immediately after any run completes, assert its validity:
```bash
python3 scripts/validate_meshpay_experiment.py \
  --run-dir results/conditional_liveness/scale28/e0/compact_seed20 \
  --strict
```

### Plotting Validated Results
Only runs with `validation_status == "PASS"` are aggregated into publication figures:
```bash
python3 scripts/plot_meshpay_validated_liveness.py \
  --results-dir results/conditional_liveness/scale28 \
  --claim observed_payment_outcomes \
  --output-dir figures/scale28_validated
```
