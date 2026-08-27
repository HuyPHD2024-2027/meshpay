# Targeted Load Attack Emulation Analytical Summary

## Benchmark Configuration
- **Attack Type**: Sustained 50 TPS Targeted Load Flood
- **Duration**: 120 seconds ($t \in [240\text{s}, 360\text{s}]$)
- **Target Nodes**: `auth2`, `sta1`, `sta5`
- **Background Workload**: 10 TPS across non-target clients

## Key Findings & Performance Extraction

### Protocol: Epidemic
- **Pre-Attack Baseline ($t < 240\text{s}$)**: Background confirmation rate = **95.9%**, Median Latency = **2.25s** (P95: 4.78s).
- **Attack Window ($240\text{s} \le t \le 360\text{s}$)**: Background confirmation rate dropped to **61.8%** (a **34.1%** drop). Attack bundle confirmation rate was constrained to **6.7%**. Median Latency increased **4.3\times** to **9.62s**.
- **Post-Attack Recovery ($t > 360\text{s}$)**: Background confirmation rate recovered to **73.4%**, with unconfirmed backlog peaking at **6431 bundles**.

### Protocol: Spray-and-Wait
- **Pre-Attack Baseline ($t < 240\text{s}$)**: Background confirmation rate = **96.5%**, Median Latency = **2.06s** (P95: 4.90s).
- **Attack Window ($240\text{s} \le t \le 360\text{s}$)**: Background confirmation rate dropped to **55.3%** (a **41.3%** drop). Attack bundle confirmation rate was constrained to **3.6%**. Median Latency increased **5.3\times** to **10.90s**.
- **Post-Attack Recovery ($t > 360\text{s}$)**: Background confirmation rate recovered to **73.1%**, with unconfirmed backlog peaking at **6553 bundles**.

### Protocol: PRoPHET
- **Pre-Attack Baseline ($t < 240\text{s}$)**: Background confirmation rate = **95.0%**, Median Latency = **2.24s** (P95: 5.11s).
- **Attack Window ($240\text{s} \le t \le 360\text{s}$)**: Background confirmation rate dropped to **58.1%** (a **36.9%** drop). Attack bundle confirmation rate was constrained to **7.2%**. Median Latency increased **5.3\times** to **11.95s**.
- **Post-Attack Recovery ($t > 360\text{s}$)**: Background confirmation rate recovered to **71.8%**, with unconfirmed backlog peaking at **6278 bundles**.

