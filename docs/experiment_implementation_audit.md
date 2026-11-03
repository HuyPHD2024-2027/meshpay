# Conditional-liveness implementation audit

Current status: Gate 0 benign certification preflight PASS; Gate 1 PASS;
Gate 2 opt-in instrumentation IN PROGRESS.
The initial audit findings below remain as historical provenance. Audit date: 2026-10-29
(Europe/Paris). All implementation findings below were checked against this
working tree, not inferred from the specification or historical measurements.

## Local emulation and refactor follow-up

The user executed `results/conditional_liveness/benign_smoke_attempt02/` locally.
Strict artifact review confirms four creations, 16 authority signatures, 14
observed returned approvals, four confirmations and two recipient acceptances.
The exact epoch threshold is 666,667 of 1,000,000 voting units; each logged
certificate contains three distinct signers totaling 750,000. Dedicated network
metrics reconstruct 1,919,860 RX and 2,643,268 TX interface bytes. The minimum
per-payment observation tail exceeds 120 s. Original data was left untouched.

This passes the benign certification preflight, not scientific run eligibility.
Independent signed-certificate evidence, precise contacts/applied radio settings
and launch-time provenance are absent. The two unaccepted payments are same-host
transfers; acceptance remains distinct from confirmation. No capacity or final
E0 calibration claim follows from four completed payments.

The initial Gate 1 extractions and opt-in immutable preflight runner are now
implemented. Configuration, scenario/wireless construction, collectors, attack
lifecycle and log/observation interfaces have regression coverage. All 107
current plus unchanged historical tests pass. See `refactor_report.md` and
`EXPERIMENT_PROGRESS.md` for exact changes, limitations and commands.

Source follow-up: benchmark payment injection uses MeshPayRuntime's 900 s TTL
default. The standalone DTN CLI's 120 s and Bundle.create's 300 s defaults are
different entry points; they must not be reported as the benchmark injection TTL.

The user subsequently completed the matched post-refactor real smoke attempt02.
Artifact review and all four normalized equivalence checks passed, closing Gate 1
with 118 regression tests. Evidence is in `results/conditional_liveness/gate1_closeout/`.
Opt-in instrumentation/oracle work began after that closeout. Its real smoke,
`instrumented_smoke_attempt01`, passed with four verified certificates by the
120 s deadline; independent replay checked 23,718 events and 31 output hashes.
It remains scientifically INVALID with physical feasibility UNSUPPORTED.
Kernel radio/peer/path queries are now opt-in; their real smoke passed with
540 successful queries. All six interfaces were mesh points on channel 5 /
2432 MHz at 15 dBm. The path auditor found 806 direct and 64 intermediate-hop
sampled mesh path entries, confirming that DTN TCP peers cannot be assumed
wireless neighbors. Isolated two-node link calibration is implemented and tested;
its first real attempt failed with no verified probes, a worker/supervisor budget
mismatch, inconsistent wmediumd/kernel power and failed numeric-ID cleanup.
The repaired worker, power checks and identity-checked PHY cleanup require a real
retry. Usable mobile contact/capacity evidence remains pending.
The subsequent attempt02 cleared attempt01's two recorded radios but failed
before traffic because root sysfs could not see newly created PHYs after they
entered station namespaces. Namespace-local discovery and guarded recovery of
the two attempt02 leftovers are now implemented; attempt03 remains a required
real gate. Both failed calibrations are excluded from scientific results.
No new transit attacks, research scenarios or scientific figures were
implemented. See the current progress report for the latest test evidence.

## Earlier repair follow-up

The original audit below describes attempt01 before repairs. The missing legacy
analysis import and plot-output interface have now been repaired using original
Git sources (`HEAD^` and `98d514d8`). Only original model-construction functions
were retained under `examples/legacy_figure_models.py`, with import-only shims;
no generator CLI or synthetic measurement outputs were introduced.

The five omitted geometry/speed/start fields now propagate through the CLI to
station/mobility setup. Defaults remain unchanged; non-finite values are
rejected. New regressions failed before the fix (nine failures, one pass).
Attempt03 passed 82 tests; attempt04 adds setup-argument coverage and passed all
83 tests (11 current tests plus 72 historical tests). It contains final logs and
JUnit verification. All original tests ran unchanged from HEAD blobs
without restoring user deletions.

