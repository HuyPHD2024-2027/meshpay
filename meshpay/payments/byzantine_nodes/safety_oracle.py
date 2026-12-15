"""Trace oracle for Byzantine weighted-quorum safety meshpay.experiments."""

from __future__ import annotations

import time
import threading
from typing import Any, Callable, Iterable

from meshpay.payments.quorum import has_weighted_quorum, verify_authority_vote
from meshpay.payments.weighted_quorum import WeightSnapshot
from meshpay.payments.types.transaction import ConfirmationOrder, SignedTransferOrder, TransferOrder


class ByzantineSafetyOracle:
    """Observe protocol objects without changing or terminating execution.

    Safety is violated only when two different order IDs for the same
    ``(payer, sequence, epoch)`` both have protocol-valid confirmations.
    Merely crossing the Byzantine-weight assumption is reported separately.
    """

    def __init__(
        self,
        snapshot_for_epoch: Callable[[int], WeightSnapshot | None],
        byzantine_authorities: Iterable[str] = (),
        event_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._snapshot_for_epoch = snapshot_for_epoch
        self.byzantine_authorities = frozenset(str(name) for name in byzantine_authorities)
        self._event_sink = event_sink
        self._lock = threading.RLock()
        self._cases: dict[tuple[str, int, int], dict[str, Any]] = {}
        self.weight_timeline: list[dict[str, Any]] = []

    @staticmethod
    def _key(order: TransferOrder, epoch: int) -> tuple[str, int, int]:
        return order.sender, int(order.sequence_number), int(epoch)

    @staticmethod
    def _key_text(key: tuple[str, int, int]) -> str:
        return f"{key[0]}|{key[1]}|{key[2]}"

    def _case(self, order: TransferOrder, epoch: int) -> dict[str, Any]:
        key = self._key(order, epoch)
        case = self._cases.setdefault(
            key,
            {
                "payer": order.sender,
                "sequence_number": order.sequence_number,
                "epoch": int(epoch),
                "orders": {},
                "votes": {},
                "candidate_confirmations": set(),
                "valid_confirmations": set(),
            },
        )
        case["orders"][str(order.order_id)] = {
            "recipient": order.recipient,
            "amount": order.amount,
        }
        case["votes"].setdefault(str(order.order_id), {})
        return case

    def observe(self, obj: object, *, phase: str = "unknown") -> None:
        with self._lock:
            if isinstance(obj, TransferOrder):
                self._case(obj, obj.epoch)
            elif isinstance(obj, SignedTransferOrder):
                order = obj.transfer_order
                vote = obj.authority_vote
                case = self._case(order, vote.epoch)
                snapshot = self._snapshot_for_epoch(vote.epoch)
                valid = snapshot is not None and verify_authority_vote(order, vote, snapshot)
                case["votes"][str(order.order_id)][str(vote.authority)] = {
                    "valid": bool(valid),
                    "weight_units": vote.weight_units,
                    "byzantine": str(vote.authority) in self.byzantine_authorities,
                }
                self.record_weight_snapshot(
                    epoch=vote.epoch,
                    phase=phase,
                    signed_votes=case["votes"][str(order.order_id)],
                )
            elif isinstance(obj, ConfirmationOrder):
                order = obj.transfer_order
                case = self._case(order, obj.quorum_epoch)
                order_id = str(order.order_id)
                case["candidate_confirmations"].add(order_id)
                if self._valid_confirmation(obj):
                    case["valid_confirmations"].add(order_id)
                self.record_weight_snapshot(
                    epoch=obj.quorum_epoch,
                    phase=phase,
                    signed_votes={
                        str(vote.authority): {
                            "valid": True,
                            "weight_units": vote.weight_units,
                            "byzantine": str(vote.authority) in self.byzantine_authorities,
                        }
                        for vote in obj.authority_votes
                    },
                )
            else:
                return

            if self._event_sink is not None:
                summary = (
                    self._case_report(self._key(obj.transfer_order, obj.quorum_epoch))
                    if isinstance(obj, ConfirmationOrder) else None
                )
                self._event_sink({
                    "event": "safety_oracle_observation",
                    "object_type": type(obj).__name__,
                    "phase": phase,
                    "safety_violation": bool(summary and summary["safety_violation"]),
                })

    def _valid_confirmation(self, confirmation: ConfirmationOrder) -> bool:
        order = confirmation.transfer_order
        if str(confirmation.order_id) != str(order.order_id):
            return False
        snapshot = self._snapshot_for_epoch(confirmation.quorum_epoch)
        if snapshot is None:
            return False
        if (
            confirmation.total_weight_units != snapshot.total_weight_units
            or confirmation.committee_digest != snapshot.committee_digest
            or not confirmation.authority_votes
        ):
            return False
        if any(
            not verify_authority_vote(order, vote, snapshot)
            for vote in confirmation.authority_votes
        ):
            return False
        return has_weighted_quorum(order, confirmation.authority_votes, snapshot)

    def record_weight_snapshot(
        self,
        *,
        epoch: int,
        phase: str,
        signed_votes: dict[str, dict[str, Any]] | None = None,
        reachable_authorities: Iterable[str] | None = None,
        timestamp: float | None = None,
    ) -> None:
        with self._lock:
            snapshot = self._snapshot_for_epoch(epoch)
            if snapshot is None:
                return
            byzantine_weight = sum(
                snapshot.weight_for(name) for name in self.byzantine_authorities
            )
            signed_votes = signed_votes or {}
            valid_signers = {
                str(name) for name, vote in signed_votes.items() if vote.get("valid")
            }
            reachable = (
                {str(name) for name in reachable_authorities}
                if reachable_authorities is not None
                else None
            )
            self.weight_timeline.append({
                "time": float(timestamp if timestamp is not None else time.time()),
                "phase": str(phase),
                "epoch": snapshot.epoch,
                "total_weight_units": snapshot.total_weight_units,
                "byzantine_weight_units": byzantine_weight,
                "honest_weight_units": snapshot.total_weight_units - byzantine_weight,
                "byzantine_weight_fraction": (
                    byzantine_weight / snapshot.total_weight_units
                    if snapshot.total_weight_units else 0.0
                ),
                "assumption_holds": byzantine_weight * 3 < snapshot.total_weight_units,
                "signed_weight_units": sum(
                    snapshot.weight_for(name) for name in valid_signers
                ),
                "signed_byzantine_weight_units": sum(
                    snapshot.weight_for(name)
                    for name in valid_signers
                    if name in self.byzantine_authorities
                ),
                "signed_honest_weight_units": sum(
                    snapshot.weight_for(name)
                    for name in valid_signers
                    if name not in self.byzantine_authorities
                ),
                "reachable_weight_units": (
                    sum(snapshot.weight_for(name) for name in reachable)
                    if reachable is not None else None
                ),
                "reachable_byzantine_weight_units": (
                    sum(
                        snapshot.weight_for(name)
                        for name in reachable
                        if name in self.byzantine_authorities
                    )
                    if reachable is not None else None
                ),
                "reachable_honest_weight_units": (
                    sum(
                        snapshot.weight_for(name)
                        for name in reachable
                        if name not in self.byzantine_authorities
                    )
                    if reachable is not None else None
                ),
            })

    def _case_report(self, key: tuple[str, int, int]) -> dict[str, Any]:
        case = self._cases[key]
        snapshot = self._snapshot_for_epoch(key[2])
        total = snapshot.total_weight_units if snapshot else 0
        byzantine_weight = (
            sum(snapshot.weight_for(name) for name in self.byzantine_authorities)
            if snapshot else 0
        )
        signed_weights: dict[str, dict[str, int]] = {}
        for order_id, votes in case["votes"].items():
            valid = {name: row for name, row in votes.items() if row["valid"]}
            signed_weights[order_id] = {
                "total": sum(int(row["weight_units"]) for row in valid.values()),
                "byzantine": sum(
                    int(row["weight_units"])
                    for row in valid.values() if row["byzantine"]
                ),
                "honest": sum(
                    int(row["weight_units"])
                    for row in valid.values() if not row["byzantine"]
                ),
            }
        valid_confirmations = sorted(case["valid_confirmations"])
        return {
            "key": self._key_text(key),
            "payer": case["payer"],
            "sequence_number": case["sequence_number"],
            "epoch": case["epoch"],
            "orders": dict(sorted(case["orders"].items())),
            "conflicting_order_count": len(case["orders"]),
            "signed_weight_by_order": signed_weights,
            "candidate_confirmations": sorted(case["candidate_confirmations"]),
            "valid_confirmations": valid_confirmations,
            "safety_violation": len(valid_confirmations) > 1,
            "total_weight_units": total,
            "byzantine_weight_units": byzantine_weight,
            "byzantine_weight_fraction": byzantine_weight / total if total else 0.0,
            "assumption_holds": byzantine_weight * 3 < total if total else None,
        }

    def report(self) -> dict[str, Any]:
        with self._lock:
            cases = [self._case_report(key) for key in sorted(self._cases)]
            violating = [case["key"] for case in cases if case["safety_violation"]]
            known_epochs = [key[2] for key in self._cases]
            known_epochs.extend(int(row["epoch"]) for row in self.weight_timeline)
            snapshot = self._snapshot_for_epoch(max(known_epochs, default=0))
            byzantine_weight = sum(
                snapshot.weight_for(name) for name in self.byzantine_authorities
            ) if snapshot is not None else 0
            return {
                "assumption_holds": (
                    byzantine_weight * 3 < snapshot.total_weight_units
                    if snapshot is not None else None
                ),
                "byzantine_weight_units": byzantine_weight,
                "total_weight_units": snapshot.total_weight_units if snapshot is not None else None,
                "safety_violation_observed": bool(violating),
                "violating_keys": violating,
                "case_count": len(cases),
                "cases": cases,
                "weight_timeline": list(self.weight_timeline),
                "note": (
                    "assumption_holds reports F_e < W_e/3. A false value is loss of "
                    "the proof assumption, not itself an observed safety violation. "
                    "Reachable weights remain null unless measured reachability is supplied."
                ),
            }
