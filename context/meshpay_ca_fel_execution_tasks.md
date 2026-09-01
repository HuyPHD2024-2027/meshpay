# CA-FEL Implementation and Emulation Plan

This plan replaces the earlier Q-FEL plan with **CA-FEL: Contact-Aware Federated Encounter Learning for Delay-Tolerant Routing**.

MeshPay is the main case study, but payment quorum progress is only a task-utility plug-in. The proposed router, contact scheduler, model transport, and delay-aware aggregation remain usable by generic DTN applications.

## Starting state

- The local repository is already on branch **federatedLearning**.
- Do not create or switch branches.
- Reuse and extend **scripts/run_meshpay_benchmark_matrix.py** for all emulation matrices.
- Do not create a second attack-suite runner.
- The existing runner executes one attack type per invocation, so each milestone contains three matrix commands.
- Use 60 s pre-attack, 30 s attack, and 60 s recovery, followed by the configured settlement tail.

## Final comparison

| Order | Router | Role |
|---:|---|---|
| 1 | epidemic | Flooding baseline |
| 2 | spray-and-wait | Copy-bounded baseline |
| 3 | prophet | Encounter-history baseline |
| 4 | local-q | Non-federated learning ablation |
| 5 | wafl-q | WAFL-inspired direct aggregation baseline |
| 6 | cached-dfl-q | Cached-DFL-inspired cached aggregation baseline |
| 7 | ca-fel | Proposed general DTN method |

Call WAFL-Q and Cached-DFL-Q **routing adaptations** in the paper, not exact reproductions of their original supervised-learning experiments.

## Primary profile

Create **configs/ca_fel_meshpay.json** with:

| Parameter | Value |
|---|---:|
| Clients | 50 |
| Authorities | 8 |
| Area | 1000 × 1000 m |
| Per-node radio range | Seeded uniform 20–30 m |
| Speed | 1–3 m/s |
| Medium | IEEE 802.11s mesh |
| Offered payment rate | 10 payments/s |
| Pre/attack/recovery | 60/30/60 s |
| Settlement tail | 60 s |
| Packet loss | 0, 0.25, 0.50, 0.75 |
| Reachable authority power | 1.0, 0.875, 0.75 |
| Targeted load | 50 payments/s |
| Milestone seed | 20 |
| Final seeds | 20,21,22,23,24 |
| Authority weights | Frozen |
| Maximum learning share/contact | 0.10 |

If the final manuscript uses different parameters, change the profile before Task 06 and regenerate its fingerprint. Never mix different profiles in one comparison.

## Output layout

~~~text
logs/benchmarks/ca-fel/
├── matched/{packet-loss,authority-isolation,targeted-load}
├── smoke/
├── training/
├── final-online/
├── final-frozen/
└── generic-dtn/

figures/ca-fel/
├── classical/
├── after-local-q/
├── after-wafl-q/
├── after-cached-dfl-q/
├── after-ca-fel/
├── final-online/
├── final-frozen/
└── generic-dtn/
~~~

## Execution rules

1. Execute tasks in order.
2. Run tests before each commit.
3. Preserve existing logs and user changes.
4. Reuse old runs only when their shared comparison fingerprint matches and their complete run fingerprint validates the exact artifact.
5. Count application, routing-control, and learning bytes separately.
6. Use one seed at implementation milestones and five seeds only for final evidence.
7. After each router implementation, run packet loss, authority isolation, and targeted load, then redraw cumulative figures.
8. Do not infer payment performance from packet throughput alone.

---

# Phase A — Prepare the existing runner

## Task 00 — Verify the current branch and revision

Run:

~~~bash
git branch --show-current
git status --short
git rev-parse HEAD
python3 scripts/run_meshpay_benchmark_matrix.py --help
~~~

Pass when:

- the branch is federatedLearning;
- existing changes are recorded and preserved;
- the starting SHA is saved in experiment notes.

Stop if the branch is different. This plan must not switch it automatically.

---

## Task 01 — Fix topology and mobility pass-through

The current matrix runner stores area and speed in RunSpec but does not pass them to the benchmark. The benchmark currently hard-codes 200 × 200 m and 0.5–2.0 m/s. Fix this before generating comparison data.

Modify:

~~~text
scripts/run_meshpay_benchmark_matrix.py
examples/meshpay_benchmark.py
tests/test_benchmark_matrix.py
tests/test_meshpay_benchmark_config.py
~~~

Add benchmark options:

~~~text
--area-width
--area-height
--min-velocity
--max-velocity
--mobility-start
--node-range-min
--node-range-max
~~~

Requirements:

- command_for() passes every topology and mobility field;
- the benchmark no longer hard-codes area or speed;
- node ranges are deterministically drawn from 20–30 m using the run seed;
- benchmark_config.json records the requested and realized topology;
- homogeneous --node-range remains backward compatible.

Test:

~~~bash
python3 -m pytest -q tests/test_benchmark_matrix.py tests/test_meshpay_benchmark_config.py
python3 scripts/run_meshpay_benchmark_matrix.py \
  --clients 4 --authorities 4 --ranges 25 --speeds 1:3 \
  --area-width 1000 --area-height 1000 \
  --routing epidemic --attack none --seed 20
~~~

