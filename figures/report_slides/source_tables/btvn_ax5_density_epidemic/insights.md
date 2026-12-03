# Epidemic emulation results

At 32 nodes and 2 payments/s, 100, 43 and 35 of 120 payments certified by 60 s with 8, 16 and 24 authorities respectively. Increasing committee size at fixed density also reduces the number of clients. At 8 authorities and 5 payments/s, increasing clients from 16 to 40 reduced timely certificates from 200 to 37 of 300. The 48-node run had 2,595 interference drops and 6,154 composite MAC drops. Its 267,782 DTN discard events include duplicate and superseded copies. These counters use different units. Hidden-terminal overlaps count overlapping transmissions and retries count repeated attempts.

Each configuration uses seed 20. Deadlines are relative to payment creation. See effective_configurations.json for every recorded parameter and run_metrics.csv for exact counts. net_packets_total sums interface RX and TX.
