"""Four-pillar Quorum-Aware Epidemic (QAE) policy adapter for DTN bundles."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from meshpay.dtn.bundle import Bundle

QUORUM_POLICIES = (
    "off",
    "deadline_only",
    "unauth_vaccine",
    "merge",
    "merge_prune",
    "full",
)

CertificateVerifier = Callable[[str, int, Dict[str, Any]], bool]


@dataclass(frozen=True)
class BundleMeta:
    """Extracted quorum metadata for one DTN bundle."""

    kind: str
    order_id: str
    epoch: int
    requester: str
    created_at: float
    authority: str | None = None
    weight_units: int = 0
    total_weight_units: int = 0
    signature: str | None = None
    votes: tuple[Dict[str, Any], ...] = ()

    @property
    def key(self) -> Tuple[str, int]:
        return (self.order_id, self.epoch)


def _extract_single_payload(payload: Any, bundle: Bundle) -> Optional[BundleMeta]:
    if not isinstance(payload, dict):
        return None
    kind = payload.get("type")
    data = payload.get("data")
    if not isinstance(data, dict):
        return None

    order_id = data.get("order_id") or data.get("i")
    if not order_id:
        return None
    order_id = str(order_id).replace("-", "")

    if kind == "transfer_order":
        epoch = int(data.get("epoch", data.get("e", 0)))
        requester = str(data.get("sender") or data.get("s") or bundle.src).split("/", 1)[0]
        created_at = float(data.get("timestamp") or data.get("t") or bundle.created_at)
        return BundleMeta(
            kind="transfer_order",
            order_id=order_id,
            epoch=epoch,
            requester=requester,
            created_at=created_at,
        )

    if kind == "signed_transfer_order":
        vote = data.get("authority_vote") if "authority_vote" in data else data.get("v")
        if not isinstance(vote, dict):
            return None
        authority = vote.get("authority") or vote.get("a")
        signature = vote.get("signature") or vote.get("g")
        if not authority or not signature:
            return None
        epoch = int(vote.get("epoch", vote.get("e", 0)))
        weight_units = int(vote.get("weight_units", vote.get("w", 1)))
        total_weight_units = int(vote.get("total_weight_units", vote.get("n", 0)))
        created_at = float(data.get("timestamp") or data.get("t") or bundle.created_at)
        # Signed approvals travel back to the requester (bundle.dst).
        requester = str(bundle.dst).split("/", 1)[0]
        return BundleMeta(
            kind="signed_transfer_order",
            order_id=order_id,
            epoch=epoch,
            requester=requester,
            created_at=created_at,
            authority=str(authority),
            weight_units=max(0, weight_units),
            total_weight_units=max(0, total_weight_units),
            signature=str(signature),
        )

    if kind == "confirmation_order":
        epoch = int(data.get("quorum_epoch", data.get("h", data.get("e", 0))))
        total_weight_units = int(data.get("total_weight_units", data.get("n", 0)))
        requester = str(data.get("sender") or data.get("s") or bundle.src).split("/", 1)[0]
        created_at = float(data.get("timestamp") or data.get("t") or bundle.created_at)
        raw_votes = (
            data.get("authority_votes")
            if "authority_votes" in data
            else (data.get("x") if "x" in data else data.get("v"))
        )
        votes = tuple(v for v in raw_votes if isinstance(v, dict)) if isinstance(raw_votes, list) else ()
        return BundleMeta(
            kind="confirmation_order",
            order_id=order_id,
            epoch=epoch,
            requester=requester,
            created_at=created_at,
            total_weight_units=max(0, total_weight_units),
            votes=votes,
        )

    return None


def extract_meta(bundle: Bundle) -> Optional[BundleMeta]:
    """Extract MeshPay quorum metadata from a bundle, or None if unavailable."""
    try:
        payload = bundle.payload
        if not isinstance(payload, dict):
            return None
        if payload.get("type") == "payload_batch":
            data = payload.get("data")
            items = data.get("items") if isinstance(data, dict) else None
            if not isinstance(items, list) or not items:
                return None
            # Prefer certificate > request > approval when summarizing a batch.
            rank_order = {"confirmation_order": 0, "transfer_order": 1, "signed_transfer_order": 2}
            extracted = [_extract_single_payload(item, bundle) for item in items]
            valid = [m for m in extracted if m is not None]
            if not valid:
                return None
            valid.sort(key=lambda m: rank_order.get(m.kind, 3))
            return valid[0]
        return _extract_single_payload(payload, bundle)
    except (TypeError, ValueError, KeyError):
        return None


def verify_confirmation_certificate(
    bundle: Bundle,
    verifier: Optional[CertificateVerifier] = None,
) -> bool:
    """Verify that a confirmation_order carries valid distinct quorum weight (>2/3)."""
    meta = extract_meta(bundle)
    if meta is None or meta.kind != "confirmation_order":
        return False
    if meta.total_weight_units <= 0 or not meta.votes:
        return False

    seen_authorities: set[str] = set()
    distinct_weight = 0
    for vote in meta.votes:
        authority = vote.get("authority") or vote.get("a")
        signature = vote.get("signature") or vote.get("g")
        if not authority or not signature or not isinstance(signature, str) or not signature.strip():
            return False
        authority_str = str(authority)
        if authority_str in seen_authorities:
            return False
        try:
            vote_epoch = int(vote.get("epoch", vote.get("e", -1)))
            weight_units = int(vote.get("weight_units", vote.get("w", 0)))
            vote_total = int(vote.get("total_weight_units", vote.get("n", meta.total_weight_units)))
        except (TypeError, ValueError):
            return False
        if vote_epoch != meta.epoch or weight_units <= 0 or vote_total != meta.total_weight_units:
            return False
        if verifier is not None and not verifier(meta.order_id, meta.epoch, vote):
            return False
        seen_authorities.add(authority_str)
        distinct_weight += weight_units

    return 3 * distinct_weight > 2 * meta.total_weight_units


@dataclass
class QuorumStateSlot:
    """One logical buffer slot merging request + distinct approvals for (order_id, epoch)."""

    order_id: str
    epoch: int
    requester: str
    created_at: float
    total_weight_units: int = 0
    request_bundle: Optional[Bundle] = None
    approvals: Dict[str, Bundle] = field(default_factory=dict)
    weights: Dict[str, int] = field(default_factory=dict)

    def merge(self, bundle: Bundle, meta: BundleMeta) -> bool:
        """Merge a request or approval into this slot. Returns True if state grew."""
        self.created_at = min(self.created_at, meta.created_at)
        if meta.total_weight_units > 0 and self.total_weight_units == 0:
            self.total_weight_units = meta.total_weight_units
        if meta.kind == "transfer_order":
            if self.request_bundle is None:
                self.request_bundle = bundle
                return True
            return False
        if meta.kind == "signed_transfer_order" and meta.authority:
            if meta.authority not in self.approvals:
                self.approvals[meta.authority] = bundle
                self.weights[meta.authority] = meta.weight_units
                return True
            return False
        return False

    def bundle_ids(self) -> Set[str]:
        ids: Set[str] = set()
        if self.request_bundle is not None:
            ids.add(self.request_bundle.bundle_id)
        for b in self.approvals.values():
            ids.add(b.bundle_id)
        return ids

    def all_bundles(self) -> List[Bundle]:
        out: List[Bundle] = []
        if self.request_bundle is not None:
            out.append(self.request_bundle)
        out.extend(self.approvals.values())
        return out

    def signed_weight(self) -> int:
        return sum(self.weights.values())

    def missing_weight(self, peer_ids: Set[str]) -> int:
        return sum(
            w for auth, w in self.weights.items()
            if self.approvals[auth].bundle_id not in peer_ids
        )

    def remaining_quorum_gap(self) -> int:
        if self.total_weight_units <= 0:
            return max(0, 6 - len(self.approvals))
        threshold = (2 * self.total_weight_units) // 3 + 1
        return max(0, threshold - self.signed_weight())


class QuorumPolicy:
    """QAE policy engine for merging, authenticated pruning, eviction, and forwarding."""

    def __init__(
        self,
        policy: str = "off",
        deadline_s: float = 60.0,
        node: str = "",
        certificate_verifier: Optional[CertificateVerifier] = None,
    ) -> None:
        if policy not in QUORUM_POLICIES:
            raise ValueError(f"unsupported quorum policy: {policy}")
        self.policy = policy
        self.deadline_s = max(1.0, float(deadline_s))
        self.node = node
        self.certificate_verifier = certificate_verifier

    @property
    def uses_merge(self) -> bool:
        return self.policy in {"merge", "merge_prune", "full"}

    @property
    def uses_auth_prune(self) -> bool:
        return self.policy in {"merge_prune", "full"}

    @property
    def uses_fair_evict(self) -> bool:
        return self.policy == "full"

    def rank_for_peer(
        self,
        candidates: List[Bundle],
        peer_ids: Set[str],
        peer_node: str,
        *,
        now: Optional[float] = None,
        limit: Optional[int] = None,
        states_by_key: Optional[Dict[Tuple[str, int], QuorumStateSlot]] = None,
    ) -> List[Bundle]:
        """Rank candidate bundles for transmission to peer_node."""
        if self.policy == "off":
            ordered = sorted(
                candidates,
                key=lambda b: (b.dst != peer_node, b.created_at),
            )
            return ordered[:limit] if limit is not None else ordered

        current = time.time() if now is None else now
        states = states_by_key or {}

        def _key(bundle: Bundle) -> tuple:
            direct_rank = 0 if bundle.dst == peer_node else 1
            meta = extract_meta(bundle)
            if meta is None:
                return (direct_rank, 2, 0, 0, 0.0, bundle.created_at, bundle.bundle_id)

            deadline_at = meta.created_at + self.deadline_s
            slack = deadline_at - current
            expired_deadline = 0 if slack >= 0.0 else 1

            if self.policy in {"deadline_only", "unauth_vaccine"}:
                return (direct_rank, expired_deadline, 0, 0, slack, bundle.created_at, bundle.bundle_id)

            # QAE-Merge / Merge+Prune / Full ranking:
            # Tier 0: direct delivery to peer_node
            # Tier 1: verified certificates or live fresh transfer_orders
            # Tier 2: live signed_transfer_orders by (-missing_weight, -weight_units, slack)
            # Tier 3: expired/tail
            if direct_rank == 0:
                tier = 0
                primary = 0
                secondary = 0
            elif meta.kind == "confirmation_order" or (meta.kind == "transfer_order" and expired_deadline == 0):
                tier = 1
                primary = 0 if meta.kind == "confirmation_order" else 1
                secondary = 0
            elif meta.kind == "signed_transfer_order" and expired_deadline == 0:
                tier = 2
                slot = states.get(meta.key)
                miss_w = slot.missing_weight(peer_ids) if slot is not None else meta.weight_units
                primary = -miss_w
                secondary = -meta.weight_units
            else:
                tier = 3
                primary = expired_deadline
                secondary = 0

            return (tier, primary, secondary, slack, bundle.created_at, bundle.bundle_id)

        ordered = sorted(candidates, key=_key)
        return ordered[:limit] if limit is not None else ordered

    def select_victim_slot(
        self,
        states_by_key: Dict[Tuple[str, int], QuorumStateSlot],
        incoming_meta: Optional[BundleMeta],
        max_bundles: int,
        *,
        now: Optional[float] = None,
    ) -> Tuple[Optional[Tuple[str, int]], bool]:
        """Select lowest-value slot key to evict under QAE-Evict, and whether to admit incoming.

        Returns (victim_key, admit_incoming).
        """
        if not states_by_key:
            return None, True

        current = time.time() if now is None else now
        if not self.uses_fair_evict:
            # FIFO by slot creation time for merge / merge_prune.
            victim_key = min(
                states_by_key,
                key=lambda k: (states_by_key[k].created_at, k),
            )
            return victim_key, True

        # Count slots per requester for fair-share quota.
        counts: Dict[str, int] = {}
        for slot in states_by_key.values():
            counts[slot.requester] = counts.get(slot.requester, 0) + 1
        active_requesters = max(1, len(counts))
        quota = max(1, math.ceil(max(1, max_bundles) / active_requesters))

        def _retention_rank(
            requester: str,
            created_at: float,
            remaining_gap: int,
            key_tie: Tuple[str, int],
        ) -> tuple:
            is_local = 1 if (self.node and requester == self.node) else 0
            within_quota = 1 if counts.get(requester, 0) <= quota else 0
            slack = (created_at + self.deadline_s) - current
            is_live = 1 if slack >= 0.0 else 0
            # Higher retention tuple = MORE valuable to keep.
            return (is_local, within_quota, is_live, -remaining_gap, -slack, created_at, key_tie)

        victim_key = min(
            states_by_key,
            key=lambda k: _retention_rank(
                states_by_key[k].requester,
                states_by_key[k].created_at,
                states_by_key[k].remaining_quorum_gap(),
                k,
            ),
        )
        victim_slot = states_by_key[victim_key]
        victim_rank = _retention_rank(
            victim_slot.requester,
            victim_slot.created_at,
            victim_slot.remaining_quorum_gap(),
            victim_key,
        )

        if incoming_meta is not None:
            inc_req = incoming_meta.requester
            inc_count = counts.get(inc_req, 0) + 1
            inc_within = 1 if inc_count <= quota else 0
            inc_local = 1 if (self.node and inc_req == self.node) else 0
            inc_slack = (incoming_meta.created_at + self.deadline_s) - current
            inc_live = 1 if inc_slack >= 0.0 else 0
            victim_within = victim_rank[1]
            victim_live = victim_rank[2]
            # Reject only expired incoming bundles (vs live victim) or
            # over-quota non-local flooders (vs under-quota victim).
            # Never reject a live, under-quota honest request just because
            # it has 0 signatures so far.
            if (not inc_live and victim_live) or (not inc_local and not inc_within and victim_within):
                return None, False

        return victim_key, True
