# Cleanup inventory and next refactor steps

Baseline: feat/byzantine-nodes at 440ae618. This change only reorganizes publication artifacts, switches new plot output to PNG and removes generated packaging metadata. The newer local candidate worktree work/he-su-validation-20261204 (fadfb21e in the handoff) is not present on the GitHub remote; do not treat this branch as containing those fixes.

## Measured baseline

Git tree inventory, regular tracked blobs, uncompressed content bytes (not clone size, Git history size, installed dependency size, runtime memory or raw local results).

| Item | Files | Bytes |
|---|---:|---:|
| Entire tracked baseline | 593 | 24,108,250 |
| Old figures/ subtree | 100 | 11,385,698 |
| PNG assets | 48 | 9,987,258 |
| Historical PDF panels | 6 | 71,551 |
| Historical JPEG layout | 1 | 86,368 |
| Generated mininet_wifi.egg-info | 5 | 7,901 |

Moving assets alone saves zero bytes. All historical publication inputs keep their original blob identities; no source tables, reference PDFs or raw experiment results are deleted. The five setuptools-generated metadata files are removed from version control and ignored; setuptools recreates them on installation. This is checkout cleanup, not a radio/DTN performance optimization.

## Further candidates (not deleted)

| Candidate | Potential uncompressed checkout savings | Required evidence before removal |
|---|---:|---|
| 48 curated PNGs | 9,987,258 B (41.43% of baseline) | Preserve immutable archive and verified inputs, provide a hash-checked restore workflow, test every publication consumer. |
| Six duplicate radio configuration/reference/status copies | 11,502 B | Confirm every consumer, replace redundant paths with a canonical catalog reference; retain snapshots. Identical Git blobs already deduplicate in Git object storage. |
| examples/satellites.txt and examples/map.png | 3,363,202 B (13.95%) | Verify upstream ownership and example/runtime dependencies; archive or move to optional upstream distribution, do not delete blindly. |
| Five docs/references PDFs | 3,661,530 B (15.19%) | Preserve originals and bibliographic provenance in a verified external reference archive. |
| Historical PDF/JPEG publication inputs | 157,919 B (0.66%) | Verify all external LaTeX consumers; preserve original historical bytes outside active output before removing from tracked tree. |

The PNG-only rule concerns generated figures, not reference documents or compiled papers/decks. PNG may be larger than vector PDF; eliminating dual output reduces the number of generated image files from two to one in affected exporters, not necessarily their storage by 50%.

## Package migration after integrating the local candidate

First push the candidate branch and preserve local differences; merge/rebase the artifact changes on the authoritative candidate. Then migrate one layer at a time: dtn/ -> meshpay/dtn/, native/wmediumd/ -> meshpay/network/wifi6/native/, analysis/ -> meshpay/analysis/, experiments/ -> meshpay/experiments/, attacks/ -> meshpay/attacks/, meshpay/offline/ -> meshpay/payments/. Centralize root/resource policy; update package discovery, dynamic hook strings, native build paths, subprocess daemon launch paths, compatibility imports and tests in the same commit as each move. Preserve wire discriminators and source fingerprints. Upstream Mininet-WiFi dependencies must remain intact until their ownership and build requirements are proven.

## Verification gates

The Git tree can be inspected remotely. Run the new artifact-layout tests and the complete existing suite on the authoritative Linux checkout; do not infer passing tests from a Git commit. Verify publication asset hashes and external LaTeX source paths, migrate explicit PDF panel references, and compile the deck. No routing, RF model or payment behavior should change in a structural PR. Run matched native and live checks after the candidate integration, not on a stale source snapshot.
