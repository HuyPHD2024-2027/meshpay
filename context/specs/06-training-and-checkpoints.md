# 06 — Training and checkpoints

Original checkpoints: Tasks 29–30. This specification makes learning-state provenance reproducible before final evaluation.

## What it does

Adds explicit disabled/online/frozen semantics and serializes validated checkpoints, then trains every learning router on seeds disjoint from final evaluation.

## What changes

- Update shared checkpoint implementation and all four learning routers.
- Extend benchmark and matrix runner mode/model handling; add `tests/test_learning_modes.py`.
- Produce checkpoint manifest and training curves under `logs/benchmarks/ca-fel/training/`.

## How it changes behavior

`disabled` is for classical routers and performs no learning. `online` optionally loads a compatible checkpoint, continues local learning, and (for federated routers) exchanges updates. `frozen` loads a compatible checkpoint, disables parameter updates and model exchange, and therefore emits zero learning bytes. Every checkpoint includes router/version, feature schema hash, model hash, training profile/seeds, observation count, aggregation settings, and Git revision. Incompatible router/schema/checkpoint metadata must fail before emulation.

Train Local-Q, WAFL-Q, Cached-DFL-Q, and CA-FEL with the source-plan no-attack 1800-second matrix at seeds 10, 11, and 12. Save models and raw runs separately. Fix the selection rule before looking at seeds 20–24; no final seed can select or tune a checkpoint.

## Impact and expected result

Final online/frozen comparisons can distinguish adaptation during evaluation from benefits already contained in a pretrained policy. Expected output: validated reloadable checkpoints, hashes/manifest, learning curves, application and learning byte curves, and a documented checkpoint choice.

## Verification and result record

Run the learning-mode tests. Reload every selected checkpoint in a clean process; prove frozen model values remain unchanged and learning bytes are zero. In `context/results/06-training-and-checkpoints.md`, record training profile/seeds, Git revision, each checkpoint/model/schema hash, selection rule, reload evidence, curve paths, and any failed/incompatible checkpoint.
