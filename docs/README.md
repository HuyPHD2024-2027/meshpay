# MeshPay research guide

Start with `python3 scripts/meshpay.py --help`. The repository supports the current
quorum-liveness paper, the second-year report deck, and the Wi-Fi 6 radio deck.

- [Architecture](architecture/README.md): runtime boundaries and transport.
- [Experiments](experiments/README.md): study definitions, commands and privileges.
- [Radio model](radio/model.md): assumptions, timing definitions and accuracy gates.
- [Reproducibility](reproducibility/README.md): publication manifests, run catalog and cleanup record.
- [Historical documents](archive/): superseded notes; not current execution instructions.
- [Reference PDFs](references/): research inputs, separate from measured evidence.

Authoritative publication entries and asset checksums are in
`experiments/studies/publications.json`. Absolute LaTeX paths are configured via
`MESHPAY_LATEX_ROOT`; the default is the sibling `../Latex` directory.
