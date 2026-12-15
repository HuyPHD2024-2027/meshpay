"""Historical v1 Wi-Fi 6 byte/service references and shared PHY parameters.

Matches the unified MeshPay DTN wire framing (``meshpay.dtn.router._encode_message``)
with declared HE-SU symbol and mean-backoff assumptions. Historical payload
references retain their unpadded 94-byte overhead for reproducibility. Use
meshpay.analysis.radio.audited for current padded PSDUs, separate RF/service
quantities, response/timeout handling and saturated slot-duration references.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import time
from typing import Dict, Tuple
from uuid import UUID

from meshpay.dtn.bundle import Bundle
from meshpay.dtn.router import _encode_message
from meshpay.payments.types.transaction import (
    AuthorityVote,
    ConfirmationOrder,
    SignedTransferOrder,
    TransferOrder,
)

# 802.11ax HE-SU data subcarriers by channel width (MHz).
from meshpay.models.radio.phy import (
    HE_DATA_SUBCARRIERS, HE_MCS_TABLE, WiFi6Params, he_su_ndbps, he_su_phy_rate_mbps, bianchi_collision_prob,
)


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





from meshpay.analysis.payments.wire import predict_summary_vector_bytes, build_reference_messages
