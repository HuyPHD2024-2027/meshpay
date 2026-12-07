"""Compare HE-SU timing formulas with native ax5-audit-r3 trace counters.

No TCP exchange attribution. Group by actual PSDU, CW and outcome; count
each aggregate attempt once. All timings in microseconds in the output.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import gzip
import json
from pathlib import Path


def summarize(records, frequency=5180):
    header = drain = None
    attempts = {}
    duplicates = 0
    for row in records:
        event = row.get("event")
        if event == "header":
            if header is not None:
                raise ValueError("one trace per input")
            header = row
            if (row.get("schema_version"), row.get("revision"), row.get("ndbps"),
                row.get("preamble_ns"), row.get("pe_ns"), row.get("response_ns"),
                row.get("failure_timeout_ns")) != (2, "ax5-audit-r3", 1170, 44000, 8000, 48000, 75000):
                raise ValueError("expected ax5-audit-r3, HE20 MCS7 timing configuration")
        elif event == "shutdown_drain":
            drain = row
        elif event == "attempt" and row["he_su"] and row["frequency_mhz"] == frequency:
            if header is None:
                raise ValueError("attempt before header")
            key = (row["aggregate_id"], row["stage"], row["start_ns"])
            # These are physical-attempt fields copied to aggregate members.
            value = tuple(row[k] for k in ("psdu_bytes", "cw", "backoff_slots", "success",
                "rf_ns", "response_ns", "service_ns", "rf_end_ns", "completion_ns",
                "response_rf_ns"))
            if key in attempts:
                if attempts[key] != value:
                    raise ValueError("aggregate members disagree")
                duplicates += 1
            else:
                attempts[key] = value
    if header is None or drain is None or drain.get("pending") is not False:
        raise ValueError("complete drained native trace required")
    if not attempts:
        raise ValueError("no selected HE attempts")
    groups = defaultdict(list)
    for (_, stage, start), (size, cw, backoff, success, rf, response, service, rf_end,
                           completion, response_rf) in attempts.items():
        if size < 0 or cw < 0 or not 0 <= backoff <= cw or stage < 0:
            raise ValueError("invalid native attempt")
        if rf_end-start != rf or completion-rf_end != response:
            raise ValueError("inconsistent attempt timestamps")
        phy = 52000 + 13600*((22+8*size+1169)//1170)
        expected_response = 48000 if success else 75000
        expected_response_rf = 32000 if success else 0
        # The HE path in this revision uses acknowledged unicast; no-ACK
        # multicast is on the legacy path and is not included here.
        predicted = 34000 + 4500*cw + phy + expected_response
        realized = 34000 + 9000*backoff + phy + expected_response
        groups[(size,cw,bool(success))].append((phy,rf,predicted,service,realized,
            phy+expected_response_rf,rf+response_rf,response!=expected_response or response_rf!=expected_response_rf))
    table = []
    def metrics(values):
        n = len(values)
        means = [sum(v[i] for v in values)/n/1000 for i in range(7)]
        return dict(attempts=n, phy_formula_us=means[0], phy_trace_us=means[1],
            mac_formula_us=means[2], mac_trace_us=means[3],
            mac_error_pct=100*(means[2]/means[3]-1),
            max_realized_mac_error_ns=max(abs(v[4]-v[3]) for v in values),
            rf_formula_us=means[5], rf_trace_us=means[6],
            phy_mismatches=sum(v[0]!=v[1] for v in values),
            response_mismatches=sum(v[7] for v in values))
    for (size,cw,success), values in sorted(groups.items()):
        table.append(dict(psdu_bytes=size,cw=cw,success=success,**metrics(values)))
    total = metrics([v for values in groups.values() for v in values])
    return dict(revision=header["revision"], frequency_mhz=frequency,
        duplicate_member_rows=duplicates, overall=total, groups=table,
        scope="Sequence-conditioned per-attempt modeled service; excludes queueing, freeze and TCP gaps. Single-run arithmetic audit, not hardware or capacity validation.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--frequency", type=int, default=5180)
    args = parser.parse_args()
    opener = gzip.open if args.trace.suffix == ".gz" else open
    with opener(args.trace, "rt", encoding="utf-8") as stream:
        report = summarize((json.loads(line) for line in stream if line.strip()), args.frequency)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output/"summary.json").write_text(json.dumps(report,indent=2)+"\n")
    with (args.output/"timing.csv").open("w",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(report["groups"][0]))
        writer.writeheader()
        writer.writerows(report["groups"])
    print(json.dumps(report["overall"],indent=2))


if __name__ == "__main__":
    main()
