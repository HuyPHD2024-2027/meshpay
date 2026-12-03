"""Network-wide modeled RF airtime from native v2 traces, independent of DTN completion."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from pathlib import Path


def data_rf_ns(psdu, ndbps, preamble_ns=44000, pe_ns=8000):
    if psdu < 0 or ndbps <= 0:
        raise ValueError("invalid PSDU or NDBPS")
    return preamble_ns + pe_ns + 13600 * ((22 + 8 * psdu + ndbps - 1) // ndbps)


def union_ns(intervals):
    end = total = None
    for a, b in sorted(intervals):
        if b < a:
            raise ValueError("negative interval")
        if end is None:
            total, end = b - a, b
        elif a >= end:
            total += b - a
            end = b
        elif b > end:
            total += b - end
            end = b
    return total or 0


def extract(records):
    header = None
    attempts = {}
    drain = None
    duplicates = 0
    for row in records:
        event = row.get("event")
        if event == "header":
            if header is not None:
                raise ValueError("multiple headers: analyze one native run at a time")
            header = row
            if header.get("schema_version") != 2:
                raise ValueError("native schema v2 required")
        elif event == "shutdown_drain":
            drain = row
        elif event == "attempt":
            if header is None:
                raise ValueError("attempt without trace header")
            start = row["start_ns"]
            # The root ID and stage identify an aggregate attempt; start also
            # distinguishes a subsequent physical attempt if IDs are reused.
            key = (row["aggregate_id"], row["stage"], start)
            rf = row["rf_ns"]
            response = row.get("response_rf_ns", 0)
            end = row["rf_end_ns"]
            completion = row["completion_ns"]
            if rf < 0 or response < 0 or end - start != rf or completion < end + response:
                raise ValueError(f"inconsistent radio interval: {key}")
            if row["he_su"] and "response_rf_ns" not in row:
                raise ValueError("missing HE response airtime")
            observed = {
                "aggregate_id": key[0], "stage": key[1], "start_ns": start,
                "rf_end_ns": end, "completion_ns": completion,
                "frequency_mhz": row["frequency_mhz"], "psdu_bytes": row["psdu_bytes"],
                "he_su": bool(row["he_su"]), "success": bool(row["success"]),
                "data_rf_ns": rf, "response_rf_ns": response,
                "rf_airtime_ns": rf + response, "service_ns": row["service_ns"],
                "formula_data_rf_ns": (data_rf_ns(row["psdu_bytes"], header["ndbps"],
                    header["preamble_ns"], header["pe_ns"]) if row["he_su"] else None),
            }
            if key in attempts:
                if attempts[key] != observed:
                    raise ValueError(f"aggregate members disagree: {key}")
                duplicates += 1
            else:
                attempts[key] = observed
    if header is None:
        raise ValueError("no native trace header")
    rows = sorted(attempts.values(), key=lambda r: r["start_ns"])
    he = [r for r in rows if r["he_su"]]
    intervals = {}
    for r in rows:
        f = r["frequency_mhz"]
        intervals.setdefault(f, []).append((r["start_ns"], r["rf_end_ns"]))
        if r["response_rf_ns"]:
            intervals[f].append((r["completion_ns"] - r["response_rf_ns"], r["completion_ns"]))
    summary = {
        "kind": "modeled native radio trace, not physical RF measurement",
        "revision": header.get("revision"), "ndbps": header["ndbps"],
        "attempts": len(rows), "he_attempts": len(he), "duplicate_member_rows": duplicates,
        "trace_drained": drain is not None and drain.get("pending") is False,
        "shutdown_drain": drain,
        "cumulative_rf_ns": sum(r["rf_airtime_ns"] for r in rows),
        "failed_attempt_rf_ns": sum(r["rf_airtime_ns"] for r in rows if not r["success"]),
        "mac_retry_rf_ns": sum(r["rf_airtime_ns"] for r in rows if r["stage"] > 0),
        "channel_busy_union_ns": {str(f): union_ns(v) for f, v in intervals.items()},
        "formula_mismatch_count": sum(r["formula_data_rf_ns"] != r["data_rf_ns"] for r in he),
        "max_formula_error_ns": max((abs(r["formula_data_rf_ns"] - r["data_rf_ns"]) for r in he), default=None),
    }
    return rows, summary


def reference():
    sizes = [504, 504, 2912, 160]
    data = sum(data_rf_ns(x, 1170) for x in sizes)
    return {"kind": "analytical only", "psdu_bytes": sizes, "data_rf_ns": data,
            "rf_airtime_ns": data + 4 * 32000,
            "mean_isolated_service_ns": data + 4 * (34000 + 67500 + 48000)}


def plot(rows, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    he = [r for r in rows if r["he_su"]]
    if he:
        fig, ax = plt.subplots(figsize=(6.6, 4))
        ax.scatter([r["psdu_bytes"] for r in he], [r["data_rf_ns"]/1000 for r in he],
                   s=9, alpha=.3, label="Native trace")
        points = sorted({(r["psdu_bytes"], r["formula_data_rf_ns"]/1000) for r in he})
        ax.plot(*zip(*points), label="Analytical PPDU", linewidth=1)
        ax.set(xlabel="Aggregate PSDU (bytes)", ylabel="Data RF airtime (µs)")
        ax.legend()
        fig.tight_layout()
        fig.savefig(output / "formula_vs_trace.png", dpi=250)
        plt.close(fig)
    if rows:
        fig, ax = plt.subplots(figsize=(6.6, 4))
        groups = [sum(r["rf_airtime_ns"] for r in rows if r["stage"] == 0),
                  sum(r["rf_airtime_ns"] for r in rows if r["stage"] > 0)]
        ax.bar(["Initial attempts", "MAC retries"], [x/1e9 for x in groups])
        ax.set(ylabel="Cumulative modeled RF airtime (s)")
        fig.tight_layout()
        fig.savefig(output / "rf_airtime_by_retry.png", dpi=250)
        plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("trace", type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--no-plots", action="store_true")
    args = p.parse_args()
    opener = gzip.open if args.trace.suffix == ".gz" else open
    with opener(args.trace, "rt", encoding="utf-8") as f:
        rows, summary = extract(json.loads(line) for line in f if line.strip())
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (args.output / "analytical_reference.json").write_text(json.dumps(reference(), indent=2) + "\n")
    if rows:
        with (args.output / "attempts.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    if not args.no_plots:
        plot(rows, args.output)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
