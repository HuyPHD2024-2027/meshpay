# `analysis/` — Analytical Models

Mathematical models used to validate and calibrate MeshPay Mininet-WiFi emulation behavior.

## Key Modules

* **[`wifi6_airtime.py`](wifi6_airtime.py)**: Exact IEEE 802.11ax HE-SU MAC/PHY airtime and Bianchi DCF contention formulation:
  * `WiFi6Params`, `HE_DATA_SUBCARRIERS`, `HE_MCS_TABLE`, `he_su_ndbps`, `he_su_phy_rate_mbps`
  * `psdu_breakdown`, `data_frame_airtime_us`, `txop_time_us`, `bianchi_collision_prob`, `exchange_time_us`
  * `predict_summary_vector_bytes` and `build_reference_messages` (`TransferOrder`, `SignedTransferOrder`, `ConfirmationOrder`) for exact compact-JSON byte calibration against [`../scripts/calibrate_wifi6_exchange.py`](../scripts/calibrate_wifi6_exchange.py).

