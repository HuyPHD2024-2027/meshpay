"""Offline temporal request/response diagnostics; never part of live routing.

The scheduler knows future contacts, permits waiting/storage, requires each whole
bundle to finish within one directed contact, and ignores competing traffic and
copy limits. Results are optimistic conditional bounds, not measured delivery or
a guarantee that Spray-and-Wait chooses the path. Transport sessions must not be
silently used as measured physical one-hop contacts.
"""

from __future__ import annotations

from dataclasses import dataclass
import heapq
import math
from typing import Iterable


def _finite(value: float, name: str, *, positive: bool = False) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    if positive and value <= 0:
        raise ValueError(f"{name} must be positive")


@dataclass(frozen=True)
class DirectedContact:
    source: str
    destination: str
    started_at: float
    ended_at: float
    bytes_per_second: float
    latency_s: float = 0.0
    layer: str = "physical"
    contact_id: str | None = None

    def __post_init__(self):
        if not self.source or not self.destination or self.source == self.destination:
            raise ValueError("contact requires distinct nonempty endpoints")
        for name in ("started_at", "ended_at", "latency_s"):
            _finite(getattr(self, name), name)
        _finite(self.bytes_per_second, "bytes_per_second", positive=True)
        if self.ended_at < self.started_at or self.latency_s < 0:
            raise ValueError("contact interval or latency is negative")
        if self.layer not in {"physical", "transport"}:
            raise ValueError("contact layer must be physical or transport")


@dataclass(frozen=True)
class TemporalHop:
    source: str
    destination: str
    departed_at: float
    arrived_at: float
    contact_id: str | None


@dataclass(frozen=True)
class TemporalPath:
    arrived_at: float
    hops: tuple[TemporalHop, ...]


class TemporalOracle:
    def __init__(self, contacts: Iterable[DirectedContact], *, layer: str = "physical"):
        if layer not in {"physical", "transport"}:
            raise ValueError("unknown diagnostic layer")
        self.layer = layer
        self.contacts = {}
        identities = {}
        seen = set()
        for contact in contacts:
            if contact.layer != layer:
                raise ValueError("contact-layer mismatch: transport is not physical evidence")
            identity = (contact.source, contact.destination, contact.started_at, contact.ended_at,
                        contact.bytes_per_second, contact.latency_s, contact.layer)
            if contact.contact_id is not None:
                if contact.contact_id in identities and identities[contact.contact_id] != identity:
                    raise ValueError("conflicting duplicate contact ID")
                identities[contact.contact_id] = identity
            if identity not in seen:
                self.contacts.setdefault(contact.source, []).append(contact)
                seen.add(identity)

    def earliest_path(self, source: str, destination: str, *, created_at: float,
                      deadline: float, size_bytes: int, ttl_s: float) -> TemporalPath | None:
        for value, name in ((created_at, "created_at"), (deadline, "deadline")):
            _finite(value, name)
        _finite(ttl_s, "ttl_s", positive=True)
        if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes <= 0:
            raise ValueError("size_bytes must be a positive integer")
        if not source or not destination or deadline < created_at:
            raise ValueError("invalid endpoints or deadline")
        horizon = min(deadline, created_at + ttl_s)
        best = {source: created_at}
        serial = 0
        queue = [(created_at, serial, source, ())]
        while queue:
            arrived, _, node, hops = heapq.heappop(queue)
            if arrived > best[node]:
                continue
            if node == destination:
                return TemporalPath(arrived, hops)
            for contact in self.contacts.get(node, ()):
                departure = max(arrived, contact.started_at)
                finish = departure + size_bytes / contact.bytes_per_second + contact.latency_s
                if finish > contact.ended_at or finish > horizon:
                    continue
                peer = contact.destination
                if finish < best.get(peer, math.inf):
                    best[peer] = finish
                    serial += 1
                    hop = TemporalHop(node, peer, departure, finish, contact.contact_id)
                    heapq.heappush(queue, (finish, serial, peer, hops + (hop,)))
        return None

    def request_response(self, collector: str, authority: str, *, created_at: float,
                         deadline: float, request_bytes: int, response_bytes: int,
                         request_ttl_s: float, response_ttl_s: float,
                         processing_delay_s: float = 0) -> tuple[TemporalPath, TemporalPath] | None:
        _finite(processing_delay_s, "processing_delay_s")
        if processing_delay_s < 0:
            raise ValueError("processing delay must be nonnegative")
        for size in (request_bytes, response_bytes):
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                raise ValueError("request/response bytes must be positive integers")
        _finite(request_ttl_s, "request_ttl_s", positive=True)
        _finite(response_ttl_s, "response_ttl_s", positive=True)
        request = self.earliest_path(collector, authority, created_at=created_at, deadline=deadline,
                                     size_bytes=request_bytes, ttl_s=request_ttl_s)
        if request is None or request.arrived_at + processing_delay_s > deadline:
            return None
        response = self.earliest_path(authority, collector,
                                      created_at=request.arrived_at + processing_delay_s,
                                      deadline=deadline, size_bytes=response_bytes, ttl_s=response_ttl_s)
        return (request, response) if response else None

    def feasible_weight(self, collector: str, weights: dict[str, int], **kwargs) -> dict:
        if not weights or any(isinstance(w, bool) or not isinstance(w, int) or w <= 0 for w in weights.values()):
            raise ValueError("authority weights must be positive integer units")
        feasible = [authority for authority in sorted(weights)
                    if self.request_response(collector, authority, **kwargs) is not None]
        return {"feasible_authorities": feasible, "feasible_weight_units": sum(weights[a] for a in feasible),
                "contact_layer": self.layer, "evidence_kind": "conditional_optimistic_model_bound",
                "assumptions": ["whole bundle within one contact", "known future schedule",
                                "unlimited waiting storage", "no competing capacity demand", "no copy limit"]}