Pass when the dry-run child command contains the requested area, speed, and range settings.

Commit:

~~~text
fix: pass topology and mobility settings to benchmark
~~~

---

## Task 02 — Add safe resume and cumulative summaries

Modify or create:

~~~text
scripts/run_meshpay_benchmark_matrix.py
meshpay/benchmark/config_fingerprint.py
tests/test_benchmark_resume.py
~~~

Add:

~~~text
--resume
--append-summary
--require-config-match
~~~

Requirements:

- compute a shared comparison fingerprint from workload, topology, mobility, attack, timings, traffic, seed, authority-weight mode, and other parameters that must be identical across routers;
- compute a full run fingerprint that additionally includes router, learning mode, model/checkpoint hash, byte budget, and algorithm settings;
- exclude output paths and run index from both fingerprints;
- skip only a complete successful run with the identical full run fingerprint;
- merge summary rows by full run fingerprint, but require all rows in one comparison group to share the comparison fingerprint;
- retain previous protocols when a new router is appended;
- never accept partial or incompatible artifacts.

Test:

~~~bash
python3 -m pytest -q tests/test_benchmark_resume.py
~~~

Pass when changing a shared experimental setting changes both fingerprints, changing only the router changes the full run fingerprint but not the comparison fingerprint, and appending a router preserves previous rows.

Commit:

~~~text
feat: add safe resume and cumulative matrix summaries
~~~

---

## Task 03 — Extend the same runner for learning routers

Modify:

~~~text
scripts/run_meshpay_benchmark_matrix.py
examples/meshpay_benchmark.py
tests/test_learning_matrix_cli.py
~~~

Add router values:

~~~text
local-q
wafl-q
cached-dfl-q
ca-fel
~~~

Add CLI options:

~~~text
--profile PATH
--workload meshpay|generic-dtn
--learning-mode disabled|online|frozen
--load-model-dir PATH
--save-model-dir PATH
--learning-byte-fraction FLOAT
--authority-weight-mode frozen|dynamic
~~~

Requirements:

- JSON profile values become defaults and explicit CLI values override them;
- learning settings enter RunSpec, benchmark_config.json, summary rows, and the full run fingerprint;
- classical routers ignore model operations but record them as not applicable;
- the primary MeshPay comparison uses frozen authority weights.

Test:

~~~bash
python3 -m pytest -q tests/test_learning_matrix_cli.py
~~~

Commit:

~~~text
feat: extend existing matrix runner for federated routing
~~~

---

## Task 04 — Make all plots protocol-independent

Create or modify:

~~~text
meshpay/benchmark/routing_catalog.py
scripts/packet_loss/plot_loss_impact.py
scripts/authority_isolation/plot_authority_isolation.py
scripts/targeted_load/plot_targeted_load_emulation.py
tests/test_routing_catalog.py
tests/test_learning_plots.py
~~~

Use one shared order:

~~~python
ROUTING_ORDER = [
    "epidemic",
    "spray-and-wait",
    "prophet",
    "local-q",
    "wafl-q",
    "cached-dfl-q",
    "ca-fel",
]
~~~

Requirements:

- shared labels, colors, markers, and line styles;
- derive routers, losses, seeds, and isolation levels from data;
- never map an unknown router to Epidemic;
- support any subset of the seven routers;
- output PDF, PNG, and plotted CSV/JSON;
- display mean and 95% confidence intervals for multi-seed input.

Test:

~~~bash
python3 -m pytest -q tests/test_routing_catalog.py tests/test_learning_plots.py
~~~

Commit:

~~~text
refactor: make benchmark plots protocol independent
~~~

---

## Task 05 — Freeze and validate profiles

Create:

~~~text
configs/ca_fel_meshpay.json
configs/ca_fel_smoke.json
configs/ca_fel_generic_dtn.json
scripts/learning/validate_profile.py
tests/test_learning_profiles.py
~~~

The smoke profile uses four clients, four authorities, one payment/s, no mobility, and a short duration.

Validation rejects:

- invalid loss or learning fractions;
- empty seeds or routers;
- inconsistent attack timing;
- missing topology settings;
- dynamic authority weights in a primary comparison;
- unsupported router or workload values.

Run:

~~~bash
python3 scripts/learning/validate_profile.py configs/ca_fel_meshpay.json
python3 scripts/learning/validate_profile.py configs/ca_fel_smoke.json
python3 scripts/learning/validate_profile.py configs/ca_fel_generic_dtn.json
python3 -m pytest -q tests/test_learning_profiles.py
~~~

Commit:

~~~text
chore: freeze ca-fel comparison profiles
~~~

---

## Task 06 — Generate the matched classical baseline once

Reuse old runs only after fingerprint validation. Otherwise run:

Packet loss:

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json \
  --routing epidemic,spray-and-wait,prophet \
  --attack packetloss --attack-loss-probability 0,0.25,0.5,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/packet-loss
~~~

Authority isolation:

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json \
  --routing epidemic,spray-and-wait,prophet \
  --attack authority-isolation --isolation-mode cut \
  --isolation-reachable-power 1.0,0.875,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/authority-isolation
~~~

Targeted load:

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json \
  --routing epidemic,spray-and-wait,prophet \
  --attack load --attack-load-rate 50 --attack-target-count auto \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/targeted-load
