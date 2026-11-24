"""Analytical IEEE 802.11ax (Wi-Fi 6) MAC/PHY airtime and contention model.

Matches the unified MeshPay DTN wire framing (``dtn.router._encode_message``)
with exact IEEE 802.11ax HE-SU symbol timing, EDCA contention (DIFS, slotted
backoff, SIFS, BlockAck), and Bianchi collision probability scaling.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import time
from typing import Dict, Tuple
from uuid import UUID

from dtn.bundle import Bundle
from dtn.router import _encode_message
from meshpay.types.transaction import (
    AuthorityVote,
    ConfirmationOrder,
    SignedTransferOrder,
    TransferOrder,
)

# 802.11ax HE-SU data subcarriers by channel width (MHz).
HE_DATA_SUBCARRIERS: Dict[int, int] = {
    20: 234,
    40: 468,
    80: 980,
    160: 1960,
}

# 802.11ax MCS 0..11 -> (coded bits per subcarrier, FEC coding rate).
HE_MCS_TABLE: Dict[int, Tuple[int, float]] = {
    0: (1, 1.0 / 2.0),
    1: (2, 1.0 / 2.0),
    2: (2, 3.0 / 4.0),
    3: (4, 1.0 / 2.0),
    4: (4, 3.0 / 4.0),
    5: (6, 2.0 / 3.0),
    6: (6, 3.0 / 4.0),
    7: (6, 5.0 / 6.0),
    8: (8, 3.0 / 4.0),
    9: (8, 5.0 / 6.0),
    10: (10, 3.0 / 4.0),
    11: (10, 5.0 / 6.0),
}


@dataclass(frozen=True)
class WiFi6Params:
    """IEEE 802.11ax HE-SU PHY/MAC parameter set."""

    band: str = "5ghz"
    bw_mhz: int = 20
    mcs: int = 7
    nss: int = 1
    gi_us: float = 0.8
    slot_us: float = 9.0
    cw_min: int = 15
    cw_max: int = 1023
    retry_limit: int = 7
    mss_bytes: int = 1448
    ccmp: bool = False
    rts_cts: bool = False
    pe_us: float = 8.0
    block_ack_us: float = 32.0

    def __post_init__(self) -> None:
        if self.band not in {"2.4ghz", "5ghz", "6ghz"}:
            raise ValueError(f"unsupported Wi-Fi 6 band: {self.band!r}")
        if self.bw_mhz not in HE_DATA_SUBCARRIERS:
            raise ValueError(f"unsupported channel bandwidth: {self.bw_mhz}")
        if self.mcs not in HE_MCS_TABLE:
            raise ValueError(f"unsupported HE MCS: {self.mcs}")
        if self.nss < 1:
            raise ValueError("nss must be >= 1")
        if self.gi_us not in {0.8, 1.6, 3.2}:
            raise ValueError(f"unsupported guard interval: {self.gi_us}")

    @property
    def sifs_us(self) -> float:
        return 10.0 if self.band == "2.4ghz" else 16.0

    @property
    def difs_us(self) -> float:
        return self.sifs_us + 2.0 * self.slot_us

    @property
    def symbol_us(self) -> float:
        return 12.8 + self.gi_us

    @property
    def phy_preamble_us(self) -> float:
        # L-STF(8)+L-LTF(8)+L-SIG(4)+RL-SIG(4)+HE-SIG-A(8)+HE-STF(4)+N_ltf*HE-LTF(8)
        n_ltf = 1 if self.nss == 1 else (2 if self.nss == 2 else 4)
        return 36.0 + 8.0 * n_ltf

    @property
    def seg_overhead_bytes(self) -> int:
        # 32 B TCP + 20 B IPv4 + 8 B LLC/SNAP + 30 B QoS MAC+FCS + 4 B A-MPDU delim (+16 B CCMP)
        return 94 + (16 if self.ccmp else 0)

    @property
    def ndbps(self) -> int:
        return he_su_ndbps(self.bw_mhz, self.mcs, self.nss)

    @property
    def phy_rate_mbps(self) -> float:
        return self.ndbps / self.symbol_us

    @property
    def fixed_txop_overhead_us(self) -> float:
        """Zero-contention fixed MAC + HE-SU PHY overhead per TXOP."""
        bo_us = 0.5 * self.cw_min * self.slot_us
        return (
            self.difs_us
            + bo_us
            + self.phy_preamble_us
            + self.pe_us
            + self.sifs_us
            + self.block_ack_us
        )


def he_su_ndbps(bw_mhz: int, mcs: int, nss: int = 1) -> int:
    """Return data bits per 802.11ax HE-SU OFDM symbol."""
    if bw_mhz not in HE_DATA_SUBCARRIERS:
        raise ValueError(f"unsupported channel bandwidth: {bw_mhz}")
    if mcs not in HE_MCS_TABLE:
        raise ValueError(f"unsupported HE MCS: {mcs}")
    n_sd = HE_DATA_SUBCARRIERS[bw_mhz]
    n_bpscs, rate = HE_MCS_TABLE[mcs]
    value = n_sd * n_bpscs * rate * nss
    if abs(value - round(value)) > 1e-9:
        raise ValueError(f"non-integer N_dbps for bw={bw_mhz}, mcs={mcs}, nss={nss}")
    return int(round(value))


def he_su_phy_rate_mbps(bw_mhz: int, mcs: int, nss: int = 1, gi_us: float = 0.8) -> float:
    """Return raw PHY bitrate in Mb/s for 802.11ax HE-SU."""
    return he_su_ndbps(bw_mhz, mcs, nss) / (12.8 + gi_us)


def psdu_breakdown(payload_bytes: int, params: WiFi6Params) -> Tuple[int, int, int]:
    """Return (mpdu_segments, psdu_bytes, ofdm_symbols) for *payload_bytes*."""
    if payload_bytes < 0:
        raise ValueError("payload_bytes must be >= 0")
    segments = 1 if payload_bytes == 0 else math.ceil(payload_bytes / params.mss_bytes)
    psdu_bytes = payload_bytes + segments * params.seg_overhead_bytes
    symbols = math.ceil((16 + 8 * psdu_bytes + 6) / params.ndbps)
    return segments, psdu_bytes, symbols


def data_frame_airtime_us(payload_bytes: int, params: WiFi6Params) -> float:
    """Compute HE-SU PPDU airtime (preamble + OFDM symbols + PE) in microseconds."""
    _, _, symbols = psdu_breakdown(payload_bytes, params)
    return params.phy_preamble_us + params.symbol_us * symbols + params.pe_us


def bianchi_collision_prob(
    n_contenders: int,
    cw_min: int = 15,
    cw_max: int = 1023,
) -> Tuple[float, float]:
    """Solve Bianchi's saturated 802.11 DCF fixed point for (tau, p_collision)."""
    if n_contenders <= 1:
        return 0.0, 0.0

    w = cw_min + 1
    m = max(0, int(round(math.log2((cw_max + 1) / w))))

    def tau_of(p: float) -> float:
        if abs(2.0 * p - 1.0) < 1e-12:
            return 2.0 / (w + 1.0 + 0.5 * m * w)
        num = 2.0 * (1.0 - 2.0 * p)
        den = (1.0 - 2.0 * p) * (w + 1.0) + p * w * (1.0 - (2.0 * p) ** m)
        return num / den

    def residual(p: float) -> float:
        tau = tau_of(p)
        return p - (1.0 - (1.0 - tau) ** (n_contenders - 1))

    lo, hi = 0.0, 0.999999
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if residual(mid) < 0.0:
            lo = mid
        else:
            hi = mid
    p_coll = 0.5 * (lo + hi)
    return tau_of(p_coll), p_coll


