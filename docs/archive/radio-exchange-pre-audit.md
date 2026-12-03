> Historical document retained for research context. Commands and paths may be obsolete. Use [the current guide](../README.md).

# Radio exchange performance, model v2

Status: the first two-node live run is available and the original mean-backoff
formula is restored. The repeated-network initialization fix is unit-tested;
the complete reserved-seed suite and new T+ baseline still need a live rerun.
There is no independently validated v2 prediction range yet. Existing Campaign T and T+
results describe their previous model and have not been overwritten.

## Average-backoff reference restored

The primary analysis formula is again the original mean-backoff expression:

```
E[T_radio | specified frames] = sum_g [
    201.5 + 13.6 * ceil((22 + 8 * PSDU_bytes_g) / 1170)
] microseconds
```

This applies to successful initial HE-SU transmissions with CW=15. For a known
retry stage, replace 67.5 us of mean backoff by `9 * CW_r / 2`; count aggregates
once. It predicts radio service S. It does not include inter-message transport
or processing gaps in elapsed span R. Random emulator backoff approaches this
mean over repeated exchanges; replacing random contention with a fixed mean
would change collision behavior and is unnecessary for this comparison.

`analyze.py` now defaults to `--model mean-backoff`. Select
`--model unsaturated` explicitly for the optional load-dependent model.
`four_txop_reference.json` declares the four PSDUs that reproduce the original
1.214 ms slide example; extra TCP ACKs and retransmissions must be added when
present. The reference formula is in `analysis/radio_exchange/mean_backoff.py`.

The completed two-node seed-101 run contains four exact exchanges, 8–9 radio
attempts each and zero MAC retries. A matched-sequence audit gives **2.10715 ms**
from the mean-backoff formula and **2.18815 ms** emulated radio service
(**3.70%** difference), while mean elapsed span is **34.0633 ms**. This audit
conditions on observed sizes, aggregation and retry stages; it is not an
independent prediction of TCP packetization. With realized backoff draws, timing
reconstruction error is zero. Raw measurements have not been changed.

Artifacts: `figures/radio_exchange_mean_backoff/two_node_seed101/` contains the
comparison, per-exchange CSV and PNG/PDF. Reproduce in a new output directory:

```bash
python3 scripts/radio_exchange/check_mean_backoff.py --run results/radio_exchange_v2/preflight/00_two-node_seed101_rate1 --output NEW_AUDIT_DIR
```

The preflight receiver now enables TCP_NODELAY, as the client already did.
Whether this removes the observed large transport gaps requires a fresh live
run; it does not change the radio formula or force its measurements to match.

Repeated preflight network creation also exposed stale global interference
mode: `config_range()` called the transmit-power update before a fresh
interface had its `wmIface`. The update now requires both daemon connectivity
and an existing interface handle. Initial transmit power still enters the
normal wmediumd startup configuration; live updates remain enabled after
registration. The exact disconnected/unregistered/registered states have a
focused regression test. The isolated preflight duration is now 60 seconds by
default to improve the average-backoff sample size.

Run again using a fresh directory; no native emulator reinstall is required for
these Python changes:

```bash
sudo python3 scripts/radio_exchange/run_preflight.py --output /home/huydq/PHD2024-2027/meshpay/results/radio_exchange_v2/preflight_mean_backoff --two-node-duration 60
```

If this new suite passes, supply its report to the baseline:

```bash
sudo python3 scripts/radio_exchange/run_baseline.py --seed 101 --preflight results/radio_exchange_v2/preflight_mean_backoff/PASS.json
```

## Implementation

- `scripts/radio_exchange/contention_v2.h`: discrete event kernel shared by the
  native adapter and deterministic C tests. Integer uniform backoff, idle-slot
  countdown, carrier-sense freezing, simultaneous attempt sets, per-AC contention
  windows, finite configured frame retry budgets, and spatial reuse.
- `scripts/radio_exchange/wmediumd_radio_v2.inc`: native adapter. Receiver SINR
  includes the sum of overlapping received powers on each attempt, including
  hidden transmitters. The existing error-probability function determines
  reception; simultaneous attempts can succeed through capture or spatial reuse.
  The old first-attempt hidden-terminal heuristic is bypassed entirely in v2.
- `scripts/patches/wmediumd_contention_v2.patch` and the existing stack installer:
  add support while preserving v1 as the default. Native builds need zlib.
- `dtn/radio_trace.py` and narrow router hooks: TCP session byte offsets for each
  summary, bundle batch and final application acknowledgement. These observations
  neither add fields to protocol messages nor change routing policy.
- `analysis/radio_exchange/model.py`: numerical unsaturated neighborhood model.
  It couples offered traffic, queue occupancy, stage occupancy, visible tied-slot
  probabilities, hidden-terminal overlap duty, SINR/PER, retries and waiting.
- `analysis/radio_exchange/attribution.py`: conservative exact stream matching.
  `analyze.py` exports CSV, distributions, coverage, exclusions, drops, prediction
  errors and a comparison figure. `compare_runs.py` bootstraps independent seed
  means and requires five seeds and a frozen prediction input per group.

