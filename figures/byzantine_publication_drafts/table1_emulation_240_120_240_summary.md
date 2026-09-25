# Comprehensive 240/120/240 Emulation Benchmark Results

## Scenario 1: Pivotal Authority Isolation (auth1 cut) + Byzantine Double Spend

| Routing Protocol | Confirmed TPS | Confirmation Rate (%) | Median Latency (s) | Tail Latency p95 (s) | Safety Violations |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Epidemic** | 5.78 | 57.8% | 10.92 s | 21.91 s | **0 (Holds)** |
| **Spray-and-Wait** | 5.45 | 54.5% | 12.44 s | 20.21 s | **0 (Holds)** |
| **PRoPHET** | 4.26 | 42.6% | 15.96 s | 25.18 s | **0 (Holds)** |

## Scenario 2: Targeted Load Sweep on auth1 (35%) vs auth4 (15%)

| Protocol | Target | Flood Rate (req/s) | Confirmed TPS | Confirmation Rate (%) | Median Latency (s) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| Epidemic | auth1 | 0 | 5.69 | 56.9% | 10.38 s |
| Epidemic | auth1 | 10 | 5.42 | 54.2% | 7.69 s |
| Epidemic | auth1 | 25 | 3.89 | 38.9% | 11.49 s |
| Epidemic | auth1 | 50 | 3.42 | 34.2% | 6.87 s |
| Epidemic | auth1 | 100 | 2.09 | 20.9% | 13.23 s |
| Epidemic | auth4 | 0 | 5.69 | 56.9% | 10.38 s |
| Epidemic | auth4 | 10 | 5.18 | 51.8% | 9.80 s |
| Epidemic | auth4 | 25 | 3.97 | 39.7% | 11.52 s |
| Epidemic | auth4 | 50 | 2.77 | 27.7% | 9.68 s |
| Epidemic | auth4 | 100 | 2.49 | 24.9% | 9.78 s |
| Spray-and-Wait | auth1 | 0 | 5.50 | 55.0% | 13.16 s |
| Spray-and-Wait | auth1 | 10 | 5.18 | 51.8% | 9.58 s |
| Spray-and-Wait | auth1 | 25 | 4.12 | 41.2% | 10.60 s |
| Spray-and-Wait | auth1 | 50 | 2.72 | 27.2% | 12.71 s |
| Spray-and-Wait | auth1 | 100 | 2.06 | 20.6% | 12.80 s |
| Spray-and-Wait | auth4 | 0 | 5.50 | 55.0% | 13.16 s |
| Spray-and-Wait | auth4 | 10 | 5.11 | 51.1% | 11.46 s |
| Spray-and-Wait | auth4 | 25 | 4.11 | 41.1% | 10.62 s |
| Spray-and-Wait | auth4 | 50 | 2.68 | 26.8% | 12.63 s |
| Spray-and-Wait | auth4 | 100 | 2.36 | 23.6% | 11.28 s |
| PRoPHET | auth1 | 0 | 4.86 | 48.6% | 14.92 s |
| PRoPHET | auth1 | 10 | 4.03 | 40.3% | 14.29 s |
| PRoPHET | auth1 | 25 | 3.22 | 32.2% | 16.05 s |
| PRoPHET | auth1 | 50 | 2.42 | 24.2% | 14.53 s |
| PRoPHET | auth1 | 100 | 1.84 | 18.4% | 15.82 s |
| PRoPHET | auth4 | 0 | 4.86 | 48.6% | 14.92 s |
| PRoPHET | auth4 | 10 | 4.31 | 43.1% | 13.80 s |
| PRoPHET | auth4 | 25 | 3.67 | 36.7% | 12.86 s |
| PRoPHET | auth4 | 50 | 2.52 | 25.2% | 14.14 s |
| PRoPHET | auth4 | 100 | 2.19 | 21.9% | 13.27 s |

## Scenario 3: Packet Loss on Honest Authorities (with Byzantine auth3 < 1/3)

| Protocol | Packet Loss (%) | Confirmed TPS | Confirmation Rate (%) | Median Latency (s) | Safety Violations |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Spray-and-Wait | 0% | 5.52 | 55.2% | 10.67 s | **0 (Holds)** |
| Spray-and-Wait | 25% | 4.67 | 46.7% | 12.07 s | **0 (Holds)** |
| Spray-and-Wait | 50% | 4.16 | 41.6% | 9.75 s | **0 (Holds)** |
| Spray-and-Wait | 75% | 3.05 | 30.5% | 12.70 s | **0 (Holds)** |
| Epidemic | 0% | 6.29 | 62.9% | 7.73 s | **0 (Holds)** |
| Epidemic | 25% | 4.67 | 46.7% | 12.17 s | **0 (Holds)** |
| Epidemic | 50% | 4.48 | 44.8% | 10.60 s | **0 (Holds)** |
| Epidemic | 75% | 3.67 | 36.7% | 9.53 s | **0 (Holds)** |
| PRoPHET | 0% | 4.00 | 40.0% | 15.39 s | **0 (Holds)** |
| PRoPHET | 25% | 3.39 | 33.9% | 17.97 s | **0 (Holds)** |
| PRoPHET | 50% | 3.56 | 35.6% | 7.72 s | **0 (Holds)** |
| PRoPHET | 75% | 2.96 | 29.6% | 18.68 s | **0 (Holds)** |