~~~

Draw:

~~~bash
python3 scripts/packet_loss/plot_loss_impact.py \
  logs/benchmarks/ca-fel/matched/packet-loss/summary.json \
  -o figures/ca-fel/classical/packet-loss

python3 scripts/authority_isolation/plot_authority_isolation.py \
  logs/benchmarks/ca-fel/matched/authority-isolation/summary.json \
  -o figures/ca-fel/classical/authority-isolation

python3 scripts/targeted_load/plot_targeted_load_emulation.py \
  logs/benchmarks/ca-fel/matched/targeted-load \
  -o figures/ca-fel/classical/targeted-load
~~~

Pass when all three classical routers appear, raw data exists for every point, and attack validation and cleanup succeed.


---

# Phase B — Shared learning infrastructure

## Task 07 — Add an application-neutral task-utility interface

Create or modify:

~~~text
meshpay/learning/task_utility.py
meshpay/learning/events.py
dtn/router.py
tests/test_task_utility.py
tests/test_router_feedback.py
~~~

Required interface:

~~~python
class TaskUtility:
    def progress(self, event, context) -> float: ...
    def terminal_success(self, event, context) -> float: ...
~~~

The generic core uses destination delivery, delay, transmitted bytes, drops, and queue pressure. It must not import payments, authorities, signatures, or quorum classes.

Classical routers must continue working without learning hooks.

Test:

~~~bash
python3 -m pytest -q tests/test_task_utility.py tests/test_router_feedback.py
~~~

Commit:

~~~text
feat: add application-neutral routing feedback interface
~~~

---

## Task 08 — Implement one common deterministic Q learner

Create:

~~~text
meshpay/learning/q_model.py
meshpay/learning/features.py
meshpay/learning/checkpoint.py
tests/test_q_model.py
tests/test_learning_features.py
~~~

Shared feature groups:

- link-quality EWMA and inter-contact time;
- estimated contact capacity;
- peer encounter and destination history;
- local and peer buffer occupancy;
- bundle size, age, TTL, priority, and copy budget;
- recent delivery, delay, drop, and congestion feedback.

Do not include quorum or authority-weight features.

Requirements:

- deterministic seeded initialization;
- fixed schema order and schema hash;
- finite-value checks;
- reproducible serialization;
- epsilon-greedy training and deterministic evaluation;
- model version, source, and sample count.

Test:

~~~bash
python3 -m pytest -q tests/test_q_model.py tests/test_learning_features.py
~~~

Commit:

~~~text
feat: add shared deterministic q-routing learner
~~~

---

## Task 09 — Add model-update envelopes and traffic accounting

Create or modify:

~~~text
meshpay/learning/update.py
meshpay/learning/metrics.py
dtn/bundle.py
dtn/store.py
tests/test_learning_update.py
tests/test_learning_accounting.py
~~~

Each update carries:

~~~text
origin_node
update_id
model_version
feature_schema_hash
model_hash
sample_count
origin_generation_counter
receiver_first_seen_monotonic
hop_count
encoded_bytes
authentication_tag
~~~

Do not assume synchronized clocks. Use origin-local versions, receiver-observed residence time, and hop count. Treat wall-clock timestamps as advisory.

Record separately:

~~~text
application_tx_bytes/application_rx_bytes
routing_control_tx_bytes/routing_control_rx_bytes
learning_tx_bytes/learning_rx_bytes
learning_updates_sent/received/rejected
~~~

Test:

~~~bash
python3 -m pytest -q tests/test_learning_update.py tests/test_learning_accounting.py
~~~

Pass when duplicates, corrupt payloads, schema mismatches, and non-finite updates are rejected and learning bytes are never counted as application goodput.

Commit:

~~~text
feat: add delay-tolerant model updates and accounting
~~~

---

# Phase C — Local-Q ablation

## Task 10 — Implement Local-Q

Create or modify:

~~~text
dtn/local_q.py
examples/meshpay_benchmark.py
scripts/run_meshpay_benchmark_matrix.py
tests/test_local_q.py
~~~

Requirements:

- subclass the existing router interface;
- use the shared Q model and generic utility;
- learn only from local encounters;
- never send or aggregate model updates;
- always permit direct destination delivery;
- respect TTL, buffer, and native copy rules;
- use a documented classical fallback before sufficient observations exist.

Test:

~~~bash
python3 -m pytest -q tests/test_local_q.py tests/test_q_model.py
~~~

Commit:

~~~text
feat: implement local q-routing ablation
~~~

---

## Task 11 — Smoke-test Local-Q

Run:

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error \
  --profile configs/ca_fel_smoke.json \
  --routing local-q --attack none --seed 20 \
  --learning-mode online \
  --output-root logs/benchmarks/ca-fel/smoke/local-q
~~~

Inspect:

~~~bash
python3 -m json.tool logs/benchmarks/ca-fel/smoke/local-q/summary.json > /dev/null
rg -n "Traceback|non-finite|schema mismatch|learning_" logs/benchmarks/ca-fel/smoke/local-q
~~~

Pass when payments confirm, local Q updates occur, processes exit cleanly, and learning network bytes remain zero.

---