def txop_time_us(
    payload_bytes: int,
    params: WiFi6Params,
    p_coll: float = 0.0,
) -> float:
    """Expected 802.11ax TXOP duration in microseconds for *payload_bytes*.

    Includes DIFS, expected backoff (with exponential CW doubling under
    collision probability *p_coll*), optional RTS/CTS, HE-SU PPDU airtime,
    SIFS, and Compressed BlockAck.
    """
    if not 0.0 <= p_coll < 1.0:
        raise ValueError("p_coll must be in [0, 1)")

    t_data = data_frame_airtime_us(payload_bytes, params)
    # 24 Mbps legacy control frames: RTS (20 B -> 28 us), CTS (14 B -> 28 us)
    rts_cts_us = (28.0 + params.sifs_us + 28.0 + params.sifs_us) if params.rts_cts else 0.0
    t_success_body = rts_cts_us + t_data + params.sifs_us + params.block_ack_us

    if p_coll == 0.0:
        return params.difs_us + 0.5 * params.cw_min * params.slot_us + t_success_body

    t_coll_step = (28.0 if params.rts_cts else t_data) + params.difs_us
    m_max = params.retry_limit
    norm = 1.0 - p_coll ** (m_max + 1)

    cum_difs_bo = 0.0
    expected_us = 0.0
    for r in range(m_max + 1):
        cw_r = min((2 ** r) * (params.cw_min + 1) - 1, params.cw_max)
        cum_difs_bo += params.difs_us + 0.5 * cw_r * params.slot_us
        prob_r = (p_coll ** r) * (1.0 - p_coll) / norm
        expected_us += prob_r * (cum_difs_bo + r * t_coll_step + t_success_body)
    return expected_us


