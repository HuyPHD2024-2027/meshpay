"""Opt-in atomic application-bundle budget for controlled contact meshpay.experiments.

The budget limits distinct DTN bundles offered to one peer during a configured
wall-clock interval. It is an enforced application-service budget, not a claim
about unused 802.11 radio capacity. Routing and payload contents stay opaque.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import threading

from meshpay.dtn.bundle import Bundle


@dataclass(frozen=True)
class ContactBudgetConfig:
    peer: str
    start_at: float
    end_at: float
    max_wire_bytes: int
    max_bundles: int

    def __post_init__(self) -> None:
        if (not self.peer or not math.isfinite(self.start_at) or not math.isfinite(self.end_at)
                or self.end_at <= self.start_at or type(self.max_wire_bytes) is not int
                or self.max_wire_bytes < 1 or type(self.max_bundles) is not int
                or self.max_bundles < 1):
            raise ValueError("invalid contact budget")


class ContactBudget:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.config: ContactBudgetConfig | None = None
        self.admitted: dict[str, int] = {}
        self.used_wire_bytes = 0

    def configure(self, config: ContactBudgetConfig | None) -> None:
        with self._lock:
            self.config = config
            self.admitted.clear()
            self.used_wire_bytes = 0

    def applies(self, bundle: Bundle, peer: str) -> bool:
        with self._lock:
            return self.config is not None and peer == self.config.peer and bundle.dst == peer

    def decision(self, bundle: Bundle, peer: str, wire_bytes: int, *, now: float) -> str:
        with self._lock:
            if type(wire_bytes) is not int or wire_bytes < 0 or not math.isfinite(now):
                raise ValueError("invalid contact-budget service observation")
            config = self.config
            if config is None or peer != config.peer or bundle.dst != peer:
                return "pass"
            if now < config.start_at:
                return "hold_before_contact"
            if now >= config.end_at:
                return "deny_after_contact"
            if bundle.bundle_id in self.admitted:
                return "pass"
            if len(self.admitted) >= config.max_bundles or self.used_wire_bytes + wire_bytes > config.max_wire_bytes:
                return "deny_budget"
            self.admitted[bundle.bundle_id] = wire_bytes
            self.used_wire_bytes += wire_bytes
            return "pass"

    def snapshot(self) -> dict:
        with self._lock:
            return {"admitted_bundle_ids": sorted(self.admitted),
                    "admitted_wire_bytes": self.used_wire_bytes,
                    "max_wire_bytes": self.config.max_wire_bytes if self.config else None,
                    "max_bundles": self.config.max_bundles if self.config else None}
