# Checkout cleanup and historical recovery

The cleanup is stacked on feat/byzantine-nodes at 440ae618. The previous PR state, `2eef0506c662e3336492706d9e244610911001fb`, contains all removed files and is an ancestor of the cleanup commit. No separate archive directory or binary copy is needed in the current checkout. Git history is not rewritten.

## Removed from active checkout

- 48 historical PNGs (9,987,258 bytes); 7 historical PDF/JPEG publication images (157,919 bytes). The 61 publication placements and their checksums remain recorded.
- Five reference PDFs (3,661,530 bytes), four archived research notes (67,708 bytes), and the previous refactor audit JSON (89,812 bytes).
- Satellite demo and its two dedicated data files (3,364,989 bytes). This optional upstream example is no longer shipped in the active checkout; the satellite runtime API and other Mininet-WiFi examples remain.
- The obsolete FastPay evaluation launcher (3,164 bytes), which invokes a nonexistent fastpay_evaluation.py, and a redundant approved-run shell wrapper (173 bytes). Use the existing Python CLI instead.
- Five generated packaging metadata files (7,901 bytes) removed in the first cleanup commit.
- The small artifact-layout regression module is consolidated into test_research_layout.py; its checks are adapted for the new local-only image policy. No test fixture or test coverage is intentionally discarded.

Existing numerical source tables, radio validation receipts, experiment specifications, native sources, routing implementations and test fixtures remain. Low reference count alone is not proof of dead code. Legacy radio workflows remain useful for matched historical comparisons.

## Historical recovery

Restore only publication images required by a deck/paper, with SHA-256 verification:

```bash
python3 scripts/meshpay.py restore-assets report-slides
python3 scripts/meshpay.py publish report-slides --check-only
```

Use `restore-assets all` for every registered historical asset, or regenerate new PNGs from their recorded run and update provenance. Restoration never overwrites differing local assets. A shallow clone needs the historical commit fetched before recovery. Generated/restored images stay ignored.

For other removed historical files, use Git directly, e.g.:

```bash
git show 2eef0506c662e3336492706d9e244610911001fb:docs/references/fastpay.pdf > /tmp/fastpay.pdf
git show 2eef0506c662e3336492706d9e244610911001fb:docs/reproducibility/refactor_audit.json > /tmp/refactor_audit.json
```

To recover the retired satellite demo or archived notes, use `git restore --source=2eef0506c662e3336492706d9e244610911001fb --worktree -- <path>` only if you intend to restore that path. No new archive file is committed. Old PDFs are historical documents, not new generated figures.

## Current commands

```bash
python3 scripts/meshpay.py check all
python3 scripts/meshpay.py check radio --native
sudo python3 scripts/meshpay.py run radio-base
```

Do not remove the native patch, benchmark scripts, test fixtures or previous radio implementations merely because they have one caller. The source-level refactor and local candidate integration are separate work. The newer work/he-su-validation-20261204 candidate (fadfb21e in the handoff) was not available on the GitHub remote during this audit.

## Measurement and validation

Use Git tree blob sizes for the tracked checkout comparison, not compressed clone size, Git history size, or raw local results. This structural cleanup does not establish improved RF, DTN or payment performance. Before merging, run the regression suite and check the external LaTeX consumers; full Linux/native emulation is not verified by Git tree inspection.
