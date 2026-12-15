"""Run-scoped performance-weight registry for MeshPay quorum certificates."""

from __future__ import annotations

from typing import Mapping
import fcntl
import json
import math
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable


TOTAL_WEIGHT_UNITS = 1_000_000
REGISTRY_VERSION = 1


@dataclass(frozen=True)
class WeightSnapshot:
    epoch: int
    committee: tuple[str, ...]
    committee_digest: str
    weights: Dict[str, int]
    total_weight_units: int

    def weight_for(self, authority: str) -> int:
        return int(self.weights.get(authority, 0))


class WeightRegistry:
    """Run-local cache of durable weighted-quorum epoch snapshots.

    The active epoch is immutable for certificate validation.  Keeping that
    snapshot in memory avoids a lock, JSON rewrite, and ``fsync`` on every
    delivered vote.  The registry is persisted when an epoch rolls over, which
    is the only point at which the snapshot changes.
    """

    _cache_lock = threading.RLock()
    _state_cache: dict[str, dict] = {}

    def __init__(
        self,
        path: str | Path,
        committee: Iterable[str],
        epoch_size: int = 100,
        max_power_share: float = 0.30,
        stakes: Mapping[str, int] | None = None,
        baseline_factor: float = 0.5,
    ) -> None:
        self.path = Path(path)
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        self.committee = tuple(sorted(set(committee)))
        self.epoch_size = int(epoch_size)
        self.baseline_factor = float(baseline_factor)
        if not self.committee:
            raise ValueError("weighted quorum requires a non-empty committee")
        if self.epoch_size < 1:
            raise ValueError("weight epoch size must be at least 1")
        if not 0.0 <= self.baseline_factor <= 1.0:
            raise ValueError("baseline factor must be in [0, 1]")

        self.stakes = (
            {name: max(1, int(stakes.get(name, 1000))) for name in self.committee}
            if stakes is not None
            else {name: 1000 for name in self.committee}
        )
        total_stake = sum(self.stakes.values())
        max_stake_share = (
            max(self.stakes.values()) / total_stake if total_stake > 0 else 0.0
        )
        # Ensure max_power_share is at least as large as the highest configured stake share
        self.max_power_share = max(float(max_power_share), max_stake_share)
        if not 0.0 < self.max_power_share <= 1.0:
            raise ValueError("max voting power share must be in (0, 1]")

    def initialize(self) -> WeightSnapshot:
        with self._cache_lock:
            state = self._state()
            self._validate_configuration(state)
            return self._snapshot(state)

    def current_snapshot(self) -> WeightSnapshot:
        return self.initialize()

    def snapshot_for_epoch(self, epoch: int) -> WeightSnapshot | None:
        with self._cache_lock:
            state = self._state()
            self._validate_configuration(state)
            raw = state["snapshots"].get(str(int(epoch)))
            return self._snapshot_from_raw(raw) if raw else None

    def record_finalization(self, order_id: str, signers: Iterable[str]) -> WeightSnapshot:
        """Record one finalized certificate and apply an epoch rollover if due."""
        unique_signers = sorted(set(signers))
        if not unique_signers or any(signer not in self.committee for signer in unique_signers):
            raise ValueError("finalization signers must be committee members")

        with self._cache_lock:
            state = self._state()
            self._validate_configuration(state)
            if order_id in state["finalized_order_ids"]:
                return self._snapshot(state)

            state["finalized_order_ids"].append(order_id)
            for signer in unique_signers:
                state["pending_rewards"][signer] += 1
            state["finalizations_in_epoch"] += 1

            if state["finalizations_in_epoch"] >= self.epoch_size:
                for authority, reward in state["pending_rewards"].items():
                    state["tx_counts"][authority] += int(reward)
                    state["pending_rewards"][authority] = 0
                state["finalizations_in_epoch"] = 0
                state["current_epoch"] += 1
                snapshot = self._make_snapshot(state)
                state["snapshots"][str(state["current_epoch"])] = snapshot
                # Epoch snapshots are certificate inputs, so make the new one
                # durable atomically.  Active-epoch rewards remain in memory
                # until the next rollover instead of rewriting the registry on
                # every finalized payment.
                self._persist(state)

            return self._snapshot(state)

    def authority_stats(self, authority: str) -> tuple[int, int]:
        with self._cache_lock:
            state = self._state()
            self._validate_configuration(state)
            snapshot = self._snapshot(state)
            return int(state["tx_counts"].get(authority, 0)), snapshot.weight_for(authority)

    def _cache_key(self) -> str:
        return str(self.path.resolve())

    def _state(self) -> dict:
        key = self._cache_key()
        state = self._state_cache.get(key)
        if state is None:
            state = self._load_or_create()
            self._state_cache[key] = state
        return state

    def _load_or_create(self) -> dict:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = self.lock_path.open("a+", encoding="utf-8")
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            state = self._read_or_create()
            self._validate_configuration(state)
            if not self.path.exists():
                self._write(state)
            return state
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            lock.close()

    def _persist(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = self.lock_path.open("a+", encoding="utf-8")
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            self._write(state)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            lock.close()

    def _read_or_create(self) -> dict:
        if not self.path.exists():
            state = {
                "version": REGISTRY_VERSION,
                "committee": list(self.committee),
                "committee_digest": self._committee_digest(),
                "epoch_size": self.epoch_size,
                "max_power_share": self.max_power_share,
                "stakes": {name: int(self.stakes[name]) for name in self.committee},
                "baseline_factor": float(self.baseline_factor),
                "current_epoch": 0,
                "tx_counts": {authority: 0 for authority in self.committee},
                "pending_rewards": {authority: 0 for authority in self.committee},
                "finalizations_in_epoch": 0,
                "finalized_order_ids": [],
                "snapshots": {},
            }
            state["snapshots"]["0"] = self._make_snapshot(state)
            return state
        with self.path.open(encoding="utf-8") as f:
            state = json.load(f)
            if "stakes" in state:
                self.stakes = {name: int(state["stakes"].get(name, 1000)) for name in self.committee}
            if "baseline_factor" in state:
                self.baseline_factor = float(state["baseline_factor"])
            if "max_power_share" in state:
                self.max_power_share = float(state["max_power_share"])
            return state

    def _validate_configuration(self, state: dict) -> None:
        expected = {
            "version": REGISTRY_VERSION,
            "committee": list(self.committee),
            "committee_digest": self._committee_digest(),
            "epoch_size": self.epoch_size,
        }
        for key, value in expected.items():
            if state.get(key) != value:
                raise ValueError(f"weighted quorum registry mismatch for {key}")

    def _snapshot(self, state: dict) -> WeightSnapshot:
        raw = state["snapshots"][str(state["current_epoch"])]
        return self._snapshot_from_raw(raw)

    def _snapshot_from_raw(self, raw: dict) -> WeightSnapshot:
        return WeightSnapshot(
            epoch=int(raw["epoch"]),
            committee=tuple(raw["committee"]),
            committee_digest=str(raw["committee_digest"]),
            weights={str(k): int(v) for k, v in raw["weights"].items()},
            total_weight_units=int(raw["total_weight_units"]),
        )

    def _make_snapshot(self, state: dict) -> dict:
        tx_counts = {name: int(state["tx_counts"][name]) for name in self.committee}
        return {
            "epoch": int(state["current_epoch"]),
            "committee": list(self.committee),
            "committee_digest": self._committee_digest(),
            "weights": self._allocate_weights(tx_counts),
            "total_weight_units": TOTAL_WEIGHT_UNITS,
        }

    def _allocate_weights(self, tx_counts: Dict[str, int]) -> Dict[str, int]:
        max_tx = max([max(0, int(tx_counts.get(name, 0))) for name in self.committee] or [0])
        raw = {}
        for name in self.committee:
            stake = max(1, int(self.stakes.get(name, 1000)))
            tx = max(0, int(tx_counts.get(name, 0)))
            perf_factor = self.baseline_factor + (1.0 - self.baseline_factor) * ((1.0 + tx) / (1.0 + max_tx))
            raw[name] = max(1.0, stake * perf_factor)

        cap = max(
            int(math.ceil(TOTAL_WEIGHT_UNITS / len(self.committee))),
            int(math.floor(self.max_power_share * TOTAL_WEIGHT_UNITS)),
        )
        remaining = set(self.committee)
        allocated = {name: 0 for name in self.committee}
        budget = TOTAL_WEIGHT_UNITS
        while remaining:
            raw_total = sum(raw[name] for name in remaining)
            capped = [
                name for name in remaining
                if raw[name] * budget / raw_total > cap
            ]
            if not capped:
                quotas = {name: raw[name] * budget / raw_total for name in remaining}
                for name, quota in quotas.items():
                    allocated[name] = int(math.floor(quota))
                remainder = budget - sum(allocated[name] for name in remaining)
                for name in sorted(remaining, key=lambda n: (quotas[n] % 1, n), reverse=True)[:remainder]:
                    allocated[name] += 1
                break
            for name in capped:
                allocated[name] = cap
                budget -= cap
                remaining.remove(name)
        return allocated

    def _committee_digest(self) -> str:
        import hashlib

        payload = ",".join(self.committee).encode("ascii")
        return hashlib.sha256(payload).hexdigest()

    def _write(self, state: dict) -> None:
        temp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        with temp_path.open("w", encoding="utf-8") as f:
            json.dump(state, f, sort_keys=True, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, self.path)