## Task 12 — Run Local-Q under all three attacks

Append Local-Q:

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing local-q --learning-mode online \
  --attack packetloss --attack-loss-probability 0,0.25,0.5,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/packet-loss

sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing local-q --learning-mode online \
  --attack authority-isolation --isolation-mode cut \
  --isolation-reachable-power 1.0,0.875,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/authority-isolation

sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing local-q --learning-mode online \
  --attack load --attack-load-rate 50 --attack-target-count auto \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/targeted-load
~~~

Redraw:

~~~bash
python3 scripts/packet_loss/plot_loss_impact.py logs/benchmarks/ca-fel/matched/packet-loss/summary.json -o figures/ca-fel/after-local-q/packet-loss
python3 scripts/authority_isolation/plot_authority_isolation.py logs/benchmarks/ca-fel/matched/authority-isolation/summary.json -o figures/ca-fel/after-local-q/authority-isolation
python3 scripts/targeted_load/plot_targeted_load_emulation.py logs/benchmarks/ca-fel/matched/targeted-load -o figures/ca-fel/after-local-q/targeted-load
~~~

Pass when all four routers appear. Record whether learning itself helps before federation is added.

---

# Phase D — WAFL-Q baseline

## Task 13 — Implement WAFL-Q

Create or modify:

~~~text
dtn/wafl_q.py
examples/meshpay_benchmark.py
scripts/run_meshpay_benchmark_matrix.py
tests/test_wafl_q.py
~~~

Requirements:

- reuse Local-Q state, actions, reward, replication, and fallback;
- exchange only current models of directly encountered peers;
- never relay a third party’s model;
- validate schema, version, size, and finite values;
- aggregate with one documented sample-aware pairwise rule;
- respect the shared learning-byte fraction;
- do not add caching, robust multi-source aggregation, or MeshPay-specific utility.

Test:

~~~bash
python3 -m pytest -q tests/test_wafl_q.py
~~~

Commit:

~~~text
feat: implement wafl-inspired q-routing baseline
~~~

---

## Task 14 — Smoke-test WAFL-Q

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error \
  --profile configs/ca_fel_smoke.json \
  --routing wafl-q --attack none --seed 20 \
  --learning-mode online \
  --output-root logs/benchmarks/ca-fel/smoke/wafl-q
~~~

Pass when at least one direct model exchange succeeds, payments operate, learning bytes are positive, and no relayed third-party update is accepted.

---

## Task 15 — Run WAFL-Q under all three attacks

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing wafl-q --learning-mode online \
  --attack packetloss --attack-loss-probability 0,0.25,0.5,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/packet-loss

sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing wafl-q --learning-mode online \
  --attack authority-isolation --isolation-mode cut \
  --isolation-reachable-power 1.0,0.875,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/authority-isolation

sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing wafl-q --learning-mode online \
  --attack load --attack-load-rate 50 --attack-target-count auto \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/targeted-load
~~~

Redraw:

~~~bash
python3 scripts/packet_loss/plot_loss_impact.py logs/benchmarks/ca-fel/matched/packet-loss/summary.json -o figures/ca-fel/after-wafl-q/packet-loss
python3 scripts/authority_isolation/plot_authority_isolation.py logs/benchmarks/ca-fel/matched/authority-isolation/summary.json -o figures/ca-fel/after-wafl-q/authority-isolation
python3 scripts/targeted_load/plot_targeted_load_emulation.py logs/benchmarks/ca-fel/matched/targeted-load -o figures/ca-fel/after-wafl-q/targeted-load
~~~

Pass when all five routers appear. Record delivery, finality, adaptation time, and learning-byte cost relative to Local-Q and PRoPHET.


---

# Phase E — Cached-DFL-Q baseline

## Task 16 — Implement a bounded model cache

Create:

~~~text
meshpay/learning/model_cache.py
tests/test_model_cache.py
~~~

Each entry stores origin, version, hash, sample count, receiver-observed age, hop count, and encoded update.

Requirements:

- one active version per origin;
- duplicate and version-rollback rejection;
- deterministic entry and byte bounds;
- provenance retained through relaying;
- receiver-observed age instead of synchronized clocks;
- bounded models transmitted per contact.

Test:

~~~bash
python3 -m pytest -q tests/test_model_cache.py
~~~

Commit:

~~~text
feat: add bounded delay-tolerant model cache
~~~

---

## Task 17 — Implement Cached-DFL-Q

Create or modify:

~~~text
dtn/cached_dfl_q.py
examples/meshpay_benchmark.py
scripts/run_meshpay_benchmark_matrix.py
tests/test_cached_dfl_q.py
~~~

Requirements:

- retain WAFL-Q state, actions, generic reward, and fallback;
- exchange the current model and a bounded cached subset;
- weight accepted models by sample count, receiver-observed age, and hop count;
- use the same learning-byte fraction as WAFL-Q;
- log cache hit, miss, eviction, relay, age, hop, and byte metrics;
- do not add CA-FEL contact scheduling or MeshPay utility.

Test:

~~~bash
python3 -m pytest -q tests/test_cached_dfl_q.py tests/test_model_cache.py
~~~

Commit:

~~~text
feat: implement cached-dfl-inspired q-routing baseline
~~~

