# Architecture

`meshpay/offline/` owns payment validation and strict weighted-quorum confirmation.
`dtn/` remains payload-agnostic store-carry-forward transport. Confirmation and
recipient acceptance remain distinct outcomes.

The DTN implementation is split by responsibility:

- `router.py`: router-owned state, bundle handling, control IPC and public API.
- `transport.py`: persistent TCP sessions, exchanges and retry/backoff handling.
- `discovery.py`: ad-hoc discovery and mesh contact scheduling.
- `wire.py`: compact JSON and legacy codec; `dtn.router` retains public reexports.
- `tracing.py`, `radio_trace.py`, `transport_trace.py`: opt-in observations.

The 65 pre-refactor router method bodies were extracted without changing their
ASTs. Existing transport/discovery/wire regression tests remain required. No
routing redesign or payment-aware selection was introduced by this refactor.

`experiments/` owns orchestration; `analysis/` owns interpretation; `native/`
owns the custom wmediumd implementation. Runtime modules never import executable
scripts. Shared HE parameters live in `analysis/radio/phy.py`; legacy service
arithmetic is explicitly isolated in `analysis/radio/legacy.py`.
