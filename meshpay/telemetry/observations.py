"""Payload-agnostic event normalization shared by routing policies.

Normalization observes existing events; it neither selects bundles nor labels
neighbor detection as a usable contact or a forwarding success.
"""

from __future__ import annotations

from typing import Protocol


class EventSink(Protocol):
    def record_event(self, event: dict) -> None: ...


def normalize_router_event(event: dict, node: str, observed_at: float) -> dict:
    normalized = dict(event)
    normalized.setdefault("time", observed_at)
    normalized.setdefault("node", node)
    return normalized
