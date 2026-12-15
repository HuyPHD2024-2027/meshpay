"""Shared HE-SU parameters; timing approximations are documented per model."""
from __future__ import annotations
import math
from dataclasses import dataclass
from typing import Dict, Tuple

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
