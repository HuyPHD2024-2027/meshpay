"""Resolved legacy transport settings without silently changing benchmark defaults."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import inspect
import math

from meshpay.dtn import config as dtn_config
from meshpay.dtn.routing.spray_and_wait import DEFAULT_INITIAL_COPIES
from meshpay.experiments.benchmark.payment_config import MeshPayBenchmarkConfig
from meshpay.cli.meshpay_cli import MeshPayRuntime


@dataclass(frozen=True)
class ResolvedTransportConfig:
    payment_bundle_ttl_s: float
    discovery_interval_s: float
    connect_timeout_s: float
    socket_timeout_s: float
    max_backoff_s: float
    max_parallel_exchanges: int
    max_bundles_per_exchange: int
    max_bytes_per_exchange: int
    max_summary_ids: int
    max_inbound_exchanges: int
    spray_initial_copies: int | None
    buffer_capacity_bundles: int | None
    buffer_policy: str = "legacy_unbounded_in_memory"

    def to_dict(self) -> dict:
        return asdict(self)

    def validate(self) -> None:
        for name, value in asdict(self).items():
            if name == "buffer_policy" or value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"invalid resolved transport setting: {name}")
        if self.buffer_capacity_bundles is None and self.buffer_policy != "legacy_unbounded_in_memory":
            raise ValueError("an unspecified buffer limit must be explicitly labeled unbounded")


def resolve_legacy_transport(config: MeshPayBenchmarkConfig) -> ResolvedTransportConfig:
    """Read the actual payment-runtime defaults, not standalone injection defaults.

    No override interface is implied: primary-study TTL/buffer controls belong
    in the later experiment config. This preserves existing unbounded storage.
    """
    runtime = inspect.signature(MeshPayRuntime.__init__).parameters
    connect, socket, backoff = dtn_config.effective_timeouts(
        config.medium, dtn_config.DEFAULT_CONNECT_TIMEOUT,
        dtn_config.DEFAULT_SOCKET_TIMEOUT, dtn_config.DEFAULT_MAX_BACKOFF,
    )
    result = ResolvedTransportConfig(
        payment_bundle_ttl_s=runtime["bundle_ttl"].default,
        discovery_interval_s=runtime["discovery_interval"].default,
        connect_timeout_s=connect, socket_timeout_s=socket, max_backoff_s=backoff,
        max_parallel_exchanges=dtn_config.DEFAULT_MAX_PARALLEL_EXCHANGES,
        max_bundles_per_exchange=dtn_config.DEFAULT_MAX_BUNDLES_PER_EXCHANGE,
        max_bytes_per_exchange=dtn_config.DEFAULT_MAX_BYTES_PER_EXCHANGE,
        max_summary_ids=dtn_config.DEFAULT_MAX_SUMMARY_IDS,
        max_inbound_exchanges=dtn_config.DEFAULT_MAX_INBOUND_EXCHANGES,
        spray_initial_copies=DEFAULT_INITIAL_COPIES if config.routing == "spray-and-wait" else None,
        buffer_capacity_bundles=None,
    )
    result.validate()
    return result
