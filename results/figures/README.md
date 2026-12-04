# Research figures and source tables

New figures are generated as PNG only. Numerical source tables and evidence records remain tracked; generated images and raw run outputs are local and ignored by Git.

- `results/<study>/<run>/`: raw observations, logs, manifests and run-specific figures.
- `results/figures/<study-or-publication>/`: generated PNGs, source tables and evidence records.

The tracked publication asset catalog is `experiments/studies/publications.json`. Historical images (including legacy PDF/JPEG panels) are not stored in the checkout. Restore only what is needed using:

```bash
python3 scripts/meshpay.py restore-assets report-slides
python3 scripts/meshpay.py publish report-slides --check-only
```

The restore command reads the recorded Git snapshot, verifies the expected SHA-256 and refuses to replace changed local figures. A shallow clone may require fetching the snapshot's history first. For newly generated figures, regenerate from the recorded study and update its provenance; do not treat pending panels as measurements.

Final compiled papers and presentations can still be PDFs. Before publishing new radio PNGs, migrate explicit PDF references in the external LaTeX source and move stale PDF panels out of the active include directory. Never delete raw evidence to shrink the codebase.
