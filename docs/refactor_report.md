# Conditional-liveness refactor report

Status: Gate 1 PASS. The matched real Mininet-WiFi refactor smoke attempt02
passed baseline equivalence; the Gate 1 closeout passed 118 tests. Gate 2
instrumentation is now opt-in and in progress. Its real protocol/transport smoke
passed, as did the applied kernel radio smoke. Isolated link calibration is now
implemented. Its first real run was INVALID; calibration-only deadline, power
fidelity and scoped cleanup repairs are documented in `EXPERIMENT_PROGRESS.md`.
The real retry and usable mobile contact/capacity evidence remain pending.
Evidence: `results/conditional_liveness/gate1_closeout/` and
`gate1_closeout_checks01/`. Earlier counts below describe intermediate repairs.

## Baseline and evidence boundary

`results/conditional_liveness/benign_smoke_attempt02/` contains a real local
Spray-and-Wait/mesh run: 4 created, 16 authority signing events, 14 observed
approval returns, 4 certified and 2 accepted. Logged certificates contain three
distinct signers totaling 750,000 units against the actual strict integer
threshold 666,667 of 1,000,000 units. The legacy reviewer reconstructs the counts,
checks causal returns, committee arithmetic and raw interface traffic.

This is a benign certification preflight, not a scientifically eligible research
run: full signed evidence, precise contacts, applied radio/trajectory snapshots
and launch-time provenance are missing. No such evidence was fabricated. The
post-hoc review is stored separately, leaving original root-owned data intact.

## Post-refactor smoke failure and correction

The local `refactor_smoke_attempt01` exited with NameError at traffic lock
creation because the benchmark's threading import had been removed during
collector extraction. Its source hash matches the launch manifest. No payments
were submitted and no metrics report was written; the run remains INVALID.

The import is restored. Sampler cleanup now covers the complete traffic function
until the sampler is handed back for drain observation, including initialization
and terminal logging failures. This is an intentional correction of the failed
error path; normal scheduling, routing and financial behavior are preserved.
A nonzero worker exit now includes its console exception in future status errors.

Four new executable traffic tests exercise the real executor without root;
three reproduced failures before the fix. A further test verifies worker-error
reporting. The complete suite now passes 112 tests (40 current plus 72 original
historical tests), with no failures/errors/skips. Static checks found no undefined
names in the changed modules. Earlier AST/metric equivalence checks remain intact.

Evidence: `results/conditional_liveness/refactor_smoke_attempt01_diagnosis/` and
`results/conditional_liveness/refactor_stage1_fix_threading_checks01/`. Failed-run
artifacts are unchanged. The corrected attempt02 subsequently passed: configuration,
logical workload, four certificates and two acceptances match the baseline.

## Changes and compatibility

| Area | Change | Compatibility evidence |
| --- | --- | --- |
| Configuration | Existing frozen payment config/router map moved to payment_config.py | Legacy re-export, unchanged defaults/keys and pre-extraction AST fingerprint |
| Scenarios | Placement, roles/accounts, wireless setup, propagation, SSIDs/channel, mobility and build moved to scenarios.py | AST equivalence for existing helpers; seeded role/placement tests; setup call-order test |
| Collection | Existing network samplers moved to collectors.py | Pre-extraction class AST equivalence |
| Attack lifecycle | Existing start/wait/sleep/cleanup moved to AttackLifecycle mixin | AST equivalence and historical packetloss/isolation/no-op regressions |
| Routing observation | Shared payload-agnostic event normalizer | Existing time/node fields and input-copy semantics preserved; no policy selection changes |
| Metrics input | Common legacy reader plus separate strict audit reader | Old missing/corrupt-line behavior retained; full metric output matches frozen legacy result on measured logs |
| Runner | New opt-in preflight replay with immutable config/manifest and immediate review | Replay preserves baseline fields; fresh-directory refusal, source hashes, normalized workload/count comparison, bounded/scoped child handling |
| Protocol | No changes to cryptography, balances, sequence binding, votes, epochs or certificate validation | Original historical protocol tests pass |

Legacy CLI entry points retain helper/class imports. Existing single-run cleanup
and permissive metric defaults are retained for compatibility; the new runner
uses a fresh reserved output directory and passes `--no-clean`. The old matrix's
broad cleanup is not used by this runner. Neither runner execution success nor
legacy preflight PASS grants scientific validity.

The earlier baseline repair intentionally fixed ignored matrix area/speed/start
values; old direct-run defaults remain unchanged. Missing legacy analysis/plot
interfaces were restored from Git originals. Historical model-only fixtures
remain under examples and have no measurement-generation CLI.

## Verification

```bash
python3 scripts/audit_meshpay_baseline.py \
  --output-dir results/conditional_liveness/refactor_stage1_checks03 \
  --recover-head-tests \
  --preflight-run results/conditional_liveness/benign_smoke_attempt02
```

Earlier extraction results: 35 current tests and 107 combined tests passed.
The latest repair passes 40 current and 112 combined current/unchanged HEAD tests,
with zero failures/errors/skips. Original user-deleted tests were not restored.
Before-extraction code is archived under `refactor_stage1_before/`. Frozen AST
fingerprints and full normalized metric-output hashes are in
`tests/fixtures/refactor_reference.json`. Test support files and exact final
source hashes are archived alongside JUnit/full logs in the checks03 directory.

## Remaining work and deviations

- Gate 1 closeout now includes normalized legacy transport settings: payment
  TTL 900 s, 32 Spray-and-Wait copies, mesh timeout clamps and explicit unbounded
  legacy storage. Bounded primary-study settings remain later-stage work.
- Gate 2 adds a separate opt-in strict trace schema, full signed-object replay,
  forwarding acknowledgement correlation and an offline temporal oracle.
  Its tests and required real instrumented command are in `EXPERIMENT_PROGRESS.md`.
  TCP exchange observations do not establish physical one-hop contacts/capacity.
- The new runner is limited to benign equivalence preflights. It is not an E0–E4
  scenario runner or the complete Gate 5 validator. Scientific eligibility stays
  INVALID until those requirements are implemented and demonstrated.
- Same-station recipient acceptance and the old payment-summary network zeros
  are inherited issues documented in the progress report. They were not silently
  changed during extraction, nor mistaken for failed certificate collection.

No intentional new routing, attack or financial behavior was introduced.