def exchange_time_us(
    sv_a_bytes: int,
    sv_b_batch_b_bytes: int,
    batch_a_bytes: int,
    ack_bytes: int,
    params: WiFi6Params,
    *,
    new_tcp: bool = False,
    n_tcp_acks: int = 0,
    p_coll: float = 0.0,
    cpu_overhead_us: float = 0.0,
) -> float:
    """Total expected bidirectional MeshPay DTN exchange time in microseconds.

    Defaults to ``n_tcp_acks=0`` (4 TXOPs: ``SV_A``, ``SV_B``, ``Batch_A``,
    ``exchange_ack``) because persistent TCP with ``TCP_NODELAY`` piggybacks
    TCP ACKs onto immediate application replies. Pass ``n_tcp_acks=2`` to
    model delayed/standalone TCP ACKs.
    """
    tcp_ctrl = (3 if new_tcp else 0) + max(0, n_tcp_acks)
    air_us = (
        tcp_ctrl * txop_time_us(0, params, p_coll=p_coll)
        + txop_time_us(sv_a_bytes, params, p_coll=p_coll)
        + txop_time_us(sv_b_batch_b_bytes, params, p_coll=p_coll)
        + txop_time_us(batch_a_bytes, params, p_coll=p_coll)
        + txop_time_us(ack_bytes, params, p_coll=p_coll)
    )
    return air_us + cpu_overhead_us


def serialized_exchange_time_us(
    sv_a_bytes: int,
    sv_b_batch_b_bytes: int,
    batch_a_bytes: int,
    ack_bytes: int,
    params: WiFi6Params,
    *,
    n_concurrent_clients: int = 2,
    new_tcp: bool = False,
    n_tcp_acks: int = 0,
    p_coll: float = 0.0,
    cpu_overhead_us: float = 0.0,
) -> float:
    """Expected bidirectional exchange time including shared-medium serialization wait.

    Uses ``n_tcp_acks=0`` by default for piggybacked persistent TCP sessions;
    pass ``n_tcp_acks=2`` when modeling standalone TCP ACKs.
    """
    base_air_us = exchange_time_us(
        sv_a_bytes,
        sv_b_batch_b_bytes,
        batch_a_bytes,
        ack_bytes,
        params,
        new_tcp=new_tcp,
        n_tcp_acks=n_tcp_acks,
        p_coll=p_coll,
        cpu_overhead_us=0.0,
    )
    deferral_wait_us = (max(1, n_concurrent_clients) - 1) * 0.5 * base_air_us
    return base_air_us + deferral_wait_us + cpu_overhead_us


def predict_summary_vector_bytes(
    k: int,
    node_name: str = "sta1",
    wire_encoding: str = "compact_json",
) -> int:
    """Exact wire byte count of ``DTNRouter._summary_message`` with *k* IDs."""
    msg = {
        "type": "summary",
        "node": node_name,
        "epoch": "0123456789abcdef0123456789abcdef",
        "ids": [f"{i:024x}" for i in range(k)],
        "store_count": k,
        "summary_complete": True,
        "routing": {},
    }
    return len(_encode_message(msg, wire_encoding=wire_encoding).encode("utf-8"))


