# Research figures and source tables

All new generated figures are PNG, normally at publication resolution. Results and figures belong together:

- `results/<study>/<run>/`: local raw observations, logs, manifests and run-specific figures.
- `results/figures/<study-or-publication>/`: derived PNGs, source tables and evidence records.
- `results/legacy_publication_assets/`: existing PDF/JPEG publication inputs, frozen with their original hashes. These are not new generated figures.

The tracked publication asset catalog remains `experiments/studies/publications.json`. Its canonical paths now refer to `results/`; historical consumer destinations remain unchanged until replacement figures are explicitly published. Existing pending panels remain pending, not measured evidence.

Raw runs and non-curated result directories are ignored by Git. Never remove raw evidence to shrink the codebase. To publish new radio panels, first change the external deck's explicit panel extensions to PNG and archive the old PDF panels outside its active include directory. Final compiled papers and presentations may still be PDFs.

Run `python3 scripts/meshpay.py publish TARGET --check-only` for asset validation (requires the external LaTeX source checkout).
