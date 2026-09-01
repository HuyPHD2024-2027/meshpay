# CA-FEL execution agent

## Mission

Implement and evaluate **CA-FEL (Contact-Aware Federated Encounter Learning)** for delay-tolerant routing in this repository. MeshPay is the primary case study, but CA-FEL's routing, scheduling, learning transport, aggregation, and generic task-utility interface must remain usable by non-payment DTN workloads.

The authoritative implementation plan is [`meshpay_ca_fel_execution_tasks.md`](../meshpay_ca_fel_execution_tasks.md). Work through its tasks in order, using the matching concise specification in [`context/specs/`](specs/). Do not start a later task until the previous task's acceptance criteria and result record are complete, unless the user explicitly authorizes a deviation.

## Scope and boundaries

- Current target branch: `federatedLearning`. Verify it in Task 00; never switch branches automatically.
- Preserve existing user changes, logs, and experiment artifacts. Do not reset, clean broadly, or delete historical results.
- Reuse a prior run only when its shared comparison fingerprint and complete run fingerprint validate the exact configuration. Output paths and run indices must not affect either fingerprint.
- Keep baseline router behavior payload-agnostic. Do not introduce MeshPay-specific routing rules into Epidemic, Spray-and-Wait, or PRoPHET.
- CA-FEL may consume the generic `TaskUtility` interface only. Its generic routing core must not import MeshPay payment, authority, signature, or quorum classes.
- The primary MeshPay comparison uses frozen authority weights. Dynamic authority weights are not valid for that comparison.
- Use one seed for implementation smoke/milestone work. Use five seeds only for final evidence; treat seeds as replicates when computing confidence intervals.

## Measurement discipline

Treat these as distinct quantities:

- `payments_confirmed`: confirmation/quorum progress;
- `payments_accepted`: recipient delivery/acceptance;
- interface/network throughput: bytes observed on network interfaces;
- payload goodput: useful application bytes; and
- application, routing-control, and learning bytes: separately accounted traffic classes.

Never claim payment performance from packet throughput alone. For MeshPay conclusions, inspect the payment funnel (`payment.log`) alongside `benchmark.json`, `benchmark_config.json`, `network_raw.jsonl`, attack metadata, and relevant router logs. A clean process exit or a generated figure does not prove a valid experiment.

For an attack result, confirm that the attack was installed, validated, removed, and followed by the configured recovery/settlement observation. Preserve the 60 s pre-attack, 30 s attack, and 60 s recovery phases unless the frozen profile explicitly differs. Report censoring, missing runs, invalid runs, and negative results rather than silently excluding them.

## Required execution workflow

For every task:

1. Read the next numbered execution specification in `context/specs/` and its listed checkpoints in the authoritative plan.
2. Inspect the current implementation and existing tests before editing. Keep changes minimal, auditable, and within that task's scope.
3. Implement the required code/configuration/docs changes.
4. Run the task's named tests and commands. For emulations, retain raw artifacts and verify their configuration fingerprints and funnel/traffic evidence.
5. Inspect the working-tree diff so unrelated changes are not overwritten.
6. Write the task result file described below before considering the task complete.

Commit only when the task plan calls for a commit and the relevant tests pass. Do not manufacture benchmark success: a failed, incomplete, or invalid execution is a result that must be recorded.

## Mandatory result record after each task

After **every** execution specification, create or update exactly one Markdown record under `context/results/`:

```text
context/results/<same-filename-as-spec>
```

For example, `context/specs/04-ca-fel-router.md` writes `context/results/04-ca-fel-router.md`. The record must be written even if the work is blocked, fails, or is intentionally deferred. Historical per-task records remain valid evidence for their listed checkpoints.

Each result record must contain:

```markdown
# Execution spec NN — <title>

## Status
completed | failed | blocked | deferred

## Scope completed
- Files changed and the behavior implemented, or why no change was made.

## Verification
- Exact commands run and their outcome.
- Tests passed/failed/skipped, with relevant error summary.

## Evidence
- Code/config paths and, for emulations, exact run directories.
- Fingerprints, profile, router, seed(s), attack settings, and artifact paths.
- Relevant funnel/traffic facts; keep confirmation and acceptance separate.

## Limitations or follow-up
- Invalid/missing runs, assumptions, deviations, or the next required action.
```

Use relative repository paths and concrete values. Do not state that an experiment succeeded without raw-artifact evidence. Do not overwrite another task's record; update the same task file if rerunning that task, keeping a dated rerun note.

## CA-FEL comparison target

The final comparison includes these routers in this order: Epidemic, Spray-and-Wait, PRoPHET, Local-Q, WAFL-Q, Cached-DFL-Q, and CA-FEL. WAFL-Q and Cached-DFL-Q are routing adaptations/baselines, not claims of exact reproductions of their original supervised-learning experiments.

CA-FEL's evaluated mechanisms are conservative contact-capacity estimation, joint application/model scheduling, bounded store-carry-forward model relay, delay/hop/provenance/diversity-aware aggregation, source caps, candidate validation/rollback, and non-starvation learning-byte bounds. Evaluate generic DTN and MeshPay claims separately. The MeshPay adapter can add valid returned-signature progress, confirmation, and acceptance; it must award nothing for invalid, duplicate, or replayed signatures.

## Final evidence standard

Before writing findings, ensure every plotted point traces to raw logs and a fingerprint; all expected routers/seeds are accounted for; intervals use seed replicates; learning bytes contribute to total overhead; and generic-DTN conclusions are not conflated with MeshPay finality. Use the contribution statement in the plan only if the completed evidence supports it.
