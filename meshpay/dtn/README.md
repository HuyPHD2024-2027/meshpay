# `meshpay/dtn/` — DTN Store-Carry-Forward & Routing Layer

Payload-agnostic delay-tolerant networking (DTN) substrate running inside each Mininet-WiFi station namespace (`staX`). Routers forward opaque `Bundle` objects over intermittent IEEE 802.11 links without inspecting MeshPay payment semantics.

## Key Modules

### Bundle & Persistence Core
* **[`bundle.py`](bundle.py)**: Self-contained `Bundle` data model (`bundle_id`, `src`, `dst`, opaque `payload`, `created_at`, `ttl`, `hops`, `size_bytes`) with creation, serialization, and TTL expiry helpers.
* **[`store.py`](store.py)**: Deduplicated in-memory `BundleStore` supporting optional capacity bounds (`max_bundles`, `max_bytes`), oldest transit-bundle eviction (`buffer_capacity_drop` events), `ConfirmationOrder` vaccine pruning, and delivery tracking.

### Router Daemon, Budgets & IPC
* **[`transport.py`](transport.py)**: Persistent TCP sessions, exchanges and retry/backoff handling, extracted into `TCPExchangeMixin`.
* **[`discovery.py`](discovery.py)**: Ad-hoc discovery and mesh contact scheduling, extracted into `ContactDiscoveryMixin`.
* **[`wire.py`](wire.py)**: Compact JSON and legacy framing. `meshpay.dtn.router` retains the established wire helper reexports.
* **[`router.py`](router.py)**: `DTNRouter` per-station daemon managing periodic neighbor discovery (`UDP :45555` ad-hoc broadcast or `iw` 802.11s dump), persistent/pooled TCP convergence sessions (`TCP :46666`), anti-entropy summary-vector exchange using unified compact-JSON framing (`_encode_message`, `MESHPAY_WIRE_ENCODING`), and local Unix domain sockets (`control_socket`, `delivery_socket`).
* **[`config.py`](config.py)**: Default DTN timing, port, buffer, and concurrency configuration constants (`DEFAULT_MAX_INBOUND_EXCHANGES`, discovery intervals, timeouts).
* **[`contact_budget.py`](contact_budget.py)**: Per-contact byte and bundle transfer budget helpers (`max_bundles_per_exchange`, `max_bytes_per_exchange`).

### Routing Policies
* **[`epidemic.py`](epidemic.py)**: `EpidemicRouter` — replicates all unseen bundles at every contact opportunity.
* **[`spray_and_wait.py`](spray_and_wait.py)**: Binary Spray-and-Wait (`DEFAULT_INITIAL_COPIES = 8`) with direct-delivery-first and newest-first scheduling.
* **[`prophet.py`](prophet.py)**: PRoPHET probabilistic delivery-predictability routing learned from peer encounter history.

### Tracing & Observations
* **[`tracing.py`](tracing.py)**: Structured DTN lifecycle tracing utilities.
* **[`transport_trace.py`](transport_trace.py)**: Schema-validated append-only JSONL traces for bundle creation, forwarding, and delivery.
* **[`observations.py`](observations.py)**: Lightweight contact and forwarding observation helpers.

## Extending DTN
To add a new forwarding policy:
1. Subclass `DTNRouter` in `meshpay/dtn/` (following [`epidemic.py`](epidemic.py)).
2. Register the router script in `ROUTER_FILES` inside [`../meshpay/benchmark/payment_config.py`](../meshpay/benchmark/payment_config.py).