---

## Task 18 — Smoke-test Cached-DFL-Q

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error \
  --profile configs/ca_fel_smoke.json \
  --routing cached-dfl-q --attack none --seed 20 \
  --learning-mode online \
  --output-root logs/benchmarks/ca-fel/smoke/cached-dfl-q
~~~

Pass when a model is relayed beyond its source’s direct encounter, cache metrics are consistent, expired updates are rejected, and payments still confirm.

---

## Task 19 — Run Cached-DFL-Q under all three attacks

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing cached-dfl-q --learning-mode online \
  --attack packetloss --attack-loss-probability 0,0.25,0.5,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/packet-loss

sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing cached-dfl-q --learning-mode online \
  --attack authority-isolation --isolation-mode cut \
  --isolation-reachable-power 1.0,0.875,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/authority-isolation

sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing cached-dfl-q --learning-mode online \
  --attack load --attack-load-rate 50 --attack-target-count auto \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/targeted-load
~~~

Redraw:

~~~bash
python3 scripts/packet_loss/plot_loss_impact.py logs/benchmarks/ca-fel/matched/packet-loss/summary.json -o figures/ca-fel/after-cached-dfl-q/packet-loss
python3 scripts/authority_isolation/plot_authority_isolation.py logs/benchmarks/ca-fel/matched/authority-isolation/summary.json -o figures/ca-fel/after-cached-dfl-q/authority-isolation
python3 scripts/targeted_load/plot_targeted_load_emulation.py logs/benchmarks/ca-fel/matched/targeted-load -o figures/ca-fel/after-cached-dfl-q/targeted-load
~~~

Pass when all six routers appear. Record whether caching improves application delivery or only model dissemination, and quantify stale-model and byte costs.

---

# Phase F — Proposed CA-FEL router

## Task 20 — Implement contact-capacity estimation

Create:

~~~text
meshpay/learning/contact_estimator.py
tests/test_contact_estimator.py
~~~

Use contact elapsed time, recent peer-contact durations, throughput/loss EWMA, bytes already transferred, and an uncertainty margin.

Estimate conservatively:

~~~text
remaining_capacity =
    conservative_rate * conservative_remaining_duration
~~~

Do not use future-contact knowledge or synchronized clocks.

Test:

~~~bash
python3 -m pytest -q tests/test_contact_estimator.py
~~~

Pass when capacity is finite and non-negative, decreases for shorter/lossier contacts, and is deterministic for one trace and seed.

Commit:

~~~text
feat: add conservative encounter capacity estimator
~~~

---

## Task 21 — Implement joint application/model scheduling

Create:

~~~text
meshpay/learning/contact_scheduler.py
tests/test_contact_scheduler.py
~~~

At each contact choose application bundles, model updates/deltas, transmission order, and bytes for each traffic class.

Use:

~~~text
priority(item) = expected_utility_gain(item) / encoded_size(item)
~~~

Enforce:

~~~text
application_bytes + learning_bytes <= estimated_contact_capacity
learning_bytes <= learning_byte_fraction * estimated_contact_capacity
~~~

Direct destination delivery and urgent application traffic override learning traffic.

Test:

~~~bash
python3 -m pytest -q tests/test_contact_scheduler.py
~~~

Pass when no schedule exceeds capacity, learning cannot consume the full contact, and a small useful delta can outrank a large low-utility model.

Commit:

~~~text
feat: jointly schedule application and model traffic
~~~

---

## Task 22 — Implement delay- and provenance-aware aggregation

Create:

~~~text
meshpay/learning/delay_aware_aggregation.py
meshpay/learning/policy_validator.py
tests/test_delay_aware_aggregation.py
tests/test_policy_validator.py
~~~

Pipeline:

1. verify origin and schema;
2. reject duplicates and version rollback;
3. reject non-finite values;
4. clip update norms;
5. compute receiver-observed residence age;
6. down-weight age and hop count;
7. cap each origin’s total contribution;
8. count contributor diversity, not duplicate paths;
9. use robust aggregation only with enough independent origins;
10. validate the candidate on a bounded replay buffer;
11. retain the previous policy on failure.

Example weight:

~~~text
alpha_k =
    sample_weight_k
    * exp(-rho * receiver_age_k)
    * exp(-kappa * hop_count_k)
    * diversity_factor_k
    * validation_factor_k
~~~

Test:

~~~bash
python3 -m pytest -q tests/test_delay_aware_aggregation.py tests/test_policy_validator.py
~~~

Pass when stale influence decreases monotonically, per-origin influence is bounded, duplicate-path copies do not multiply weight, and fallback works with small contact groups.

Commit:

~~~text
feat: add robust delay-aware encounter aggregation
~~~

---

## Task 23 — Add portable task-utility adapters

Create:

~~~text
meshpay/learning/utilities/generic_dtn.py
meshpay/learning/utilities/meshpay.py
tests/test_generic_dtn_utility.py
tests/test_meshpay_utility.py
~~~

Generic utility includes destination delivery, progress, delay, bytes, buffer pressure, drops, optional energy, and model staleness.

The MeshPay adapter adds returned valid-signature progress, certificate confirmation, and acceptance. Invalid, duplicate, or replayed signatures earn no reward.