See `results/conditional_liveness/baseline_repair_changes/` for source provenance
and reproduced before-fix failure, and `gate0_repair_attempt04/` for final test
evidence. All earlier failures remain retained. Root access remains unavailable:
no benign measurement completed and Gate 0 remains INCOMPLETE. Framework
refactoring and later experimental stages have not been marked passed.

## Original provenance and baseline evidence

- **Verified:** branch `feat/byzantine-nodes`, HEAD
  `d5744e7dac68ef1d50a6899b4ad45c8fb5f02d58`.
- **Verified:** the initial working tree had 137 status entries, including 15
  deleted tracked test modules and many deleted figure/result artifacts. The two
  supplied protocol documents were untracked. These changes were preserved.
- **Verified:** Python 3.12.3, pytest 9.0.3, Ubuntu 24.04.5 LTS,
  kernel `7.0.0-38-generic`. Distribution metadata reports Mininet 2.3.1b4 and
  Mininet-WiFi 2.7; the checkout supplies `mn_wifi` source. See `environment.json`
  for the dependency snapshot used by the persisted test execution.
- **Verified:** `AGENT.md`, `README.md`, `SKILL.md`, `context/context.md`, both
  supplied protocol documents, attack documentation, and the specified benchmark,
  routing, storage, metrics, and controller modules were inspected.
- **Verified:** `context/byzantine/task.md`, `docs/dtn_routing_protocols.md`, and
  `docs/meshpay-formal-verification-emulation-plan.md` are absent, including from
  the current HEAD tree. Historical routing/formal documents at `953d64d2^`
  and the old actor task plan at `HEAD^` were subsequently located and read.
  These describe older designs, including eight copies and persistent stores;
  they do not establish current implementation facts. Old completion checkboxes
  were not reused. The supplied conditional-liveness stages govern this work.

Evidence root:
`results/conditional_liveness/gate0_d5744e7_attempt01/`.

| Check | Actual result | Interpretation |
| --- | --- | --- |
| Working-tree `pytest tests` | 0 tests; exit 5 | **Verified:** deleted tests cannot establish a passing baseline |
| HEAD test blobs against current implementation | 65 passed, 1 failed, 2 collection errors | **Verified:** regression baseline fails before changes to benchmark behavior |
| Unmodified benign Mininet-WiFi launch | exit 1: `*** Mininet must run as root.` | **Verified:** workload did not run; attempt INVALID |
| Privilege/kernel prerequisites | UID 1000; `sudo -n true` required a password; `mac80211_hwsim` not loaded | **Verified:** real emulation unavailable to this session |
| Wireless executable | `/usr/bin/wmediumd` exists | **Verified:** installation alone does not establish a working wireless experiment |
| Sandbox | `bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted` | **Verified:** execution required approved sandbox bypass; this did not grant root |

`baseline_report.json`, JUnit XML, complete pytest logs, unchanged HEAD test
copies, source hashes, working-tree status, and environment metadata are retained.
The historical tests were recovered into an isolated temporary view with current
implementation directories linked in; they were not restored over user deletions.
The archived copies under `head_tests/tests/` preserve the assertions actually run.

## Baseline failures and diagnosis

1. **Verified:** `test_byzantine_matrix_analysis.py` imports the absent
   `scripts.analyze_byzantine_matrix`. That module is also absent from HEAD.
2. **Verified:** `test_synthetic_attack_figures.py` imports the absent
   `scripts.packet_loss.generate_dummy_attack_data`; its targeted-load dummy
   generator import is also absent. These missing historical generators were not
   reconstructed. Generating synthetic experimental results is outside this task.
3. **Verified:** `test_authority_isolation_plot.py` invokes the absent
   `scripts/plot_authority_isolation.py`. The implementation now resides at
   `scripts/authority_isolation/plot_authority_isolation.py`. The recorded failure
   is the missing entry point, before plot behavior is exercised.
4. **Verified:** the smoke attempt produced `benchmark_config.json`, actor
   metadata, and an initial weighted committee snapshot, then failed Mininet's
   root prerequisite. `payment.log`, `network_raw.jsonl`, and `benchmark.json`
   were never produced. These artifacts are missing, not zero-valued results.

**Verified history diagnosis:** the analysis module was removed in HEAD and is
recoverable from `HEAD^`; dummy generators were removed in `8e69582e` and are
recoverable from its parent. This explains failures independently of the user's
working-tree deletions. **Planned:** reconcile legacy interfaces against these
originals, preserving assertions and keeping historical synthetic drafting code
separate from the measured framework. A selected passing subset is not a
full-suite PASS. Removed generators were not restored or executed.

