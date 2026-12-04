# Reproducibility and retention

`experiments/studies/publications.json` records every figure placement in the
current paper, main report deck and Wi-Fi 6 deck. Each asset has a canonical
repository path, destination, SHA-256, study/generator link and evidence status.
Shared identical assets are stored once. Figure integrity does not certify
scientific accuracy: unresolved legacy run links are explicitly marked, and
pending radio panels cannot be mistaken for measurements.

Use `python3 scripts/meshpay.py publish TARGET --check-only` to check assets and
sources. Publishing without `--check-only` copies verified assets and invokes
latexmk for the full selected document. It preserves publication text and
numerical results. To update a figure, regenerate it from its study, review the
measurement scope, and update its manifest hash and evidence link explicitly.

The read-only run catalog keeps recorded process status separate from scientific
validity. Missing validity stays null. Use `index --output results/catalog.json`
to refresh it. Existing raw result paths, payment traces, native traces and failed
runs are preserved; none is pruned merely because a manuscript omits its plot.

Cleanup records are in `refactor_audit.json`. Superseded scripts and duplicate or
unreferenced figure views are removed from the working tree. A timestamped
recovery tarball outside the repository preserves their previous bytes, including
uncommitted source/figure changes. This is separate from the retained raw runs.

Native fingerprints use stable logical input identities so moving identical C
sources does not invalidate completed calibration. Python/runtime source hashes
continue to record the changed layout. The implementation and evidence status
must be reconsidered if native input bytes change.

## Results layout

New generated research figures are PNG only, under `results/figures/` or the owning run's `results/.../figures/`. Preserve numeric tables, provenance, reference PDFs and final compiled manuscripts/decks. Existing non-PNG publication inputs are retained under `results/legacy_publication_assets/` and keep their original hashes. Before publishing new radio PNGs, update external LaTeX panel references from `.pdf` to `.png` and archive the old PDF panels outside the active include directory. Do not alter archived run manifests. See [cleanup inventory](cleanup_inventory.md).