Benchmark configuration now contains `radio_model_version` (default 1) and
`radio_aggregate_limit` (default 16). Replay commands preserve both. Select v2
with `--wifi-mode ax5 --radio-model-version 2`. The benchmark refuses an old
wmediumd binary and writes `radio_v2.jsonl.gz` plus `radio_sidecars/*.jsonl.gz`.
The direct native interface uses `WMEDIUMD_CONTENTION_VERSION=2`,
`WMEDIUMD_CONTENTION_SEED`, `WMEDIUMD_AGGREGATE_LIMIT` and
`WMEDIUMD_RADIO_TRACE`. The resolved benchmark configuration is authoritative.

## Timing and measurement definitions

HE-SU remains one stream, MCS 7, 20 MHz by default: 1170 data bits per symbol,
13.6 us symbols, 52 us preamble/extension, 16 us SIFS and 32 us modeled Block ACK.
The ideal initial mean fixed overhead remains 201.5 us.

The native kernel uses integer nanoseconds on `CLOCK_MONOTONIC`. For attempt r,

```
T_r = 34 us + B_r * 9 us + 52 us
      + 13.6 us * ceil((22 + 8 * PSDU_bytes) / Ndbps)
      + response_r
```

The current unicast success response and failure timeout are both explicitly
48 us. Management/broadcast frames have no response and use the legacy frame
rate duration; they still contend and interfere. AC selection determines the
frame's CW minimum/maximum; retry budgets come from its configured rateset.

Aggregation groups queued frames from one source, destination, AC, channel and
compatible retry budget. One transmission ID identifies the aggregate. Shared
preamble/contention/response overhead is paid once, with incremental symbol
cost for member bytes. The cap is 16 frames by default (configurable 1–64) and
2.4 ms RF duration. Reception is aggregate-wide; a failed aggregate disassembles
into individual retry candidates. This is a custom HE-SU contention model with
modeled Block ACK overhead, not selective Block ACK or OFDMA scheduling.
Receiver PER uses the maximum summed overlap interference experienced during
that attempt; it does not integrate a time-varying interference waveform.

For an exactly attributed completed exchange:

- `service_us` (S): sum each unique aggregate attempt once. Includes one DIFS and
  the drawn idle backoff slots per attempt. Additional AIFS restarts/freezing
  belong to waiting, rather than RF duration or this service budget.
- `span_us` (R): last scheduled completion minus first scheduled RF attempt.
  Includes intervening gaps and unrelated traffic, but excludes initial queue
  waiting before that first attempt.
- `host_delay_us` (D): actual final successful kernel delivery callback minus the
  last scheduled completion. Earlier failed attempts remain in S. Exchanges
  whose final scheduled frame has no actual delivery are excluded from D samples.
- `rf_us`: sum only PHY/payload durations, deduplicating aggregate members.

Actual callback timestamps expose host event-loop delay. They do not measure
hardware reception time. Trace output contains identifiers, timing and TCP
headers/ranges, never application payloads.

## Attribution and evidence boundaries

Capture SYN/ISN in both directions. Canonical endpoint tuples and initiating
summary ordinals identify exchanges independently on the two ends of a session.
Message UTF-8 byte ranges map to TCP sequence ranges, including retransmissions.
Standalone ACKs map to the acknowledged reverse stream; piggybacked ACKs are
checked for shared ownership too. Full message-byte coverage is required.

Shared data frames, cumulative ACKs spanning exchanges, shared aggregates,
missing SYNs/deliveries, incomplete exchanges, reused tuples and unsupported
headers are excluded or rejected with counts. IPv4 cleartext TCP is currently
supported; encrypted frames, IPv6, IP fragments and streams exceeding one
32-bit sequence epoch are not primary samples. An absent native end marker or
pending frames at shutdown invalidates reconstruction; extend drain or inspect
shutdown rather than assigning partial samples. Unclosed sidecar sessions are
reported. Coverage is exact samples / all sidecar-observed exchange starts.

`mac_drop_probability` covers all native frames; `tcp_mac_drop_probability`
restricts the denominator to parsed TCP frames. Incomplete application exchanges
are reported separately as failed-or-censored observations, not relabeled drops.

Prediction inputs require message sizes/rates, directed received link powers,
PHY parameters, an explicit SINR/PER curve, segmentation, aggregation and delayed
TCP ACK policy. Node count or payment TPS alone cannot specify those inputs.
`reference_input.json` is an illustrative, uncalibrated contract example.

The solver uses an independence/mean-field approximation and finite retries.
Small interference neighborhoods are enumerated; larger neighborhoods use fixed
numerical quadrature. Queue span uses an M/G/1 exponential-service approximation
plus supplied processing delay; it is undefined for saturated queues. The
conditional service prediction and MAC drop proxy assume successful finite-MAC
message delivery without TCP recovery. Linux TCP recovery, congestion control,
ACK coalescing and cross-message aggregation need separate validation; the
current predictor does not claim an application-drop guarantee under them.
Mixed exchange classes must be analyzed separately; the comparison CLI refuses
to select an arbitrary first class. Saturated Bianchi remains a reference limit,
not an upper bound on service or span. No real-hardware accuracy is claimed.

