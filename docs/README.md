# MeshPay research guide

Start with `python3 scripts/meshpay.py --help`. The repository supports the current
quorum-liveness paper, the second-year report deck, and the Wi-Fi 6 radio deck.

- [Architecture](architecture/README.md): runtime boundaries and transport.
- [Experiments](experiments/README.md): study definitions, commands and privileges.
- [Radio model](radio/model.md): assumptions, timing definitions and accuracy gates.
- [Reproducibility](reproducibility/README.md): publication manifests, run catalog and cleanup record.
- [Cleanup inventory](reproducibility/cleanup_inventory.md): recover historical notes and reference documents from Git when needed.

Authoritative publication entries and asset checksums are in
`experiments/studies/publications.json`. Absolute LaTeX paths are configured via
`MESHPAY_LATEX_ROOT`; the default is the sibling `../Latex` directory.