## Actual implementation and manuscript differences

| Area | Audited behavior and evidence | Missing work / risk |
| --- | --- | --- |
| Single-run config | **Verified:** frozen `MeshPayBenchmarkConfig`, validation and `to_dict` live in `examples/meshpay_benchmark.py`; generic OppNet `BenchmarkConfig` lives separately in `meshpay/benchmark/config.py` | **Planned:** extract payment config without replacing the generic config or breaking imports/JSON |
| Sweep config | **Verified:** matrix `RunSpec` includes speed/area/seed and hashes its spec | **Verified defect:** `command_for()` omits speed, area and mobility-start settings; single-run `build_config()` hard-codes 200 × 200 m, 0.5–2 m/s and start 1 s. A fingerprint can describe settings never applied |
| Static positions | **Verified:** `station_params()` uses `(10 + 30*(index-1), 10, 0)` for all roles | **Verified risk:** bounds are not enforced for this line; this is not a compact, bridge, redundant bridge, or uniform random topology |
| Range | **Verified:** one common `node_range` assigned to every station | **Unsupported:** heterogeneous 20–30 m ranges |
| Mesh/SSID/channel | **Verified:** `add_wireless_links()` chooses mesh or adhoc, one SSID for the chosen medium, channel 5 and HT40+ | **Unsupported:** multiple co-channel SSID domains or verified inter-domain paths |
| Propagation | **Verified configuration:** `Mininet_wifi(link=wmediumd, wmediumd_mode=interference)`; logNormalShadowing exp 3.2, variance 2.0 | **Unsupported runtime claim:** active interference, realized propagation, asymmetric usable contacts; smoke never initialized |
| Mobility | **Verified configuration:** RandomDirection seeded with config seed; per-node bounds/velocities supplied | **Planned:** applied-parameter assertions, recorded positions/contact traces and paired replay; fix sweep fidelity first |
| Workload | **Verified:** open-loop traffic in entry point; accounts auto-derived, initial balances populated at authorities; seeded account shuffle | **Planned:** persist offered schedule and distinct RNG seeds; measure non-saturation and funding validity |
| Routing | **Verified:** common `DTNRouter` selects/exchanges bundles; Epidemic missing-bundle replication, Spray-and-Wait binary splitting/direct destination, PRoPHET predictability/budget | **Planned:** preserve algorithm decisions during extraction; do not treat kernel mesh reachability as observed DTN relay traversal |
| Spray-and-Wait copies | **Verified:** `DEFAULT_INITIAL_COPIES = 32` in `dtn/spray_and_wait.py` | **Unsupported:** planning document's previous eight-copy description |
| TTL/storage | **Verified:** `dtn/config.py` default TTL 120 s, `Bundle.create()` default 300 s; store is in memory with optional logs, not persistent bundle files | **Planned:** trace actual injection TTLs; explicit normalized TTL/buffer settings. Neither default establishes the experiment's proposed 600 s TTL |
| Attack lifecycle | **Verified:** controller separates start/cleanup and supports packet loss, load and isolation; rule operations use existing scoped tags and `iptables -w` | **Planned:** extract lifecycle/target policy incrementally; omission/delay at transit layer is absent |
| Existing Byzantine behavior | **Verified:** explicit client/authority profiles, actor selection and safety oracle exist | **Unsupported equivalence:** endpoint faults or authority isolation are not selective Byzantine transit suppression |
| Metrics | **Verified:** payment funnel, phase/cohort counts, confirmation vs acceptance, Kaplan–Meier, network metrics and CSV/JSON writer are separate modules | **Planned:** raw strict validation, per-deadline cohorts, event joins and contact oracle; retain legacy keys |
| Event durability | **Verified:** lightweight benchmark environment disables DTN `events.jsonl`/delivery logging; payment events buffer until flush; optional store logging can swallow write errors | **Planned:** explicit auditable tracing; debug retention alone does not enable complete DTN traces |
| Parsing | **Verified:** legacy JSONL readers skip malformed lines and return empty lists for missing files | **Planned:** new scientific validator must reject missing/corrupt evidence while retaining legacy reader behavior |
| Quorum | **Verified:** actual verifier checks epoch, digest, authority membership, signed units and signature, deduplicates identities, then tests `3*signed > 2*total` | **Planned:** serialize actual integer threshold `floor(2W/3)+1` and full verifiable certificates; do not infer threshold from signer count |
| Epoch adaptation | **Verified:** registry advances after configurable finalized certificate count, default 100 | **Planned:** explicit frozen-epoch control for primary study; no frozen control has been implemented |
| Certificate events | **Verified:** runtime emits signer identities, collected/total units and epoch with `confirmation_created` | **Planned:** retain full serialized signed evidence and causal approval timestamps for independent validation |
| Run validity | **Verified:** non-isolation matrix rows use `exit_code in {None, 0}` as `run_valid`; dry-run rows can therefore appear valid | **Planned:** new runs need immediate scientific validation; never import legacy `run_valid` as a scientific PASS |
| Runner cleanup/output | **Verified:** matrix invokes broad `mn -c`; single-run default deletes its prior output directory and later removes debug logs | **Planned:** independent immutable run directories/manifests and scoped lifecycle cleanup before any new experimental runner |

