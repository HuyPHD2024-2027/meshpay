"""Transit-only Byzantine relay decisions, independent of routing selection."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import time

from meshpay.dtn.bundle import Bundle


POLICIES = {"honest", "drop_all", "drop_transfer_order", "drop_signed_transfer_order",
            "probabilistic_drop", "delay"}


def payload_kind(bundle: Bundle) -> str | None:
    payload = bundle.payload
    if not isinstance(payload, dict):
        return None
    if payload.get("type") != "payload_batch":
        return payload.get("type")
    data = payload.get("data")
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items or not all(isinstance(item, dict) for item in items):
        return "mixed_batch"
    kinds = {item.get("type") for item in items}
    return next(iter(kinds)) if len(kinds) == 1 else "mixed_batch"


@dataclass(frozen=True)
class RelayPolicyConfig:
    policy: str = "honest"
    probability: float = 0.0
    delay_s: float = 0.0
    seed: int = 0

    def __post_init__(self):
        if self.policy not in POLICIES:
            raise ValueError("unknown relay policy")
        if (isinstance(self.probability, bool) or not isinstance(self.probability, (int, float))
                or not math.isfinite(self.probability) or not 0 <= self.probability <= 1):
            raise ValueError("relay drop probability must be in [0,1]")
        if (isinstance(self.delay_s, bool) or not isinstance(self.delay_s, (int, float))
                or not math.isfinite(self.delay_s) or self.delay_s < 0):
            raise ValueError("relay delay must be nonnegative")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise ValueError("relay seed must be an integer")


class RelayFaultPolicy:
    def __init__(self, node: str, config: RelayPolicyConfig | None = None):
        self.node = node
        self.config = config or RelayPolicyConfig()
        self.active = False
        self._held_until: dict[str, float] = {}
        self._released: set[str] = set()

    def configure(self, config: RelayPolicyConfig, active: bool) -> None:
        self.config = config
        self.active = active

    def transit(self, bundle: Bundle) -> bool:
        return bundle.src != self.node and bundle.dst != self.node

    def decision(self, bundle: Bundle, *, now: float | None = None) -> str:
        current = time.time() if now is None else now
        release_at = self._held_until.get(bundle.bundle_id)
        if release_at is not None:
            if current < release_at:
                return "hold"
            self._held_until.pop(bundle.bundle_id, None)
            self._released.add(bundle.bundle_id)
        if not self.active or not self.transit(bundle):
            return "pass"
        kind = payload_kind(bundle)
        policy = self.config.policy
        if policy == "drop_all":
            return "drop"
        if policy == "drop_transfer_order":
            return "drop" if kind == "transfer_order" else "pass"
        if policy == "drop_signed_transfer_order":
            return "drop" if kind == "signed_transfer_order" else "pass"
        if policy == "probabilistic_drop":
            digest = hashlib.sha256(f"{self.config.seed}:{self.node}:{bundle.bundle_id}".encode()).digest()
            sample = int.from_bytes(digest[:8], "big") / 2**64
            return "drop" if sample < self.config.probability else "pass"
        if policy == "delay":
            if bundle.bundle_id in self._released:
                return "pass"
            self._held_until[bundle.bundle_id] = current + self.config.delay_s
            return "hold" if self.config.delay_s > 0 else "pass"
        return "pass"
