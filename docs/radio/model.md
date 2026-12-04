# Radio exchange audit: ax5-audit-r3

## Current evidence status

This model's correctness and measured accuracy are separate from repository
organization. Consult `python3 scripts/meshpay.py studies` and the run catalog for
current recorded evidence. Native inputs retain stable identities and hashes
across the directory refactor; the C model and PER implementation are unchanged.
The publication manifest explicitly labels pending assets and unresolved legacy
run links. Physical Wi-Fi 6 hardware accuracy remains a separate question.

## Approved experiment

Exactly one mobile case: 20 clients + 8 authorities, Epidemic, no attack, seed 101;
2 payments/s for 540 seconds, then 60 seconds with no new payments. Existing
RandomDirection mobility is 3–5 m/s in 200 × 160 m, nominal range 30 m. Ad-hoc ax5,
channel 36, 20 MHz, one stream, MCS 7. There is no density sweep.

`run_baseline.py --dry-run` exports the resolved configuration. The output path
contains `20clients_seed101` and `ax5-audit-r3`; existing paths are rejected.
Historical three-initiator-plus-receiver tests were **four-node** tests, not
three-node calibration.

## Audited native changes

- Received signal and overlapping interferer powers use dBm relative to the
  configured -91 dBm noise. Interference is the maximum sum of overlapping
  powers during a PPDU, including modeled responses. It is not a waveform
  integration or a causal decomposition of collisions and channel errors.
- Carrier-sense freezes preserve remaining integer slots and restart DIFS.
  Simultaneous attempts form one set. Internal AC collisions grow the window
  without inventing over-the-air retries. Retry-stage frames do not aggregate
  with fresh frames. All ACs currently use 34 us DIFS; CW limits follow native
  per-AC queues. This is not a full EDCA AIFS/TXOP implementation.
- Backoff samples uniformly from 0 through CW, using rejection sampling.
  CW grows as min(2^r(CWmin+1)-1, CWmax). The native rateset defines the finite
  attempt budget. The old v1 hidden-terminal penalty is bypassed in v2.
- HE PER explicitly selects configured MCS modulation and coding. The native
  BER/punctured-FEC approximation is identified as
  `approx-configured-he-mcs-ber-punctured-fec-v1`. The previously incomplete
  free-distance table is corrected for all five FEC selections. Legacy traffic
  retains its rate-index path. This is not validated HE LDPC/link-level PHY.
- Successful HE responses use SIFS 16 us + ideal 32 us compressed BlockAck;
  legacy unicast uses an ideal 28 us ACK + SIFS. Both are 24 Mb/s OFDM response
  assumptions. A failed response uses a separate 75 us timeout after RF end.
  Other stations do not sense silent timeouts as RF occupancy. Response error
  probability is not independently modeled; response RF can interfere with data.
- HE PSDU members include a 4-byte delimiter, MAC frame excluding captured FCS,
  reconstructed 4-byte FCS, and zero to three padding bytes. Even singleton HE
  transmissions use this declared A-MPDU format. Aggregate reception is all-or-
  nothing, with a default 16-frame/2.4 ms cap, not selective BlockAck.

## Reproducible timing quantities

For one stream at MCS 7, 20 MHz:

```
T_PPDU(L) = 44 + 13.6 ceil((16 + 8 L_PSDU + 6) / 1170) + 8 us
E[T_service | attempts] = sum_a [34 + 9 CW_a/2 + T_PPDU,a + response_or_timeout_a]
```

The 44 us preamble and 8 us packet extension are separate terms. The 16 service
bits and one 6-bit BCC tail are explicit timing approximations; HE LDPC padding
and coding are not implemented. `analysis/radio/audited.py` is the
current independent arithmetic. Historical `analysis/radio/legacy.py` payload
references retain their unpadded v1 assumptions for reproducibility.

- **RF airtime:** data PPDUs plus successful modeled transmitted ACK/BA; excludes
  SIFS, DIFS, backoff and silent timeouts.
- **Medium service:** adds DIFS and drawn/mean backoff plus response/timeout for
  every attempt. Queue/carrier-sense waiting is exported separately per aggregate attempt,
  relative to enqueue or the preceding retry completion. Additional DIFS restarts
  and virtual-collision waiting belong to this residual, not RF duration.
- **Application duration:** actual connection establishment is captured once per
  new connection, separately from post-connect exchange messages. Sidecar phase
  bytes and inter-message durations are exported; these gaps combine processing,
  buffering, transport and scheduling rather than causally separating them.

Unique aggregate ID/retry-stage pairs are counted once. A sum of concurrently
transmitted RF/service durations must never be called elapsed wall time.

