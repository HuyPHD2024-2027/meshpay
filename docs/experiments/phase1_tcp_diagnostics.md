# Phase 1 — TCP and DTN diagnostic campaign

## Scope and source audit

Base: merged Phase 0 PR #19 (052497b6), using the committed 50-cell provenance
index. This PR adds opt-in observations only. It does not fix or tune TCP,
Epidemic routing, radio timing, queue limits, inventory or quorum decisions.

Source-level findings to test (not established performance causes):

- `TCPExchangeMixin.tcp_server` acquires an inbound semaphore on accept.
  `_handle_incoming_exchange` releases it at session exit, including persistent
  waits for the next summary. Phase 0 has eight inbound slots. We measure
  previously productive sessions waiting when a new admission is refused.
- `_peer_session` caches outbound sockets, returns existing sockets without an
  active liveness check, and creates a new connection outside the session lock.
  Failed fresh connects previously had no successful-sidecar connect timing.
  We observe failed connects, reused sockets, endpoints and TCP_INFO.
- Outbound worker admission is nonblocking; a deferred worker is not an
  exchange failure. Measure dispatch delay and separate admission refusal.
- The previous incoming timeout event can label a timeout after the first
  summary as idle even if it happens during the batch phase. Record the
  actual observed receive phase separately.
- A lost application acknowledgement does not prove that the receiver failed
  to retain the bundle. Join existing sender batch UUIDs to receiver retention
  snapshots; distinguish possession, acknowledgement and unknown outcomes.

## Minimal campaign

Two required matched Phase 0 cases: static2 (static compact grid, 2 TPS,
seed 20), mobile2 (Random Direction, 2 TPS, seed 20). Both retain 16 clients,
8 authorities, 120 s generation, 60 s settlement, 32-bundle cap, unbounded
store, radio v2/MCS 7/20 MHz/30 m and optional modes off. An optional
mobile_low case (0.1 TPS, seed 23) reproduces the zero-confirmation case.
No additional multi-seed campaign is required initially.

Run from a clean checkout of this branch. Existing Phase 0 runner is pinned
to the original experimental source; use the new Phase 1 entry point instead.

```bash
PYTHONPATH=$PWD python3 -m pytest -q tests/unit/benchmark/test_phase1_diagnostics.py
PYTHONPATH=$PWD python3 -m meshpay.experiments.benchmark.phase1 plan --output-root results/phase1_initial
```

With the same native binary/source as Phase 0 and tcpdump installed, run:

```bash
OUT=results/phase1_$(date +%Y%m%d_%H%M%S)
sudo systemd-inhibit --what=sleep:idle --mode=block --why="MeshPay Phase 1" \
  env WMEDIUMD_DIR="$(realpath ../wmediumd)" PYTHONPATH="$PWD" \
  python3 -m meshpay.experiments.benchmark.phase1 run \
  --output-root "$OUT" --capture-handshakes
```

The two cases run sequentially. Filtered tcpdump is optional; omit
`--capture-handshakes` if unavailable. It captures only header summaries of ARP
and TCP SYN/RST in station namespaces; no full payload dump. Without it, native
SYN matching is available for successful connects with socket endpoints but ARP
and failed-connect tuple attribution are more limited. Keep the host awake
and do not overwrite raw run directories.

For optional low-load case after inspecting the first two:

```bash
sudo env WMEDIUMD_DIR="$(realpath ../wmediumd)" PYTHONPATH="$PWD" \
  python3 -m meshpay.experiments.benchmark.phase1 run \
  --output-root "$OUT" --cases mobile_low --capture-handshakes
```

Regenerate offline as a non-root user (use a user-owned report directory):

```bash
PYTHONPATH=$PWD python3 -m meshpay.experiments.benchmark.phase1 report \
  --output-root "$OUT" --report-dir results/phase1_review
```

Add `--cases static2 mobile2 mobile_low` when all three have run. The report
checks provenance/configuration against Phase 0, not the original source
commit (Phase 1 intentionally adds diagnostics), and excludes incompatible
runs from figures. Use a fresh output root for reruns; preserve failed cases.

## Outputs and interpretation

Each run includes existing router, payment, native radio and TCP sidecars,
plus `phase1_positions.jsonl`, optional `phase1_handshakes/` and immutable
manifest/status files. Analysis contains `phase1_report.json`,
`phase1_summary.csv` and PDF/PNG figures (connect ECDF, failure phases and
distinct-authority quorum funnel where evidence exists).

