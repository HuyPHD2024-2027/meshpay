"""Quorum-Aware Epidemic (QAE) policy adapter for DTN bundles."""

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

    def _schedule(self, candidates, peer_ids, peer, states, now, limit, byte_limit):
        """Reserve feasible completions, then share transit service in rounds."""
        selected = []
        remaining = math.inf if byte_limit is None else byte_limit
        count = len(candidates) if limit is None else limit
        groups, direct, fresh, certs, late = {}, [], [], [], []
        deadlines = {}

        def fits(items):
            return (len(selected) + len(items) <= count and
                    sum(max(1, b.size_bytes) + 512 for b in items) <= remaining)

        def schedule(items):
            nonlocal remaining
            if not fits(items):
                return False
            remaining -= sum(max(1, b.size_bytes) + 512 for b in items)
            selected.extend(items)
            return True

        for b in candidates:
            m = extract_meta(b)
            if m is None:
                (direct if b.dst == peer else fresh).append((b.created_at, b.bundle_id, b))
                continue
            deadline = min(m.created_at + self.deadline_s, b.created_at + b.ttl)
            item = (deadline, b.bundle_id, b)
            if m.kind == "confirmation_order":
                certs.append((0, b.bundle_id, b))
            elif deadline < now:
                late.append(item)
            elif m.kind == "signed_transfer_order":
                groups.setdefault(m.key, []).append((m, b))
                deadlines[m.key] = min(deadline, deadlines.get(m.key, deadline))
            else:
                (direct if b.dst == peer else fresh).append(item)

        prefixes = []
        transit = {}
        for key, items in groups.items():
            items.sort(key=lambda pair: (-pair[0].weight_units, pair[0].authority, pair[1].bundle_id))
            if items[0][1].dst != peer:
                transit[key] = items
                continue
            direct.extend((deadlines[key], b.bundle_id, b) for m,b in items)
            slot = states.get(key)
            if not slot or slot.total_weight_units <= 0:
                continue
            gap = (2 * slot.total_weight_units) // 3 + 1
            seen = {a for a,b in slot.approvals.items() if b.bundle_id in peer_ids and not b.expired(now)}
            gap -= sum(slot.weights[a] for a in seen)
            if gap <= 0:
                continue
            prefix = []
            for m,b in items:
                if m.authority in seen or m.total_weight_units != slot.total_weight_units:
                    continue
                seen.add(m.authority)
                prefix.append(b)
                gap -= m.weight_units
                if gap <= 0:
                    prefixes.append((deadlines[key], len(prefix), key, prefix))
                    break

        for _, _, _, prefix in sorted(prefixes):
            schedule(prefix)
        reserved = {b.bundle_id for b in selected}
        for queue in (direct, certs, fresh):
            for _, bid, b in sorted(queue):
                if bid not in reserved:
                    schedule([b])
        while transit and len(selected) < count:
            order = sorted(transit, key=lambda k: (deadlines[k],
                           -sum(m.weight_units for m,b in transit[k]), k))
            for key in order:
                items = transit[key]
                while items:
                    _, b = items.pop(0)
                    if schedule([b]):
                        break
                if not items:
                    del transit[key]
                if len(selected) == count:
                    break
        for _, _, b in sorted(late):
            schedule([b])
        return selected

    def rank_for_peer(
        self,
        candidates: List[Bundle],
        peer_ids: Set[str],
        peer_node: str,
        *,
        now: Optional[float] = None,
        limit: Optional[int] = None,
        byte_limit: Optional[int] = None,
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
        if self.policy == "full":
            return self._schedule(candidates, peer_ids, peer_node, states, current, limit, byte_limit)

        def _key(bundle: Bundle) -> tuple:
            direct_rank = 0 if bundle.dst == peer_node else 1
            meta = extract_meta(bundle)
            if meta is None:
                return (direct_rank, 2, 0, 0, 0.0, bundle.created_at, bundle.bundle_id)

            deadline_at = meta.created_at + self.deadline_s
            slack = min(deadline_at, bundle.created_at + bundle.ttl) - current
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

        # Rank the prospective population together, including the arrival.
        entries = {k: (s.requester, s.created_at, s.remaining_quorum_gap())
                   for k, s in states_by_key.items()}
        if incoming_meta is not None and incoming_meta.kind != "confirmation_order":
            m = incoming_meta
            q = (2*m.total_weight_units)//3 + 1 if m.total_weight_units else 6
            entries[m.key] = (m.requester, m.created_at, max(0, q - m.weight_units))
        counts = {}
        for requester, _, _ in entries.values():
            counts[requester] = counts.get(requester, 0) + 1
        quota = math.ceil((max_bundles or len(entries)) / len(counts))

        def retention(key):
            requester, start, gap = entries[key]
            return (requester == self.node, start + self.deadline_s >= current,
                    counts[requester] <= quota, -gap, -start)

        victim = min(sorted(entries, reverse=True), key=retention)
        return (victim, True) if victim in states_by_key else (None, False)
