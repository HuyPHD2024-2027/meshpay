"""Deterministic Byzantine authority behaviors for MeshPay emulation."""

from __future__ import annotations

import hashlib
import time
from typing import Any, Callable, Mapping

from meshpay.payments.crypto import sign_payload
from meshpay.payments.nodes.authority import Authority
from meshpay.payments.quorum import authority_vote_signing_dict
from meshpay.payments.types.transaction import AuthorityVote, SignedTransferOrder, TransferOrder

from .byzantine_profiles import (
    ActivationPhase,
    ActorProfile,
    ActorRole,
    AuthorityBehavior,
)


class ByzantineAuthority(Authority):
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
            else ActorProfile.from_dict(ActorRole.AUTHORITY, byzantine_profile)
        )
        self.byzantine_profile = profile
        self.byzantine_seed = int(byzantine_seed)
        self.byzantine_events: list[dict[str, Any]] = []
        self._byzantine_event_sink = byzantine_event_sink
        self._byzantine_phase = ActivationPhase.ALWAYS.value
        self._action_by_order: dict[str, dict[str, Any]] = {}
        self._equivocation_orders: set[str] = set()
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

    def set_byzantine_phase(self, phase: str) -> None:
        previous = self._byzantine_phase
        self._byzantine_phase = str(phase)
        if previous != self._byzantine_phase:
            self._record_node_event("authority_phase_observed", previous_phase=previous)

    def action_for_order(self, order_id: str) -> dict[str, Any] | None:
        action = self._action_by_order.get(str(order_id))
        return dict(action) if action is not None else None

    def _record_node_event(self, event: str, **fields: Any) -> None:
        entry = {
            "event": event,
            "actor": self.name,
            "actor_role": ActorRole.AUTHORITY.value,
            "behavior": self.byzantine_profile.behavior,
            "activation": self.byzantine_profile.activation.value,
            "seed": self.byzantine_seed,
            "phase": self._byzantine_phase,
            "collusion_group": self.byzantine_profile.parameters.get("collusion_group"),
            **fields,
        }
        self.byzantine_events.append(entry)
        if self._byzantine_event_sink is not None:
            self._byzantine_event_sink(dict(entry))

    def _profile_is_active(self, order: TransferOrder) -> bool:
        profile = self.byzantine_profile
        if profile.behavior == AuthorityBehavior.HONEST.value:
            return False
        if (
            profile.activation is not ActivationPhase.ALWAYS
            and profile.activation.value != self._byzantine_phase
        ):
            return False
        digest = hashlib.sha256(
            f"{self.byzantine_seed}:{self.name}:{profile.behavior}:{order.order_id}".encode(
                "utf-8"
            )
        ).digest()
        sample = int.from_bytes(digest[:8], "big") / float(1 << 64)
        return sample < profile.probability

    def _remember_action(self, order: TransferOrder, action: str, reason: str) -> None:
        self._action_by_order[str(order.order_id)] = {
            "actor": self.name,
            "behavior": self.byzantine_profile.behavior,
            "action": action,
            "phase": self._byzantine_phase,
            "attempt_reason": reason,
        }

    def _emit_action(
        self,
        event: str,
        order: TransferOrder,
        action: str,
        reason: str,
        **fields: Any,
    ) -> None:
        self._record_node_event(
            event,
            action=action,
            reason=reason,
            order_id=str(order.order_id),
            sender=order.sender,
            recipient=order.recipient,
            sequence_number=order.sequence_number,
            **fields,
        )

    def _selective_target_matches(self, order: TransferOrder) -> bool:
        params = self.byzantine_profile.parameters
        senders = {str(value) for value in params.get("senders", [])}
        recipients = {str(value) for value in params.get("recipients", [])}
        sender_hosts = {str(value) for value in params.get("sender_hosts", [])}
        recipient_hosts = {str(value) for value in params.get("recipient_hosts", [])}
        if senders and order.sender not in senders:
            return False
        if recipients and order.recipient not in recipients:
            return False
        if sender_hosts and order.sender.split("/", 1)[0] not in sender_hosts:
            return False
        if recipient_hosts and order.recipient.split("/", 1)[0] not in recipient_hosts:
            return False
        return True

    def _allow_transfer_response(self, order: TransferOrder) -> bool:
        if not self._profile_is_active(order):
            return True
        behavior = self.byzantine_profile.behavior

        if behavior == AuthorityBehavior.SILENT.value:
            self._emit_action(
                "byzantine_action_attempted", order, behavior, "valid_vote_suppressed"
            )
            self._emit_action(
                "byzantine_action_accepted", order, behavior, "authority_remained_silent"
            )
            return False

        if behavior == AuthorityBehavior.SELECTIVE_WITHHOLD.value:
            if not self._selective_target_matches(order):
                return True
            self._emit_action(
                "byzantine_action_attempted", order, behavior, "selected_vote_suppressed"
            )
            self._emit_action(
                "byzantine_action_accepted", order, behavior, "selective_withhold_applied"
            )
            return False

        if behavior == AuthorityBehavior.DELAY.value:
            delay = float(self.byzantine_profile.delay_seconds)
            self._emit_action(
                "byzantine_action_attempted", order, behavior, "response_delay_requested",
                delay_seconds=delay,
            )
            if delay > 0:
                time.sleep(delay)
            self._emit_action(
                "byzantine_action_accepted", order, behavior, "response_delayed",
                delay_seconds=delay,
            )
        return True

    def _allow_conflicting_pending(
        self,
        order: TransferOrder,
        existing_order: TransferOrder,
    ) -> bool:
        if self.byzantine_profile.behavior != AuthorityBehavior.EQUIVOCATE.value:
            return False
        if not self._profile_is_active(order):
            return False
        if (
            order.sender != existing_order.sender
            or order.sequence_number != existing_order.sequence_number
            or str(order.order_id) == str(existing_order.order_id)
        ):
            return False
        self._equivocation_orders.add(str(order.order_id))
        self._remember_action(order, AuthorityBehavior.EQUIVOCATE.value, "conflicting_vote_signed")
        self._emit_action(
            "byzantine_action_attempted",
            order,
            AuthorityBehavior.EQUIVOCATE.value,
            "same_sender_sequence_conflict_observed",
            conflicts_with=str(existing_order.order_id),
        )
        return True

    def _mutated_vote(
        self,
        order: TransferOrder,
        signed: SignedTransferOrder,
    ) -> tuple[SignedTransferOrder, str]:
        vote = signed.authority_vote
        behavior = self.byzantine_profile.behavior
        authority = str(vote.authority)
        epoch = vote.epoch
        weight = vote.weight_units
        total = vote.total_weight_units
        digest = vote.committee_digest
        reason = behavior

        if behavior == AuthorityBehavior.SIGN_INVALID.value:
            signature = f"invalid:{self.byzantine_seed}:{order.order_id}"
            reason = "authority_signature_corrupted"
        else:
            field = str(self.byzantine_profile.parameters.get("field", "weight_units"))
            if behavior == AuthorityBehavior.STALE_EPOCH.value:
                epoch = vote.epoch - 1
                reason = "vote_epoch_decremented"
            elif field == "authority":
                authority = f"{authority}-forged"
                reason = "authority_identity_corrupted"
            elif field == "total_weight_units":
                total = vote.total_weight_units + 1
                reason = "total_weight_corrupted"
            elif field == "committee_digest":
                digest = f"corrupt:{vote.committee_digest}"
                reason = "committee_digest_corrupted"
            else:
                weight = vote.weight_units + 1
                reason = "weight_units_corrupted"
            signature = sign_payload(
                authority,
                authority_vote_signing_dict(
                    order, authority, epoch, weight, total, digest
                ),
            )

        mutated = SignedTransferOrder(
            order_id=signed.order_id,
            transfer_order=order,
            authority_vote=AuthorityVote(
                authority=authority,
                signature=signature,
                epoch=epoch,
                weight_units=weight,
                total_weight_units=total,
                committee_digest=digest,
            ),
            timestamp=signed.timestamp,
        )
        return mutated, reason

    def _after_signed_transfer(
        self,
        order: TransferOrder,
        signed: SignedTransferOrder,
    ) -> SignedTransferOrder:
        behavior = self.byzantine_profile.behavior
        if str(order.order_id) in self._equivocation_orders:
            self._emit_action(
                "byzantine_action_accepted", order, behavior, "conflicting_vote_emitted",
                epoch=signed.authority_vote.epoch,
                weight_units=signed.authority_vote.weight_units,
            )
            return signed
        if not self._profile_is_active(order):
            return signed
        if behavior not in {
            AuthorityBehavior.SIGN_INVALID.value,
            AuthorityBehavior.STALE_EPOCH.value,
            AuthorityBehavior.CORRUPT_VOTE.value,
        }:
            return signed

        self._emit_action(
            "byzantine_action_attempted", order, behavior, "vote_mutation_requested"
        )
        mutated, reason = self._mutated_vote(order, signed)
        self._remember_action(order, behavior, reason)
        self._emit_action(
            "byzantine_action_accepted", order, behavior, reason,
            epoch=mutated.authority_vote.epoch,
            weight_units=mutated.authority_vote.weight_units,
        )
        return mutated
