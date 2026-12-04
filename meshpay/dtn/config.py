#!/usr/bin/env python3
from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Bundle store / exchange size
# ---------------------------------------------------------------------------

# Maximum bundles transferred in one TCP exchange direction.
# The current wire protocol sends one bundle_batch per side,
# so this value also bounds one application-level TCP message.
# Raise carefully only after verifying there are no socket timeouts.
DEFAULT_MAX_BUNDLES_PER_EXCHANGE: int = 128

# Approximate per-direction wire-size budget for one exchange cycle.  The
# router always permits the first bundle so a single large logical batch can
# still make progress, while this cap prevents multiple large bundles from
# monopolising a contact.
DEFAULT_MAX_BYTES_PER_EXCHANGE: int = 256 * 1024

# Legacy incremental-summary limit; exact inventory mode does not apply it.
DEFAULT_MAX_SUMMARY_IDS: int = 1024

# Bound concurrently serviced inbound TCP exchanges independently from the
# outbound exchange limit.
DEFAULT_MAX_INBOUND_EXCHANGES: int = 8

# Default TTL for standalone bundle injection. Payment runtime has its own TTL.
DEFAULT_BUNDLE_TTL: float = 300.0

# ---------------------------------------------------------------------------
# Network ports
# ---------------------------------------------------------------------------

DEFAULT_DISCOVERY_PORT: int = 45555
DEFAULT_EXCHANGE_PORT: int = 46666

# ---------------------------------------------------------------------------
# Discovery timing
# ---------------------------------------------------------------------------

DEFAULT_DISCOVERY_INTERVAL: float = 2.0

# ---------------------------------------------------------------------------
# Exchange cooldowns
# ---------------------------------------------------------------------------

DEFAULT_SUCCESS_COOLDOWN: float = 0.5
DEFAULT_EMPTY_SYNC_COOLDOWN: float = 3.0

# ---------------------------------------------------------------------------
# TCP timeouts
# ---------------------------------------------------------------------------

DEFAULT_CONNECT_TIMEOUT: float = 3.0
DEFAULT_SOCKET_TIMEOUT: float = 5.0

# ---------------------------------------------------------------------------
# Backoff / concurrency
# ---------------------------------------------------------------------------

DEFAULT_MAX_BACKOFF: float = 20.0

# Keep moderate: Mininet-WiFi + Python daemons can become CPU/GIL-bound if each
# node opens too many simultaneous contacts.
DEFAULT_MAX_PARALLEL_EXCHANGES: int = 4

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

DEFAULT_CONTACT_MISS_LOG_INTERVAL: float = 30.0

# ---------------------------------------------------------------------------
# Payment polling (used by MeshPay wallet / authority nodes)
# ---------------------------------------------------------------------------

DEFAULT_PAYMENT_POLL_INTERVAL: float = 0.1


def effective_timeouts(medium: str, connect: float, socket: float, backoff: float) -> tuple[float, float, float]:
    """Existing mesh timeout clamps, shared by runtime and config resolution."""
    if medium not in {"mesh", "adhoc"}:
        raise ValueError("medium must be mesh or adhoc")
    if medium == "mesh":
        return max(float(connect), 10.0), max(float(socket), 30.0), max(float(backoff), 10.0)
    return float(connect), float(socket), float(backoff)


# ---------------------------------------------------------------------------
# Named transport profiles
# ---------------------------------------------------------------------------
#
# Historical named timing profiles retain their original numerical values.
# The current benchmark runtime uses the module defaults directly; a named
# profile alone does not select a runtime mode or enable continuous contacts.
# ``bounded_v1`` was introduced after the scale28 (20 clients + 8 authorities)
# bootstrap collapsed under control-plane load: ~80k unicast discovery probes,
# forced exchanges on every discovery reply and 15 s timeouts holding the three
# outbound exchange slots.  It changes transport behaviour, so runs using it
# must never be pooled with ``legacy`` runs.

EXCHANGE_POLICIES = ("legacy", "bounded")


@dataclass(frozen=True)
class TransportProfile:
    name: str
    discovery_interval: float
    connect_timeout: float
    socket_timeout: float
    max_backoff: float
    max_parallel_exchanges: int
    # ``bounded`` enables router-side B fixes: broadcast + rotating unicast
    # discovery, backoff-respecting discovery replies/pushes, failure-aware
    # backoff and a wall-clock deadline per outbound exchange.
    exchange_policy: str
    # Unicast discovery probes per round in addition to subnet broadcast.
    # ``None`` means "every static peer" (legacy behaviour).
    discovery_unicast_per_round: int | None


TRANSPORT_PROFILES: dict[str, TransportProfile] = {
    "legacy": TransportProfile(
        name="legacy",
        discovery_interval=2.0,
        connect_timeout=3.0,
        socket_timeout=5.0,
        max_backoff=20.0,
        max_parallel_exchanges=DEFAULT_MAX_PARALLEL_EXCHANGES,
        exchange_policy="legacy",
        discovery_unicast_per_round=None,
    ),
    "contact_driven_v1": TransportProfile(
        name="contact_driven_v1",
        discovery_interval=1.0,
        connect_timeout=1.0,
        socket_timeout=3.0,
        max_backoff=5.0,
        max_parallel_exchanges=4,
        exchange_policy="bounded",
        discovery_unicast_per_round=3,
    ),
    "bounded_v1": TransportProfile(
        name="bounded_v1",
        discovery_interval=4.0,
        connect_timeout=3.0,
        socket_timeout=5.0,
        max_backoff=30.0,
        max_parallel_exchanges=DEFAULT_MAX_PARALLEL_EXCHANGES,
        exchange_policy="bounded",
        discovery_unicast_per_round=3,
    ),
}


def transport_profile(name: str) -> TransportProfile:
    try:
        return TRANSPORT_PROFILES[name]
    except KeyError:
        raise ValueError(f"unknown transport profile: {name!r}") from None
