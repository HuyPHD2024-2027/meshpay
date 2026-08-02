# Weighted Quorum Benchmark Comparison (Seed 21)

Configuration: 6 clients, 4 authorities, mesh medium, range 1000, 10 offered
payments/s, 40 seconds of traffic, and 10 seconds of drain. Packet loss and
targeted load used the same targets: `auth2`, `sta1`, and `sta5`.

## Overall Performance

| Scenario | Routing | Confirmation rate | Acceptance rate | Avg. time to quorum (s) | Network load (MB/s) | Avg. hops |
|---|---|---:|---:|---:|---:|---:|
| No attack | Epidemic | 79.00% | 36.00% | 12.33 | 1.775 | 2.33 |
| No attack | Spray-and-Wait | 69.50% | 51.00% | 8.14 | 1.474 | 2.51 |
| No attack | PRoPHET | 67.75% | 50.50% | 12.97 | 1.595 | 2.30 |
| 50% packet loss | Epidemic | 56.25% | 35.75% | 7.53 | 1.016 | 2.76 |
| 50% packet loss | Spray-and-Wait | 81.50% | 67.50% | 4.62 | 2.263 | 2.88 |
| 50% packet loss | PRoPHET | 74.00% | 45.25% | 6.49 | 1.657 | 2.52 |
| Targeted load, 50 TPS | Epidemic | 59.96% | 34.90% | 11.45 | 1.718 | 2.51 |
| Targeted load, 50 TPS | Spray-and-Wait | 66.46% | 53.25% | 16.50 | 1.443 | 2.31 |
| Targeted load, 50 TPS | PRoPHET | 77.21% | 49.51% | 10.47 | 2.331 | 2.44 |

Confirmation is quorum formation; acceptance additionally requires delivery of the
confirmation to the recipient. They must be interpreted separately.

## Attack Phase Results

| Scenario | Routing | Before confirmation | During confirmation | After confirmation | During TTQ (s) | After TTQ (s) |
|---|---|---:|---:|---:|---:|---:|
| 50% packet loss | Epidemic | 94.06% | 62.19% | 5.10% | 6.49 | 11.74 |
| 50% packet loss | Spray-and-Wait | 99.01% | 77.61% | 71.43% | 5.26 | 4.83 |
| 50% packet loss | PRoPHET | 94.06% | 78.61% | 43.88% | 5.94 | 9.42 |
| Targeted load, 50 TPS | Epidemic | 100.00% | 49.86% | 0.00% | 16.06 | n/a |
| Targeted load, 50 TPS | Spray-and-Wait | 100.00% | 58.38% | 0.00% | 16.38 | n/a |
| Targeted load, 50 TPS | PRoPHET | 100.00% | 71.68% | 66.67% | 13.42 | 10.23 |

The packet-loss attack was installed on three targets with six iptables rules,
and cleanup removed all six rules in every routing run. These are single-seed
results; repeat across several seeds before drawing comparative conclusions.

## Sources

- `/no_attack_seed_21/summary.json`
- `/packetloss_50_seed_21/summary.json`
- `/targeted_load_50_seed_21/summary.json`