The CA-FEL router imports only TaskUtility; it must not import MeshPay classes.

Test:

~~~bash
python3 -m pytest -q tests/test_generic_dtn_utility.py tests/test_meshpay_utility.py
~~~

Commit:

~~~text
feat: add generic and meshpay task utility adapters
~~~

---

## Task 24 — Integrate CA-FEL

Create or modify:

~~~text
dtn/ca_fel.py
examples/meshpay_benchmark.py
scripts/run_meshpay_benchmark_matrix.py
tests/test_ca_fel.py
~~~

Requirements:

- same base learner as other learning routers;
- contact-capacity estimation;
- joint application/model scheduling;
- sparse or quantized delta selection;
- store-carry-forward update relay;
- delay-, hop-, provenance-, and diversity-aware aggregation;
- learning-byte and application non-starvation bounds;
- selected TaskUtility adapter;
- per-component reward and scheduling logs;
- direct delivery and DTN persistence preserved.

Add ablation switches:

~~~text
--ca-fel-disable-contact-budget
--ca-fel-disable-update-relay
--ca-fel-disable-staleness
--ca-fel-disable-source-cap
--ca-fel-disable-task-utility
~~~

Test:

~~~bash
python3 -m pytest -q \
  tests/test_ca_fel.py \
  tests/test_contact_estimator.py \
  tests/test_contact_scheduler.py \
  tests/test_delay_aware_aggregation.py
~~~

Commit:

~~~text
feat: implement contact-aware federated encounter router
~~~

---

## Task 25 — Smoke-test and fault-test CA-FEL

Smoke:

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error \
  --profile configs/ca_fel_smoke.json \
  --routing ca-fel --attack none --seed 20 \
  --learning-mode online --learning-byte-fraction 0.10 \
  --output-root logs/benchmarks/ca-fel/smoke/ca-fel
~~~

Inject in unit/integration tests:

- duplicate update ID;
- lower model version;
- non-finite or excessive update;
- one origin relayed through several paths;
- contact ending early;
- too few independent origins;
- locally invalid candidate policy.

Pass when faults are rejected without crashing, rollback retains a valid policy, payments deliver, and measured learning bytes respect the contact budget.

---

## Task 26 — Run CA-FEL under all three attacks

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing ca-fel \
  --learning-mode online --learning-byte-fraction 0.10 \
  --attack packetloss --attack-loss-probability 0,0.25,0.5,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/packet-loss

sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing ca-fel \
  --learning-mode online --learning-byte-fraction 0.10 \
  --attack authority-isolation --isolation-mode cut \
  --isolation-reachable-power 1.0,0.875,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/authority-isolation

sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json --routing ca-fel \
  --learning-mode online --learning-byte-fraction 0.10 \
  --attack load --attack-load-rate 50 --attack-target-count auto \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/matched/targeted-load
~~~

Redraw:

~~~bash
python3 scripts/packet_loss/plot_loss_impact.py logs/benchmarks/ca-fel/matched/packet-loss/summary.json -o figures/ca-fel/after-ca-fel/packet-loss
python3 scripts/authority_isolation/plot_authority_isolation.py logs/benchmarks/ca-fel/matched/authority-isolation/summary.json -o figures/ca-fel/after-ca-fel/authority-isolation
python3 scripts/targeted_load/plot_targeted_load_emulation.py logs/benchmarks/ca-fel/matched/targeted-load -o figures/ca-fel/after-ca-fel/targeted-load
~~~

Pass when all seven routers appear, every point has raw artifacts, and application, control, and learning bytes remain distinguishable. Do not claim superiority from seed 20 alone.


---

# Phase G — Demonstrate general DTN applicability

## Task 27 — Add a generic DTN workload to the same runner

Create or modify:

~~~text
examples/dtn_routing_benchmark.py
scripts/run_meshpay_benchmark_matrix.py
configs/ca_fel_generic_dtn.json
tests/test_generic_dtn_benchmark.py
~~~

Keep the existing runner name. With **--workload generic-dtn**, it dispatches to the generic benchmark.

The workload contains:

- reproducible random unicast pairs;
- multiple bundle sizes, priorities, and TTLs;
- open-loop offered bundle rate;
- the same topology, mobility, wireless, buffers, and attack controller;
- no MeshPay, authority, signature, or quorum imports.

Generalized disruptions:

- packetloss;
- service-isolation for critical destination/gateway nodes;
- load for hotspot congestion.

Generic metrics:

~~~text
created_bundles
delivered_bundles
delivery_ratio
end_to_end_delay
hop_count
overhead_ratio
buffer_drops
application_bytes
learning_bytes
time_to_recover
per_flow_fairness
~~~

Test:

~~~bash
python3 -m pytest -q tests/test_generic_dtn_benchmark.py
~~~

Pass when all seven routers run without MeshPay objects and generic output contains no payment/quorum fields.

Commit:

~~~text
feat: add generic dtn workload to existing matrix runner
~~~

---

## Task 28 — Plot and run one-seed generic validation

Create:

~~~text
scripts/generic_dtn/plot_generic_dtn_results.py
tests/test_generic_dtn_plots.py
~~~

Figures:

- delivery ratio, delay, and overhead versus loss;
- delivery and recovery during service isolation;
- delivery and buffer drops under hotspot load;
- application versus learning bytes;
- per-flow fairness.

Run:

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_generic_dtn.json --workload generic-dtn \
  --routing epidemic,spray-and-wait,prophet,local-q,wafl-q,cached-dfl-q,ca-fel \
  --attack packetloss --attack-loss-probability 0,0.25,0.5,0.75 --seed 20 \
  --output-root logs/benchmarks/ca-fel/generic-dtn/packet-loss

sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_generic_dtn.json --workload generic-dtn \
  --routing epidemic,spray-and-wait,prophet,local-q,wafl-q,cached-dfl-q,ca-fel \
  --attack service-isolation \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 --seed 20 \
  --output-root logs/benchmarks/ca-fel/generic-dtn/service-isolation

sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_generic_dtn.json --workload generic-dtn \
  --routing epidemic,spray-and-wait,prophet,local-q,wafl-q,cached-dfl-q,ca-fel \
  --attack load --attack-load-rate 50 --attack-target-count auto --seed 20 \
  --output-root logs/benchmarks/ca-fel/generic-dtn/targeted-load

python3 scripts/generic_dtn/plot_generic_dtn_results.py \
  logs/benchmarks/ca-fel/generic-dtn \
  -o figures/ca-fel/generic-dtn/single-seed
~~~

Pass when all seven routers appear without the MeshPay utility adapter. Report generic and MeshPay conclusions separately.

---

# Phase H — Train and produce final evidence

## Task 29 — Implement explicit learning modes and checkpoints

Modify:

~~~text
meshpay/learning/checkpoint.py
dtn/local_q.py
dtn/wafl_q.py
dtn/cached_dfl_q.py
dtn/ca_fel.py
examples/meshpay_benchmark.py
scripts/run_meshpay_benchmark_matrix.py
tests/test_learning_modes.py
~~~

Modes:

| Mode | Behavior |
|---|---|
| disabled | Classical routers; no learning |
| online | Load optional checkpoint, continue learning and model exchange |
| frozen | Load checkpoint, disable updates and model exchange |

Checkpoint metadata includes router/version, schema hash, model hash, training profile and seeds, observation count, aggregation settings, and Git revision.

Test:

~~~bash
python3 -m pytest -q tests/test_learning_modes.py
~~~

Pass when frozen parameters do not change, frozen learning bytes equal zero, online mode continues training, and incompatible checkpoints fail before emulation.

Commit:

~~~text
feat: add reproducible learning modes and checkpoints
~~~

---

## Task 30 — Train policies with the existing matrix runner

Use training seeds that are disjoint from evaluation seeds:

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error \
  --profile configs/ca_fel_meshpay.json \
  --routing local-q,wafl-q,cached-dfl-q,ca-fel \
  --attack none --duration 1800 --seed 10,11,12 \
  --learning-mode online \
  --save-model-dir logs/benchmarks/ca-fel/training/checkpoints \
  --output-root logs/benchmarks/ca-fel/training/runs
~~~

Required outputs:

- validated checkpoints;
- model hashes and manifest;
- learning curves;
- application and learning byte curves;
- checkpoint selection rule fixed before final testing.

Pass when every checkpoint reloads and no final seed 20–24 influenced checkpoint selection.

---

## Task 31 — Run final five-seed online MeshPay matrices

Packet loss:

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json \
  --routing epidemic,spray-and-wait,prophet,local-q,wafl-q,cached-dfl-q,ca-fel \
  --learning-mode online \
  --load-model-dir logs/benchmarks/ca-fel/training/checkpoints \
  --attack packetloss --attack-loss-probability 0,0.25,0.5,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 \
  --seed 20,21,22,23,24 \
  --output-root logs/benchmarks/ca-fel/final-online/packet-loss
~~~

Authority isolation:

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json \
  --routing epidemic,spray-and-wait,prophet,local-q,wafl-q,cached-dfl-q,ca-fel \
  --learning-mode online \
  --load-model-dir logs/benchmarks/ca-fel/training/checkpoints \
  --attack authority-isolation --isolation-mode cut \
  --isolation-reachable-power 1.0,0.875,0.75 \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 \
  --seed 20,21,22,23,24 \
  --output-root logs/benchmarks/ca-fel/final-online/authority-isolation
~~~

Targeted load:

~~~bash
sudo python3 scripts/run_meshpay_benchmark_matrix.py \
  --execute --no-sudo --continue-on-error --resume --append-summary --require-config-match \
  --profile configs/ca_fel_meshpay.json \
  --routing epidemic,spray-and-wait,prophet,local-q,wafl-q,cached-dfl-q,ca-fel \
  --learning-mode online \
  --load-model-dir logs/benchmarks/ca-fel/training/checkpoints \
  --attack load --attack-load-rate 50 --attack-target-count auto \
  --attack-tpre 60 --attack-tatk 30 --attack-tpost 60 \
  --seed 20,21,22,23,24 \
  --output-root logs/benchmarks/ca-fel/final-online/targeted-load
~~~

Draw:

~~~bash
python3 scripts/packet_loss/plot_loss_impact.py logs/benchmarks/ca-fel/final-online/packet-loss/summary.json -o figures/ca-fel/final-online/packet-loss
python3 scripts/authority_isolation/plot_authority_isolation.py logs/benchmarks/ca-fel/final-online/authority-isolation/summary.json -o figures/ca-fel/final-online/authority-isolation
python3 scripts/targeted_load/plot_targeted_load_emulation.py logs/benchmarks/ca-fel/final-online/targeted-load -o figures/ca-fel/final-online/targeted-load
~~~

Primary MeshPay metrics:

- created, confirmed, and accepted TPS;
- offered confirmation and acceptance rates;
- time to quorum and acceptance latency;
- payment funnel and backlog;
- post-restoration recovery;
- reachable authority power;
- application, control, and learning bytes;
- confirmed payments per transmitted MB.

Pass when every condition has five valid seeds or an explicit missing-run record, with confidence intervals computed across seeds rather than time bins.

---

## Task 32 — Run the frozen-policy control

Repeat the three Task 31 commands with:

~~~text
--learning-mode frozen
--output-root logs/benchmarks/ca-fel/final-frozen/<attack>
~~~

Draw into:

~~~text
figures/ca-fel/final-frozen/<attack>
~~~

Pass when frozen learning bytes are zero and online-versus-frozen differences are explicitly reported. Reuse identical classical results only after fingerprint compatibility is established.

---

## Task 33 — Run final generic-DTN evidence

Repeat Task 28 using:

~~~text
--seed 20,21,22,23,24
--load-model-dir logs/benchmarks/ca-fel/training/checkpoints
--output-root logs/benchmarks/ca-fel/generic-dtn/final/<attack>
~~~

Draw into:

~~~text
figures/ca-fel/generic-dtn/final
~~~

Pass when generic results use no MeshPay utility, contain five-seed confidence intervals, and compare CA-FEL with all six baselines.

---

## Task 34 — Run CA-FEL ablations

Ablate one mechanism at a time:

1. contact-capacity budget;
2. store-carry-forward model relay;
3. staleness/hop weighting;
4. per-source cap;
5. candidate validation and rollback;
6. application task utility;
7. learning-byte fractions 0.02, 0.05, 0.10, and 0.20;
8. full model versus sparse/quantized delta.

Run seed 20 first. Promote an ablation to all five seeds only if it shows a meaningful mechanism effect.

Measure application delivery, MeshPay finality, delay, recovery, application/learning bytes, rejected updates, model age/hops, source diversity, capacity utilization, and buffer drops.

Pass when every ablation changes exactly one mechanism and the full CA-FEL configuration is included as the control.

---

## Task 35 — Validate figures and write findings

Checklist:

- every point maps to raw logs and one fingerprint;
- all expected routers and seeds are present;
- the 60/30/60 phases are correctly marked;
- means and intervals use seeds as replicates;
- packet/network throughput is not called payment throughput;
- confirmation and acceptance remain distinct;
- learning bytes are included in total overhead;
- attacks were installed, validated, removed, and followed by recovery observation;
- generic-DTN and MeshPay findings are separated;
- neutral and negative results are retained.

Answer these research questions:

1. Does Local-Q improve on classical heuristics?
2. Does direct WAFL-style federation improve on Local-Q?
3. Does Cached-DFL-style relaying improve on direct exchange?
4. Does CA-FEL improve useful delivery per transmitted byte?
5. What is the operational cost of online federation?
6. Does CA-FEL recover faster after loss, isolation, and hotspot load?
7. Do stale or overrepresented updates harm the baselines?
8. Do CA-FEL gains remain after removing the MeshPay utility?
9. Does the MeshPay adapter add finality gains beyond generic delivery gains?

Use this contribution statement only if supported by the results:

> CA-FEL is a decentralized federated encounter-routing framework that jointly allocates short contact capacity between application bundles and learning updates, propagates selected knowledge through store-carry-forward contacts, and limits delayed or overrepresented model influence without continuous connectivity or a central aggregator. MeshPay instantiates CA-FEL’s task-utility interface for offline payment finality, while a separate generic DTN workload evaluates application-independent delivery, delay, overhead, and recovery.

Final deliverables:

~~~text
logs/benchmarks/ca-fel/final-online/
logs/benchmarks/ca-fel/final-frozen/
logs/benchmarks/ca-fel/generic-dtn/final/
figures/ca-fel/final-online/
figures/ca-fel/final-frozen/
figures/ca-fel/generic-dtn/final/
docs/ca_fel_experiment_manifest.md
docs/ca_fel_results.md
~~~

---

# Milestones

| Milestone | Task | Compared routers | Required suites |
|---|---:|---:|---|
| M0 | 06 | 3 | Three MeshPay attacks |
| M1 | 12 | 4 | Three MeshPay attacks |
| M2 | 15 | 5 | Three MeshPay attacks |
| M3 | 19 | 6 | Three MeshPay attacks |
| M4 | 26 | 7 | Three MeshPay attacks |
| M5 | 28 | 7 | Three generic disruptions |
| M6 | 31–33 | 7 × 5 seeds | Online, frozen, and generic |

Do not jump directly from implementation to the final matrix. Each milestone catches router registration, cleanup, metric, cumulative-summary, and plotting errors while the failure surface is still small.