Connect duration uses monotonic socket-call boundaries; kernel capture uses
wall timestamps. Native SYN joins use exact successful socket tuples or
unique failed-connect kernel SYN tuple candidates. Distinct native frame IDs
with repeated TCP SYN sequence indicate retransmission candidates, whereas
native retry stages count MAC retries; neither is inferred from duration.
ARP timing is a candidate request/reply observation, not an additive causal
decomposition. Unmatched traffic is unknown. The native trace does not prove
physical hardware performance. TCP_INFO counters are per-socket cumulative
values; deltas are reported only on matched attempt snapshots.

Inbound slot occupancy at refusal is reconstructed from emitted events and
can have boundary races; waiting for a summary includes both first-summary
and persistent-session waits. Bundle retention is possession at a receiver
receipt snapshot, not necessarily a newly stored bundle; unacknowledged
attempts remain unknown if no receiver evidence is available. Nominal
geometry is sampled at 1 s and is not effective unicast reachability.
The existing protocol trace supplies distinct authority, signed, delivered
and validated votes; collector decision observations are not atomic.

The new observations may add trace overhead. The two-run campaign is
diagnostic, not a statistically independent estimation campaign. Compare
against Phase 0 descriptively. If diagnostics substantially perturb the
matched cases, run one additional diagnostic-off matched control before
claiming a causal performance effect. Effective station TX power is not yet
exported, and exact temporal contact-to-packet matching is not implemented.

## Merge checklist

- [ ] Focused Phase 1 unit tests pass; no new regression failures.
- [ ] Two matched runs completed with correct source/radio provenance and workload.
- [ ] Diagnostic records, native SYN coverage and optional capture quality checked.
- [ ] Static/mobile differences quantified, including connect failures and exchange abort phases.
- [ ] Session slot occupancy and persistent waits reviewed.
- [ ] Receiver retention versus sender ACK and quorum funnel reviewed.
- [ ] Confirmed findings separated from hypotheses and measurement limitations.
- [ ] Phase 2 minimal fixes justified by evidence.
- [ ] Measured reports and figures retained; no fabricated data.

Current status: implementation and test definitions committed; local Mininet
execution and measured Phase 1 results are pending.


## Result retention policy

Successful Phase 1 campaigns now automatically become one `<campaign>.tar.gz`
after analysis, with the original directory removed only after every regular
file has been verified by SHA-256 against the archive. Failed, incomplete or
non-comparable campaigns remain directories. Use `--keep-raw` when planning
to append cases or rerun offline analysis without extraction.

From the repository root, preview migration of existing verified Phase 1 campaigns:

```bash
sudo python3 -m meshpay.experiments.benchmark.result_archive --root results
```

Apply after stopping experiments:

```bash
sudo python3 -m meshpay.experiments.benchmark.result_archive --root results --apply --remove-originals
```

For older completed Phase 0, radio or other experiment folders, explicitly
select immediate child directories using repeated `--run NAME`. Inspect
completion first; older formats are deliberately not auto-classified.
Use `--apply` alone to retain original directories until manually checked.
Do not run archival while emulation or analysis is writing the selected folder.

For future standalone benchmark invocations, wrap the normal command:

```bash
sudo env WMEDIUMD_DIR="$(realpath ../wmediumd)" PYTHONPATH="$PWD" \
  python3 -m meshpay.experiments.benchmark.result_archive \
  --root results --run standalone_$(date +%Y%m%d_%H%M%S) --execute \
  python3 examples/meshpay_benchmark.py --log-dir '{result_dir}' --no-clean --keep-debug-logs
```

Supply the usual benchmark flags after the example command. The wrapper
requires a successful exit and a readable benchmark report, but does not
certify scientific validity. Other existing campaign runners still require
their raw directories until all downstream analyses finish; archive them
explicitly afterwards. Archives never replace existing files.

Inspect a report without extracting the full archive using
`tar -xOzf results/NAME.tar.gz NAME/analysis/phase1_report.json`.
Extract to a fresh directory for offline reanalysis. This policy consolidates
artifacts without losing evidence; already compressed traces may not shrink
much further. The optional low-load case should use a new campaign directory
if the original has already been archived.
