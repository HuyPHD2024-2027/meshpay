# `scripts/` — Calibration & Figure Generation Utilities

Standalone scripts for Wi-Fi 6 airtime calibration and publication plotting from measured `results/` outputs.

## Key Scripts

Run `python3 scripts/plot_campaign_t_networking.py` from the repository root to regenerate the five [Campaign T networking figures](../figures/campaign_t/networking/) and their per-seed values from the verified CSV and compressed payment traces.

* **[`calibrate_wifi6_exchange.py`](calibrate_wifi6_exchange.py)**: Measures live compact-JSON wire byte exactness (`0 B` error) and exchange durations in both rootless `--mode loopback` and privileged `--mode mininet` (2-node contention-free and 3-node contending 802.11ax runs), compares against [`../analysis/wifi6_airtime.py`](../analysis/wifi6_airtime.py), and optionally updates Slide 9's LaTeX calibration table (`--update-slides`).
* **[`plot_btvn_liveness_line_figures.py`](plot_btvn_liveness_line_figures.py)**: Exports PDF, 300-DPI PNG, and summary CSV tables from completed `results/btvn_suite/` runs:
  * `L1a_mobility_uniform_survival` / `L1b_mobility_mixed_survival`: Uncertified order survival over $t \in [0, 120]\text{ s}$ across uniform and heterogeneous speeds.
  * `L2a_capacity_storage_and_bandwidth` / `L2b_load_mobility_ceiling`: Buffer eviction vs. contact-bandwidth queueing delay and offered-load ceilings.
  * `L3_byzantine_relays_and_authorities` / `L3b_byzantine_authorities_and_joint`: Random vs. top-centrality relay targeting, authority $W_e/3$ cutoff, and joint attacks.
  * `L4_three_condition_interaction`: Progressive compounding of mobility, finite capacity, and Byzantine relays.
  * `L5_node_scalability`: Spatial node density and authority committee scaling (`4`–`16` authorities).
  * `L6_quorum_weight_accumulation`: Mean collected authority weight trajectory vs. the $75\%$ quorum threshold.