## Topology and offered-load sanity

- **Verified analytical calculation, not measured:** the protocol's large-area
  example has approximate degree `59*pi*25**2/1000**2 = 0.116`, ignoring boundary
  effects. It cannot be assumed to offer useful benign certification.
- **Verified configuration calculation, not measured connectivity:** the smoke
  attempt uses two clients and four authorities on the existing static 30 m
  line, nominal span 150 m, uniform configured range 300 m. This deliberately
  removes a nominal range partition as the first startup confounder. Actual
  directed contacts remain unobserved.
- **Verified configured load, not measured capacity:** 0.2 payments/s for 20 s
  (nominal four submissions), ten-second warmup and 120-second drain were
  requested. Four equal honest authorities require three distinct valid votes;
  the initial snapshot is retained. No achieved TPS/completion value exists.
- **Planned:** after startup and regression repair, use measured benign compact
  static and mobile preflights to select a useful nonsaturating load. Freeze that
  choice only after valid request → approval → certificate evidence exists.

## Proposed refactor and compatibility gates

All steps here are **planned**, not completed implementation:

1. Restore a meaningful baseline test execution without altering user deletions
   or weakening assertions. Recover missing historical implementation sources
   where possible; record unsupported interfaces explicitly.
2. Extract payment configuration and normalization into the benchmark package,
   keeping old class/function imports and CLI defaults. Add a demonstrated
   regression for omitted matrix settings before correcting their propagation.
3. Extract existing placement, radio, mobility, node-role construction and network
   samplers. Snapshot deterministic inputs/outputs and seeded decisions before
   replacing call sites; keep existing routing/financial code intact.
4. Extract controller lifecycle and observation interfaces around the existing
   selection/exchange hooks. Compare legacy packetloss/isolation/no-op fixtures.
   In particular, Spray-and-Wait mutates copy state during selection: any later
   fault hook must not silently spend or mint copies.
5. Separate strict validation/normalization from legacy permissive readers and
   report generation. Preserve all legacy keys and event names. Add manifests
   and status handling without presenting unexecuted plans as valid runs.
6. Require deterministic regression and real benign equivalence-smoke evidence
   before passing Gate 1. Only then implement Gate 2 observations/oracle, Gate 3
   transit attacks, E0–E4 scenario execution and immediate validation, followed
   by PASS-only seed-level statistics/figures.

## Reproduction

Re-run the baseline audit into a **new** directory (existing directories are
refused):

```bash
python3 scripts/audit_meshpay_baseline.py \
  --output-dir results/conditional_liveness/gate0_attempt02 \
  --recover-head-tests
```

The utility exits nonzero for the current failing software baseline. It records
test commands, JUnit results, environment, hashes, and original test blobs; it
does not invoke sudo or Mininet or implement a scientific validator.

The exact smoke command is stored in `smoke_attempt.json`. On a root-capable
emulation host, after fast regression issues are resolved, a fresh attempt is:

```bash
sudo python3 examples/meshpay_benchmark.py \
  --routing spray-and-wait --medium mesh --clients 2 --authorities 4 \
  --payment-rate 0.2 --duration 20 --warmup 10 --settle-time 120 \
  --node-range 300 --no-mobility --attack none --seed 20 --keep-debug-logs \
  --log-dir results/conditional_liveness/benign_smoke_attempt02
```

This is an existing-benchmark startup command, not an implemented E0 scenario or
a validated measurement command. Do not run the legacy matrix's broad cleanup
against unrelated networks. Retain every failed attempt and diagnose its logs.