## Verification and privileged workflow

Without root:

```bash
PYTHONPATH=. python3 -m pytest -q tests/radio_exchange tests/test_wifi6_airtime.py tests/test_benchmark_configuration_fidelity.py tests/test_btvn_liveness_extensions.py
python3 scripts/radio_exchange/verify_native.py
cc -std=c11 -g -fsanitize=address,undefined -I scripts/radio_exchange tests/radio_exchange/contention_test.c -lm -o /tmp/meshpay-radio-kernel-test
/tmp/meshpay-radio-kernel-test
python3 scripts/radio_exchange/run_preflight.py --dry-run
python3 scripts/radio_exchange/run_baseline.py --dry-run
```

Checked: 60 focused/regression tests passed; the isolated native build and actual
TCP-header parser test passed; deterministic C tests also passed with ASan/UBSan.
The changed timing frame in `wifi6_and_scheduling.tex` compiled independently
with Beamer. Full deck rebuilding and measured v2 figures are pending.

The session cannot authenticate root: `sudo -n true` returns
`sudo: a password is required`. Run these commands in an authenticated terminal:

```bash
sudo bash scripts/install_wifi6_emulator_stack.sh
sudo python3 scripts/radio_exchange/run_preflight.py
sudo python3 scripts/radio_exchange/run_baseline.py --seed 101
```

The preflight first runs two nodes, then three concurrent contenders over rates
1, 20 and 100 exchanges/s per contender, with reserved seeds 101–105. Each run
gets its own configuration, compressed native/sidecar traces, offered/completed
counts, attribution coverage and exclusions. Calibration must use other seeds.
The T+ command requires a v2 preflight PASS and preserves the approved 24 clients,
8 authorities, 2 payments/s, 540-second traffic window and 60-second drain. It
writes below `results/radio_exchange_v2/tplus`, refuses overwrites, and rejects
zero exact samples. This does not claim payment confirmation from radio metrics.

For each held-out run, freeze a physically justified input before validation:

```bash
python3 scripts/radio_exchange/analyze.py --prediction-input frozen_input.json --trace RUN/radio_v2.jsonl.gz --sidecars RUN/radio_sidecars --seed 101 --output NEW_ANALYSIS_DIR
python3 scripts/radio_exchange/compare_runs.py comparison_manifest.json --output NEW_COMPARISON_DIR
```

A comparison manifest is an array of `{group, seed, prediction_input,
analysis_dir}` objects. Inputs may list `calibration_seeds`; both comparison
commands reject overlap with validation seeds. Final errors/intervals must come
from real reserved-seed artifacts. The slide explicitly keeps the four-TXOP
1.214 ms sum as a reference and marks the v2 validation range pending.

## Resume after high-load exact-sample exclusions

The `preflight_mean_backoff` sweep completed all 2,911 offered exchanges in its
first 100 exchanges/s-per-contender case. MAC drop counters were zero. It stopped
because exact attribution had zero eligible exchanges: TCP data for the next
exchange frequently carried the ACK for the preceding exchange. These shared
piggyback frames are genuinely ambiguous under the primary exact-match rule.
They remain excluded; their radio work is not arbitrarily assigned to one side.

The runner now separates `transport_status` from `exact_sample_status`. A stress
case with completed transport and zero exact samples is retained and marked
unavailable for exact prediction validation. The isolated two-node calibration
still requires exact samples, missing/zero transport completion still stops the
run, and incomplete transport cannot produce a transport PASS. The final
`preflight_summary.json` and `PASS.json` explicitly report
`prediction_validation_status=PARTIAL` when any case has no exact samples.
A transport PASS does not certify prediction accuracy. The T+ launcher prints
this distinction before collecting its new baseline.

Resume without overwriting raw evidence:

```bash
sudo python3 scripts/radio_exchange/run_preflight.py --output /home/huydq/PHD2024-2027/meshpay/results/radio_exchange_v2/preflight_mean_backoff --two-node-duration 60 --resume
```

Resume verifies each saved configuration and requires cached attribution,
native traces, sidecars and worker results. It rejects configuration mismatches
and incomplete saved runs instead of overwriting them. Twelve existing cases
matched the requested matrix; four 100-exchanges/s cases remain. The read-only
review is `figures/radio_exchange_mean_backoff/preflight_resume_check.json`.
Root authentication remains necessary to execute those remaining cases.

The longer isolated calibration completed 53/53 offered exchanges and retained
45 exact samples (84.9% coverage). Its size/sequence-conditioned average-backoff
audit gives **1.65908 ms** formula versus **1.66538 ms** scheduled radio service,
a **0.378%** relative mean difference; realized-backoff reconstruction differs
only by floating-point rounding. Mean elapsed span remains **43.9258 ms** and
is a separate metric. No claim is made that TCP_NODELAY eliminates delayed ACK
or other transport/processing gaps. CSV, JSON, Markdown and PNG/PDF are under
`figures/radio_exchange_mean_backoff/two_node_seed101_60s/`. This is a timing audit
of the eligible observed sequences, not an independent high-load forecast.
