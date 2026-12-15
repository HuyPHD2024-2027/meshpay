"""Deterministic Byzantine user behaviors for MeshPay emulation.

The class deliberately reuses :class:`Client` for all honest state changes.
Only the transfer objects selected by an explicit Byzantine profile deviate.
Routers still receive ordinary MeshPay payloads and remain payload-agnostic.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping
from uuid import uuid4

from meshpay.payments.crypto import sign_payload
from meshpay.payments.nodes.client import Client
from meshpay.payments.types.transaction import SignedTransferOrder, TransferOrder

from .byzantine_profiles import (
    ActivationPhase,
    ActorProfile,
    ActorRole,
    UserBehavior,
)


@dataclass(frozen=True)
class ByzantineTransferAttempt:
    """One object to inject, with accounting metadata for the runtime."""

    order: TransferOrder
    action: str
    phase: str
    count_as_payment: bool
    is_byzantine_action: bool
    reason: str


class ByzantineClient(Client):
    def __init__(
        self,
        *args,
        byzantine_profile: ActorProfile | Mapping[str, Any] | None = None,
        byzantine_seed: int = 0,
        byzantine_event_sink: Callable[[dict[str, Any]], None] | None = None,
        **kwargs,
    ) -> None:
        profile = (
            byzantine_profile
            if isinstance(byzantine_profile, ActorProfile)
            else ActorProfile.from_dict(ActorRole.USER, byzantine_profile)
        )
        self.byzantine_profile = profile
        self.byzantine_seed = int(byzantine_seed)
        self.byzantine_events: list[dict[str, Any]] = []
        self._byzantine_event_sink = byzantine_event_sink
        self._byzantine_rng = random.Random(self.byzantine_seed)
        self._action_by_order: dict[str, dict[str, Any]] = {}
        self._withheld_order_ids: set[str] = set()
        self._flood_emitted = 0
        super().__init__(*args, **kwargs)
        self._record_node_event("byzantine_node_initialized", reason="profile_loaded")

    @property
    def is_byzantine(self) -> bool:
        return True

    def set_byzantine_event_sink(
        self,
        sink: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        self._byzantine_event_sink = sink

    def _record_node_event(self, event: str, **fields: Any) -> None:
        entry = {
            "event": event,
            "actor": self.name,
            "actor_role": ActorRole.USER.value,
            "behavior": self.byzantine_profile.behavior,
            "activation": self.byzantine_profile.activation.value,
            "seed": self.byzantine_seed,
            **fields,
        }
        self.byzantine_events.append(entry)
        if self._byzantine_event_sink is not None:
            self._byzantine_event_sink(dict(entry))

    def action_for_order(self, order_id: str) -> dict[str, Any] | None:
        action = self._action_by_order.get(str(order_id))
        return dict(action) if action is not None else None

    def _profile_is_active(self, phase: str) -> bool:
        activation = self.byzantine_profile.activation
        if activation is ActivationPhase.ALWAYS:
            return True
        return activation.value == str(phase)

    def _should_activate(self, phase: str) -> bool:
        if self.byzantine_profile.behavior == UserBehavior.HONEST.value:
            return False
        if not self._profile_is_active(phase):
            return False
        return self._byzantine_rng.random() < self.byzantine_profile.probability

    def _remember_action(self, attempt: ByzantineTransferAttempt) -> None:
        if not attempt.is_byzantine_action:
            return
        order = attempt.order
        metadata = {
            "action": attempt.action,
            "phase": attempt.phase,
            "reason": attempt.reason,
            "order_id": str(order.order_id),
            "sequence_number": order.sequence_number,
        }
        self._action_by_order[str(order.order_id)] = metadata
        self._record_node_event(
            "byzantine_action_attempted",
            **metadata,
            recipient=order.recipient,
            amount=order.amount,
        )

    def _honest_attempt(
        self,
        recipient: str,
        amount: int,
        sender_account: str | None,
        phase: str,
    ) -> ByzantineTransferAttempt:
        return ByzantineTransferAttempt(
            order=super().pay(recipient, amount, sender_account),
            action=UserBehavior.HONEST.value,
            phase=phase,
            count_as_payment=True,
            is_byzantine_action=False,
            reason="profile_inactive",
        )

    def _release_local_pending(self, order: TransferOrder) -> None:
        """Allow an attacker account to issue another rejected object later."""
        order_id = str(order.order_id)
        self.pending_transfers.pop(order_id, None)
        self.signed_transfer_orders.pop(order_id, None)
        self.pending_by_account.pop(order.sender, None)

    def _new_signed_order(
        self,
        sender_account: str,
        recipient: str,
        amount: int,
    ) -> TransferOrder:
        wallet = self.accounts[sender_account]
        order = TransferOrder(
            order_id=uuid4(),
            sender=sender_account,
            recipient=recipient,
            amount=amount,
            sequence_number=wallet.next_sequence(),
            timestamp=time.time(),
            signature=None,
        )
        order.signature = sign_payload(sender_account, order.signing_dict())
        return order

    def _flood_budget(self) -> int:
        params = self.byzantine_profile.parameters
        maximum = max(0, min(int(params.get("max_messages", 64)), 1000))
        if self.byzantine_profile.rate_per_second > 0:
            window = max(0.0, float(params.get("window_seconds", 1.0)))
            requested = int(self.byzantine_profile.rate_per_second * window)
        else:
            requested = int(params.get("burst_size", 1))
        return max(0, min(requested, maximum))

    def prepare_payment_attempts(
        self,
        recipient: str,
        amount: int,
        sender_account: str | None = None,
        phase: str = ActivationPhase.ALWAYS.value,
    ) -> list[ByzantineTransferAttempt]:
        """Build one logical payment and any extra malicious DTN objects.

        Exactly one returned item has ``count_as_payment=True``. Additional
        equivocations, replays, and flood items are Byzantine overhead and do
        not inflate the benchmark's created-payment denominator.
        """
        with self._lock:
            sender_account = sender_account or self.name
            if sender_account not in self.accounts:
                raise ValueError(f"{self.name} does not host account {sender_account}")
            if amount <= 0:
                raise ValueError("amount must be positive")
            if not self._should_activate(phase):
                return [self._honest_attempt(recipient, amount, sender_account, phase)]

            behavior = self.byzantine_profile.behavior
            attempts: list[ByzantineTransferAttempt]

            if behavior == UserBehavior.INVALID_SIGNATURE.value:
                order = super().pay(recipient, amount, sender_account)
                order.signature = f"invalid:{self.byzantine_seed}:{order.order_id}"
                self._release_local_pending(order)
                attempts = [ByzantineTransferAttempt(
                    order, behavior, phase, True, True, "signature_field_mutated"
                )]

            elif behavior == UserBehavior.OVERSPEND.value:
                wallet = self.accounts[sender_account]
                malicious_amount = max(amount, wallet.balance + 1)
                order = self._new_signed_order(sender_account, recipient, malicious_amount)
                attempts = [ByzantineTransferAttempt(
                    order, behavior, phase, True, True, "amount_exceeds_local_balance"
                )]

            else:
                base = super().pay(recipient, amount, sender_account)
                attempts = [ByzantineTransferAttempt(
                    base, UserBehavior.HONEST.value, phase, True, False, "logical_payment"
                )]

                if behavior == UserBehavior.DOUBLE_SPEND.value:
                    conflict_recipient = str(
                        self.byzantine_profile.parameters.get(
                            "conflict_recipient", f"{recipient}-conflict"
                        )
                    )
                    conflict = TransferOrder(
                        order_id=uuid4(),
                        sender=base.sender,
                        recipient=conflict_recipient,
                        amount=base.amount,
                        sequence_number=base.sequence_number,
                        timestamp=base.timestamp,
                        signature=None,
                        epoch=base.epoch,
                        ttl=base.ttl,
                    )
                    conflict.signature = sign_payload(base.sender, conflict.signing_dict())
                    self.pending_transfers[str(conflict.order_id)] = conflict
                    attempts.append(ByzantineTransferAttempt(
                        conflict, behavior, phase, False, True,
                        "same_sender_sequence_conflicting_recipient",
                    ))

                elif behavior == UserBehavior.REPLAY.value:
                    replay_count = max(
                        1,
                        min(int(self.byzantine_profile.parameters.get("replay_count", 1)), 1000),
                    )
                    attempts.extend(
                        ByzantineTransferAttempt(
                            base, behavior, phase, False, True, "exact_transfer_replay"
                        )
                        for _ in range(replay_count)
                    )

                elif behavior == UserBehavior.WITHHOLD_CONFIRMATION.value:
                    self._withheld_order_ids.add(str(base.order_id))
                    attempts[0] = ByzantineTransferAttempt(
                        base, behavior, phase, True, True, "confirmation_withheld_after_quorum"
                    )

                elif behavior == UserBehavior.FLOOD.value:
                    remaining = max(0, self._flood_budget() - self._flood_emitted)
                    per_trigger = max(
                        1,
                        min(
                            int(self.byzantine_profile.parameters.get("max_per_trigger", 64)),
                            1000,
                        ),
                    )
                    emitted_now = min(remaining, per_trigger)
                    attempts.extend(
                        ByzantineTransferAttempt(
                            base, behavior, phase, False, True, "bounded_exact_replay_flood"
                        )
                        for _ in range(emitted_now)
                    )
                    self._flood_emitted += emitted_now

            for attempt in attempts:
                self._remember_action(attempt)
            return attempts

    def _allow_confirmation_creation(
        self,
        order: TransferOrder,
        signed_transfers: list[SignedTransferOrder],
    ) -> bool:
        order_id = str(order.order_id)
        if order_id not in self._withheld_order_ids:
            return True
        action = self.action_for_order(order_id) or {}
        self._record_node_event(
            "byzantine_action_accepted",
            action=UserBehavior.WITHHOLD_CONFIRMATION.value,
            order_id=order_id,
            sequence_number=order.sequence_number,
            phase=action.get("phase", ActivationPhase.ALWAYS.value),
            reason="valid_quorum_observed_confirmation_suppressed",
            outcome_stage="client_confirmation",
            signer_count=len(signed_transfers),
        )
        return False
