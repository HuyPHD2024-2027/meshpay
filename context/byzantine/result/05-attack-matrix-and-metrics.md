# Task 05 — Add actor-aware attack targeting, matrix generation, and metrics

## Status

**Complete (implementation and dry-run verification).** Privileged Mininet-WiFi
emulation remains Task 06 work.

## Changes

- [x] Added deterministic actor-aware selection in `attacks/actor_targeting.py`.
  Every target has a name, role (`user`/`authority`), and class
  (`honest`/`byzantine`). Mixed selections require both classes and record the
  requested and realized counts.
- [x] Added `--target-composition` and `--target-role` to the benchmark and
  matrix runner. Impossible class/role requests fail before Mininet is built.
- [x] Targeted load now records separate source users and destination
  authorities. Authority targets are passed through routing hints so the
  attack remains valid MeshPay traffic rather than synthetic bundles.
- [x] Authority-isolation metadata reports isolated/reachable honest and
  Byzantine voting weight, while preserving the existing weighted selection
  and cleanup checks.
- [x] Added run fingerprints covering all `RunSpec` dimensions, Byzantine JSON
  content, target class/role, and load composition. `--resume` only reuses a
  completed directory when its stored fingerprint matches exactly.
- [x] Extended reports with actor-class/role interface traffic, logically
  malicious payload bytes, Byzantine action counters, target records, safety
  oracle outcomes, and the existing complete payment funnel.

## Matrix design and expected counts

The runner supports repeated `--byzantine-config` values and comma-separated
target dimensions. The planned staged studies are:

| Study | Conditions | Routers | Seeds | Expected runs |
|---|---:|---:|---:|---:|
| Byzantine-user scaling | 6 user fractions | 3 | 5 | 90 |
| Authority threshold (omission/equivocation) | 5 weights × 2 behaviors | 3 | 5 | 150 |
| Attack interaction | 3 attacks × 3 target classes | 3 | 5 | 135 |
| **Total** |  |  |  | **375** |

The authority threshold is resolved using actual voting weight, not actor
count. The $W_e/3$ boundary is never applied to users.

## Verification

- [x] Actor-target unit tests cover deterministic selection, class constraints,
  mixed composition, and impossible Byzantine-only requests.
- [x] Fingerprint test confirms target-composition changes produce different
  run identities.
- [x] Metrics test confirms actor-class interface bytes and malicious logical
  payload bytes remain separate.
- [x] Matrix dry run completed for 4 clients, 4 authorities, range 1000,
  mesh, no mobility, mixed targeting, and the Byzantine-authority smoke
  configuration. It generated one child command with target metadata and a
  fingerprint; no Mininet process was started.
- [x] Python compilation and the existing Byzantine/attack regression suites
  pass after the changes.

## Evidence boundaries and limitations

- Interface traffic attributed to an actor class is node-level network traffic;
  it is not proof that every byte was malicious payload content.
- Malicious payload byte counters cover only payloads explicitly tagged by the
  Byzantine action path. Confirmation, acceptance, and network throughput
  remain separate metrics.
- The expected counts describe planned matrix expansion, not completed runs.
  Results must be generated only after Task 06 transport-valid preflight and
  raw-artifact validation.

## Next task

Task 06 runs the honest preflight and Byzantine smoke emulations, validates
attack installation/cleanup, and records exact run roots and funnel outcomes.