The declared PSDUs 502, 502, 2908, 158 B still give **1.214 ms mean service** and
**0.744 ms RF including responses**. Current padded PSDUs for payload assumptions
408, 408, 2720, 64 B are 504, 504, 2912, 160 B and retain the same symbol counts.
This is a specified successful four-transmission reference, not a prediction of
all TCP exchanges. Additional ACKs, segmentation, aggregates and retries count.

Reproduce the calculated CSV/JSON references in a fresh directory:

```bash
python3 -m analysis.radio.references --output NEW_REFERENCE_DIR
```

Workspace outputs: `results/figures/wifi6_slides/references/`.
Bianchi's original saturated DCF model is used with declared HE slot durations:
[original paper](https://lig-membres.imag.fr/heusse/WirelessNet/Papers/2000Bianchi.pdf),
[DOI](https://doi.org/10.1109/49.840210). For a 502 B PSDU, idle/success/collision
slots are 9/188.4/215.4 us. Conditional collision probabilities are 0.10462 for
2 active stations and 0.17806 for 3. Network time per successful transmission is
239.50/240.47 us; tagged-station inter-success time is 478.99/721.42 us. Isolated
mean service is 255.90 us. Original infinite-retry fixed-point p is retained;
finite 7-attempt corrections are separately labeled, not called the original
Bianchi model. Active contenders are not physical nodes; none is a latency bound.

## Calibration and evidence gates

`run_preflight.py` uses held-out seeds 101–105, each with a 60-second two-node
persistent bidirectional exchange trial and a 60-second exactly-three-node
low-load trial (one receiver + two initiating peers). The low-load offered rate
is 4 exchanges/s per initiator so a 60-second trial can supply 100 exact samples.
Short 10-second concurrent, saturated-backlog and controlled-hidden trials
follow. The geometric center sta2 is the three-node receiver. Controlled hidden
trials explicitly set receiver links to -50 dBm and peer-to-peer links to
-110 dBm via an isolated native calibration hook; the native receiver MAC/index
mapping is checked. These powers are recorded in environment provenance. The
mobile launcher clears the hook. This wall condition is a controlled test,
not a claim about geometric path loss at the nominal range.

There is no fitting to held-out observations. Optional development trials must
use `--sample-role development --seeds 91 92 93 94 95`; the launcher rejects
101–105 as development seeds. Primary cases short of 100 exact exchanges get
up to two fresh extension trials, doubling duration. It never extends a case
solely to hide an error over 5%. Resume verifies configuration, source fingerprint
and required raw evidence; each extension keeps its own raw run directory.

The mobile gate requires both primary conditions for all five held-out seeds,
at least 100 exact samples per condition/seed (including extensions), <=5%
absolute relative mean-service error and <=1 ns realized timing reconstruction
error. Per-run paired-bootstrap error CIs and independent-seed bootstrap CIs
are exported. Within-run correlation limits exchange-bootstrap inference.
Saturated stress backlog/failure is reported separately from the primary
transport/calibration gate; all native captures must have complete drained
footers. Zero exact samples and unsupported/shared TCP frames remain explicit
exclusions, never approximate attribution.

Two validation levels stay separate:

1. `check_mean_backoff.py` conditions on observed frame lengths, aggregates and
   retries, comparing mean service and independently reconstructing realized
   slot timing. This is a timing audit.
2. Before each trial, `frozen_prediction.json` declares message sizes, MSS,
   aggregation and standalone ACK assumptions with no observed frame counts.
   Isolated prediction errors are reported independently. They may be large.
   Concurrent/hidden/load predictions remain outside that isolated hypothesis;
   the existing unsaturated predictor can be evaluated with a separately frozen
   physically specified input via `analyze.py`/`compare_runs.py`. No new empirical
   prediction accuracy range is claimed.

## Provenance and run validity

The installer fingerprints all native C/header/Makefile inputs and radio patches.
Changed inputs force rebuild, even if `wmediumd -V` is unchanged. The installation
has source and executable checksum stamps. Every new run rejects stale/unverified
installs and writes `radio_provenance.json` with executable SHA-256, native input
hashes, analysis script hashes, environment, clock anchors, resolved parameters,
PER identity and timing assumptions. Native headers carry revision/PER identity,
noise, NDBPS, response/timeout parameters; attempt records carry effective MCS,
frequency, frame/aggregate IDs, stage, backoff, enqueue/start/completion, actual
callback delivery, TCP sequence attribution and overlap power ratio.

`radio_run_validity.json` requires positive creation, authority delivery and
confirmation by run end. Confirmation within 60 seconds is reported separately
as a performance outcome; zero timely confirmations does not erase late
confirmations. It also requires a 540-second generation window (1-second scheduling
allowance), 60-second settlement and settle-period network sampling. All router gzip streams must close completely. Native
reconstruction, exact coverage and closed sidecar sessions must also be available. Invalid runs retain
diagnostics and are not exported as measured replacements. All raw benchmark,
payment, router and native traces are retained, including the report files the
ordinary suite cleanup would otherwise delete outside Campaign T+. V2 generation
also waits through its declared window after the final scheduled submission
(at 539.5 s for 1080 payments at 2/s), so settlement starts at 540 s.

## Run and regenerate the six visuals

In an authenticated root terminal, run one command from the repository:

```bash
sudo python3 scripts/meshpay.py run radio-base
```

Under sudo, the launcher runs Python tests as the invoking user so that their
user-installed pytest remains available. Native installation and Mininet retain
root privileges. `python3 scripts/meshpay.py run radio-base --check-only` runs
the test/build checks without installing or starting emulation.

It checks Python/native tests, installs the current stack, uses a new UTC-stamped
output directory, runs calibration, gates the one mobile case, exports six PNG/PDF
visuals and CSV/JSON source tables, and rebuilds the slides. A failed accuracy or
trace gate stops the mobile launch, preserving its diagnostic artifacts. No
existing result directory is overwritten. A development sample is not required
to execute this workflow because the declared parameters are frozen before the
held-out measurements; earlier pre-audit runs are historical evidence only.

Without root:

```bash
python3 scripts/meshpay.py check radio --native
python3 -m experiments.radio.native
python3 -m experiments.radio.calibration --dry-run
python3 -m experiments.radio.base --dry-run
```

`python3 scripts/meshpay.py analyze radio-figures --run RUN --preflight PREFLIGHT --output NEW_FIGURE_DIR`
creates the six measured replacements only for a valid current-revision run.
It exports timing/attribution, per-phase bytes/gaps, connection timing, time bins,
phase-abort cohorts, payment/MAC summary, counter definitions and logical versus
physical attempts. Phase-abort denominators use explicitly initiated exchange
cohorts, including connect failures and unfinished attempts. Native retry attempt
fractions and extra retries/frame have separate denominators. Interference
exposure is not labeled a proven collision cause. Settlement starts at its
observed timing marker and is shaded. One mobile seed has no across-seed error
bars or density trends.

Then use `python3 -m analysis.reporting.radio_slides --figures NEW_FIGURE_DIR`. The target is
`/home/huydq/PHD2024-2027/Latex/Presentations/Second_Year_PHD_Report_Slides/wifi6_and_scheduling.tex`;
the audit section is `radio_exchange_audit_r3.tex`. Pre-audit TeX/PDF copies are
retained alongside it. Pending panels are under
`results/figures/wifi6_slides/`, explicitly labeled unavailable.


## Diagnosing a completed mobile run

The suite's `PASS` reports successful execution/trace processing under its own
checks; it does not certify complete router traces or radio publication validity.
The radio gate reports each condition explicitly. Reassess preserved artifacts
without overwriting their original status:

```bash
python3 scripts/meshpay.py analyze radio-run --run RUN --output NEW_ASSESSMENT
```

The seed-101 run `approved_20261203T134527Z` produced 1080 payments, 58
confirmations by run end, zero within 60 s and 26 recipient acceptances. Its
native and TCP sidecar data reconstruct 1623 exact exchanges (58.98% coverage),
but all 28 router gzip streams are truncated. Its full publication gate remains
invalid. The original status files are preserved; the new assessment is under
`results/radio_exchange_diagnostics/seed101_gate_audit_v2/`.

Every routing-policy entrypoint now uses the same SIGTERM cleanup path. Runtime
launching uses `exec env ... python3` without backgrounding the shell command,
so the owned process handle identifies the daemon. Shutdown waits for those
processes to close their gzip streams before network teardown. These changes
fix future capture integrity; they cannot restore missing bytes in old traces.
The native radio model and its completed calibration fingerprint are unchanged.

To repeat only the mobile stage after this shutdown fix, reuse the completed
held-out calibration and select a fresh output root:

```bash
sudo python3 scripts/meshpay.py run radio-mobile \
  --preflight results/radio_exchange_v2/ax5-audit-r3/approved_20261203T134527Z/preflight_heldout/PASS.json \
  --output-root results/radio_exchange_v2/ax5-audit-r3/shutdown_fixed_seed101
```
