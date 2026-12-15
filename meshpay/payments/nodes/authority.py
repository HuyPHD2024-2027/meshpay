#!/usr/bin/env python3

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from mn_wifi.node import Station

from meshpay.payments.crypto import sign_payload, verify_signature
from meshpay.payments.quorum import authority_vote_signing_dict, has_weighted_quorum, verify_authority_vote
from meshpay.payments.weighted_quorum import WeightRegistry
from meshpay.payments.types.common import Address, NodeType, TransactionStatus
from meshpay.payments.types.state import AccountOffchainState, AuthorityState
from meshpay.payments.types.transaction import (
    ConfirmationOrder,
    SignedTransferOrder,
    TransferOrder,
    AuthorityVote,
)


class Authority(Station):
    """Offline MeshPay authority.

    The authority tracks account state using AccountOffchainState.

    No token support in the first clean version.
    Each account has one integer MeshPay balance.
    """

    def __init__(
        self,
        name: str,
        committee: List[str] | None = None,
        initial_balances: Dict[str, int] | None = None,
        ip: str = "10.0.0.1/24",
        port: int = 8000,
        weight_state_path: str | Path = "weighted_quorum_state.json",
        weight_epoch_size: int = 100,
        max_voting_power_share: float = 0.30,
        **params,
    ) -> None:
        super().__init__(name, ip=ip, **params)

        self.name = name
        self.committee = committee or []
        self.weight_registry = WeightRegistry(
            weight_state_path,
            self.committee,
            epoch_size=weight_epoch_size,
            max_power_share=max_voting_power_share,
        )
        snapshot = self.weight_registry.initialize()
        self._lock = threading.RLock()

        self.address = Address(
            node_id=name,
            ip_address=ip.split("/")[0],
            port=port,
            node_type=NodeType.AUTHORITY,
        )

        self.state = AuthorityState(
            name=name,
            address=self.address,
            shard_assignments=set(),
            accounts={},
            committee_members=set(self.committee),
            authority_signature=f"authority:{name}",
            last_sync_time=time.time(),
            stake=0,
            tx_count=0,
            current_weight=snapshot.weight_for(name),
        )

        for account_address, balance in (initial_balances or {}).items():
            self.register_account(account_address, balance)

        # Last decision per order supports auditable runtime telemetry without
        # changing the existing ``on_payment_object`` return contract.
        self.transfer_decisions: Dict[str, Dict[str, object]] = {}

    def _allow_transfer_response(self, order: TransferOrder) -> bool:
        """Extension hook after honest validation and before signing."""
        return True

    def _after_signed_transfer(
        self,
        order: TransferOrder,
        signed: SignedTransferOrder,
    ) -> Optional[SignedTransferOrder]:
        """Extension hook for explicit authority subclasses.

        Honest authorities return the verified vote unchanged. Byzantine vote
        mutation/withholding belongs in ``meshpay.payments.byzantine_nodes``.
        """
        return signed

    def _allow_conflicting_pending(
        self,
        order: TransferOrder,
        existing_order: TransferOrder,
    ) -> bool:
        """Return whether a valid same-account conflict may be signed."""
        return False

    def register_account(self, account_address: str, balance: int = 0) -> None:
        """Register or reset an account in the authority's off-chain state."""
        with self._lock:
            self.state.accounts[account_address] = AccountOffchainState(
                address=account_address,
                balance=balance,
                last_update=time.time(),
                pending_confirmation=None,
                confirmed_transfers={},
                sequence_number=0,
            )

    def handle_transfer(
        self,
        order: TransferOrder,
    ) -> Optional[SignedTransferOrder]:
        """Validate and sign a TransferOrder."""
        with self._lock:
            valid, reason = self._validate_transfer_reason(order)
            if not valid:
                self._record_transfer_decision(order, accepted=False, reason=reason)
                return None
            if not self._allow_transfer_response(order):
                self._record_transfer_decision(
                    order,
                    accepted=False,
                    reason="authority_response_withheld",
                )
                return None

            sender_account = self.state.accounts[order.sender]
            existing_pending = sender_account.pending_confirmation

            if existing_pending is not None:
                existing_order = existing_pending.transfer_order

                if str(existing_order.order_id) == str(order.order_id):
                    self._record_transfer_decision(
                        order,
                        accepted=True,
                        reason="duplicate_order_idempotent",
                    )
                    return existing_pending

                if not self._allow_conflicting_pending(order, existing_order):
                    self._record_transfer_decision(
                        order,
                        accepted=False,
                        reason="conflicting_pending_transfer",
                    )
                    return None

            self._refresh_weight_state()
            snapshot = self.weight_registry.current_snapshot()
            signature = sign_payload(
                self.name,
                authority_vote_signing_dict(
                    order,
                    self.name,
                    snapshot.epoch,
                    snapshot.weight_for(self.name),
                    snapshot.total_weight_units,
                    snapshot.committee_digest,
                ),
            )

            signed = SignedTransferOrder(
                order_id=order.order_id,
                transfer_order=order,
                authority_vote=AuthorityVote(
                    authority=self.name,
                    signature=signature,
                    epoch=snapshot.epoch,
                    weight_units=snapshot.weight_for(self.name),
                    total_weight_units=snapshot.total_weight_units,
                    committee_digest=snapshot.committee_digest,
                ),
                timestamp=time.time(),
            )

            sender_account.pending_confirmation = signed
            sender_account.last_update = time.time()

            self._record_transfer_decision(order, accepted=True, reason="signed")

            return self._after_signed_transfer(order, signed)

    def handle_confirmation(self, confirmation: ConfirmationOrder) -> bool:
        """Apply a confirmed transfer to authority account state."""
        with self._lock:
            order = confirmation.transfer_order
            order_id = str(order.order_id)

            if not self._validate_confirmation(confirmation):
                return False

            sender_account = self.state.accounts[order.sender]
            recipient_account = self._get_or_create_account(order.recipient)

            if order_id in sender_account.confirmed_transfers:
                return False

            sender_account.debit(order.amount)
            sender_account.set_sequence(order.sequence_number)
            sender_account.pending_confirmation = None
            sender_account.confirmed_transfers[order_id] = confirmation
            sender_account.last_update = time.time()

            recipient_account.credit(order.amount)

            confirmation.status = TransactionStatus.CONFIRMED
            self._refresh_weight_state()

            return True

    def on_payment_object(self, obj) -> List[object]:
        """Handle a decoded payment object.

        Returns payment objects that should be injected into DTN.
        """

        if isinstance(obj, TransferOrder):
            signed = self.handle_transfer(obj)
            return [signed] if signed else []

        if isinstance(obj, ConfirmationOrder):
            self.handle_confirmation(obj)
            return []

        return []

    def balance_of(self, account_address: str) -> int:
        account = self.state.accounts.get(account_address)

        if account is None:
            return 0

        return account.balance

    def _get_or_create_account(self, account_address: str) -> AccountOffchainState:
        account = self.state.accounts.get(account_address)

        if account is not None:
            return account

        self.register_account(account_address, balance=0)
        return self.state.accounts[account_address]

    def _record_transfer_decision(
        self,
        order: TransferOrder,
        *,
        accepted: bool,
        reason: str,
    ) -> None:
        self.transfer_decisions[str(order.order_id)] = {
            "accepted": bool(accepted),
            "reason": str(reason),
            "authority": self.name,
            "order_id": str(order.order_id),
            "sender": order.sender,
            "recipient": order.recipient,
            "sequence_number": order.sequence_number,
        }

    def transfer_decision_for(self, order_id: str) -> Dict[str, object] | None:
        with self._lock:
            decision = self.transfer_decisions.get(str(order_id))
            return dict(decision) if decision is not None else None

    def _validate_transfer_reason(self, order: TransferOrder) -> tuple[bool, str]:
        if order.amount <= 0:
            return False, "non_positive_amount"

        if order.sender == order.recipient:
            return False, "self_payment"

        if not verify_signature(order.sender, order.signing_dict(), order.signature):
            return False, "invalid_sender_signature"

        sender_account = self.state.accounts.get(order.sender)

        if sender_account is None:
            return False, "unknown_sender"

        if not sender_account.can_debit(order.amount):
            return False, "insufficient_balance"

        if order.sequence_number <= sender_account.sequence_number:
            return False, "stale_sequence"

        return True, "valid"

    def _validate_transfer(self, order: TransferOrder) -> bool:
        valid, _reason = self._validate_transfer_reason(order)
        return valid

    def _validate_confirmation(self, confirmation: ConfirmationOrder) -> bool:
        order = confirmation.transfer_order
        sender_account = self.state.accounts.get(order.sender)

        if sender_account is None:
            return False

        if not sender_account.can_debit(order.amount):
            return False

        if order.sequence_number <= sender_account.sequence_number:
            return False

        snapshot = self.weight_registry.snapshot_for_epoch(confirmation.quorum_epoch)
        if snapshot is None:
            return False
        if confirmation.quorum_epoch != self.weight_registry.current_snapshot().epoch:
            return False

        if (
            confirmation.total_weight_units != snapshot.total_weight_units
            or confirmation.committee_digest != snapshot.committee_digest
            or not confirmation.authority_votes
        ):
            return False

        for vote in confirmation.authority_votes:
            if not verify_authority_vote(order, vote, snapshot):
                return False

        return has_weighted_quorum(order, confirmation.authority_votes, snapshot)

    def _refresh_weight_state(self) -> None:
        tx_count, weight = self.weight_registry.authority_stats(self.name)
        self.state.tx_count = tx_count
        self.state.current_weight = weight