def build_reference_messages(
    *,
    seed_hex: str = "ab" * 64,
    committee_digest: str = "cd" * 8,
    summary_k: int = 10,
    wire_encoding: str = "compact_json",
) -> dict:
    """Construct canonical MeshPay messages and exact encoded wire sizes."""
    t0 = 1794570000.123456
    # Use a fresh 10-digit.6-digit float for Bundle.created_at so live BundleStore
    # runs never prune the bundle as expired while keeping exact 17-char JSON size.
    live_created_at = float(f"{int(time.time())}.123456")

    oid_to = UUID("11111111-2222-4333-8444-555555555551")
    oid_sto = UUID("11111111-2222-4333-8444-555555555552")
    oid_co = UUID("11111111-2222-4333-8444-555555555553")

    transfer = TransferOrder(
        order_id=oid_to,
        sender="sta1/u00001",
        recipient="sta3/u00001",
        amount=10,
        sequence_number=1,
        timestamp=t0,
        signature=seed_hex,
    )
    transfer_for_sto = TransferOrder(
        order_id=oid_sto,
        sender="sta1/u00001",
        recipient="sta3/u00001",
        amount=10,
        sequence_number=1,
        timestamp=t0,
        signature=seed_hex,
    )
    transfer_for_co = TransferOrder(
        order_id=oid_co,
        sender="sta1/u00001",
        recipient="sta3/u00001",
        amount=10,
        sequence_number=1,
        timestamp=t0,
        signature=seed_hex,
    )
    vote = AuthorityVote(
        authority="auth1",
        signature=seed_hex,
        epoch=0,
        weight_units=1250,
        total_weight_units=10000,
        committee_digest=committee_digest,
    )
    signed = SignedTransferOrder(
        order_id=oid_sto,
        transfer_order=transfer_for_sto,
        authority_vote=vote,
        timestamp=t0,
    )
    votes6 = [
        AuthorityVote(
            authority=f"auth{i}",
            signature=seed_hex,
            epoch=0,
            weight_units=1250,
            total_weight_units=10000,
            committee_digest=committee_digest,
        )
        for i in range(1, 7)
    ]
    confirmation = ConfirmationOrder(
        order_id=oid_co,
        transfer_order=transfer_for_co,
        authority_votes=votes6,
        timestamp=t0,
        quorum_epoch=0,
        total_weight_units=10000,
        committee_digest=committee_digest,
    )

    def _make_bundle(src: str, dst: str, payload: dict) -> Bundle:
        raw = json.dumps(
            {"src": src, "dst": dst, "payload": payload, "created_at": live_created_at},
            sort_keys=True,
        ).encode("utf-8")
        return Bundle(
            bundle_id=hashlib.sha256(raw).hexdigest()[:24],
            src=src,
            dst=dst,
            payload=payload,
            created_at=live_created_at,
            ttl=120.0,
            hops=[src],
            size_bytes=len(json.dumps(payload).encode("utf-8")),
        )

    b_to = _make_bundle("sta1", "auth1", transfer.to_dtn_payload())
    b_sto = _make_bundle("auth1", "sta1", signed.to_dtn_payload())
    b_co = _make_bundle("sta1", "sta3", confirmation.to_dtn_payload())

    def wire_len(msg: dict) -> int:
        return len(_encode_message(msg, wire_encoding=wire_encoding).encode("utf-8"))

    sv_msg = {
        "type": "summary",
        "node": "sta1",
        "epoch": "0123456789abcdef0123456789abcdef",
        "ids": [f"{i:024x}" for i in range(summary_k)],
        "store_count": summary_k,
        "summary_complete": True,
        "routing": {},
    }
    sv_b_msg = {
        "type": "summary",
        "node": "sta2",
        "epoch": "fedcba9876543210fedcba9876543210",
        "ids": [f"{i:024x}" for i in range(summary_k)],
        "store_count": summary_k,
        "summary_complete": True,
        "routing": {},
    }
    empty_batch = {"type": "bundle_batch", "bundles": []}
    mixed_batch = {
        "type": "bundle_batch",
        "bundles": [b_to.to_dict(), b_sto.to_dict(), b_co.to_dict()],
        "ack_ids": [],
    }
    ack_msg = {"type": "exchange_ack", "ids": [b_to.bundle_id, b_sto.bundle_id, b_co.bundle_id]}

    return {
        "wire_encoding": wire_encoding,
        "summary_k": summary_k,
        "bundles": {
            "transfer_order": b_to,
            "signed_transfer_order": b_sto,
            "confirmation_order": b_co,
        },
        "wire_bytes": {
            "summary_vector": wire_len(sv_msg),
            "sv_b_plus_empty_batch": wire_len(sv_b_msg) + wire_len(empty_batch),
            "transfer_order": wire_len({"type": "bundle_batch", "bundles": [b_to.to_dict()]}),
            "signed_transfer_order": wire_len({"type": "bundle_batch", "bundles": [b_sto.to_dict()]}),
            "confirmation_order": wire_len({"type": "bundle_batch", "bundles": [b_co.to_dict()]}),
            "mixed_batch": wire_len(mixed_batch),
            "exchange_ack": wire_len(ack_msg),
        },
    }
