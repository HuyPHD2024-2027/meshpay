# Reproducibility and retention

`experiments/studies/publications.json` records every figure placement in the
current paper, main report deck and Wi-Fi 6 deck. Each asset has a canonical
repository path, destination, SHA-256, study/generator link and evidence status.
Shared identical assets are stored once. Figure integrity does not certify
scientific accuracy: unresolved legacy run links are explicitly marked, and
pending radio panels cannot be mistaken for measurements.

First use `python3 scripts/meshpay.py restore-assets TARGET` if a historical figure is missing. This restores missing files from their recorded Git commit, verifies SHA-256, and never overwrites a different local file. Use `python3 scripts/meshpay.py publish TARGET --check-only` to check assets and
sources. Publishing without `--check-only` copies verified assets and invokes
latexmk for the full selected document. It preserves publication text and
numerical results. To update a figure, regenerate it from its study, review the
measurement scope, and update its manifest hash and evidence link explicitly; remove the historical `snapshot_commit` field when replacing an asset.

The read-only run catalog keeps recorded process status separate from scientific
validity. Missing validity stays null. Use `index --output results/catalog.json`
to refresh it. Existing raw result paths, payment traces, native traces and failed
runs are preserved; none is pruned merely because a manuscript omits its plot.

Historical cleanup records, superseded notes, reference PDFs and publication images are no longer tracked in the active checkout. They remain in Git history at `2eef0506c662e3336492706d9e244610911001fb`. See the [cleanup inventory](cleanup_inventory.md). No raw run has been pruned.

Native fingerprints use stable logical input identities so moving identical C
sources does not invalidate completed calibration. Python/runtime source hashes
continue to record the changed layout. The implementation and evidence status
must be reconsidered if native input bytes change.

## Results layout

New generated research figures are PNG only, under `results/figures/` or the owning run's `results/.../figures/`. Preserve numeric tables, provenance, reference PDFs and final compiled manuscripts/decks. Existing non-PNG publication inputs are absent from the active checkout. They may be restored locally on demand for older LaTeX consumers; their original hashes remain recorded. Before publishing new radio PNGs, update external LaTeX panel references from `.pdf` to `.png` and archive the old PDF panels outside the active include directory. Do not alter archived run manifests. See [cleanup inventory](cleanup_inventory.md).
