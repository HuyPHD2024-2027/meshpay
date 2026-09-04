# Task 01 — Consolidate research context and evidence boundaries

## Status
completed

## Scope completed

- Created `context/context.md` with the current protocol, code state, source documents, Byzantine threat model, threshold interpretation, research questions, experiment design, metrics, figure plan, and presentation corrections.
- Replaced `AGENT.md` with current repository guidance and the ordered Byzantine execution workflow.
- Created `context/byzantine/task.md` and the standalone slide section `context/byzantine/byzantine_actors.tex`.

## Verification

- Confirmed all five requested PDFs exist and are readable with `pdfinfo`/`pdftotext`.
- Cross-checked strict weighted quorum against `meshpay/offline/quorum.py`: `3 * signed_weight > 2 * total_weight`.
- Inspected honest client/authority paths and confirmed selectable Byzantine behaviors are not currently implemented.
- Inspected attack code and confirmed current packet-loss selection is random, authority isolation is weight-aware, and no honest/Byzantine/mixed target-composition selector exists.

## Evidence

- Research inputs: the five PDFs listed in `context/context.md`.
- Code evidence: `meshpay/offline/nodes/client.py`, `meshpay/offline/nodes/authority.py`, `meshpay/offline/quorum.py`, `meshpay/offline/weighted_quorum.py`, and `attacks/controller.py`.
- Semantic correction: the one-third bound concerns Byzantine authority voting weight, not Byzantine-user count.
- Presentation correction: existing authority-isolation evidence must not be presented as implemented Byzantine-authority behavior.

## Limitations and next action

- No matching main Beamer `.tex` source exists in the repository, so `context/byzantine/byzantine_actors.tex` was created for later inclusion rather than modifying an unknown source file.
- Task 02 must introduce configuration and deterministic actor assignment before malicious behavior is implemented.
