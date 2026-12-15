"""Describe TCP setup deadlines and observed exchange completion from existing reports.

This is an offline analysis: no transport, routing or radio changes. A deadline
is a budget after connect() begins, NOT a measured physical contact duration.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import tarfile


DEFAULT_DEADLINES_MS = (50, 100, 250, 500, 1000, 2000)


def load_report(path):
    path = Path(path)
    if path.suffix == ".json":
        return json.loads(path.read_text())
    # Read a single summary without extracting the archive.
    with tarfile.open(path, "r:*") as archive:
        matches = [m for m in archive.getmembers()
                   if m.isfile() and m.name.rsplit("/", 1)[-1] == "phase1_report.json"]
        if len(matches) != 1:
            raise ValueError("archive must contain exactly one phase1_report.json")
        with archive.extractfile(matches[0]) as stream:
            return json.load(stream)


def summarize(report, deadlines_ms=DEFAULT_DEADLINES_MS):
    deadlines = sorted(set(deadlines_ms))
    if not deadlines or any(not math.isfinite(d) or d <= 0 for d in deadlines):
        raise ValueError("deadlines must be finite and positive")
    cases, curves = [], []
    for row in report:
        if row.get("status") != "observed" or not row.get("baseline_comparable"):
            raise ValueError("only observed baseline-comparable runs are supported")
        name = row["run_id"]
        samples = row["connect_samples"]
        if not samples or len(samples) != row["connect_all_ms"]["n"]:
            raise ValueError("missing or inconsistent fresh connect samples")
        successful = []
        for sample in samples:
            duration = sample["duration_ms"]
            if not math.isfinite(duration) or duration < 0:
                raise ValueError("invalid connection duration")
            if type(sample["success"]) is not bool:
                raise ValueError("missing connection outcome")
            if sample["success"]:
                successful.append(duration)
        if len(successful) != row["connect_success_ms"]["n"]:
            raise ValueError("connection success count mismatch")
        ok = row["successful_attempt_ms"]
        fail = row["failed_attempt_ms"]
        n = ok["n"] + fail["n"]
        cases.append(dict(case=name, fresh_connect_attempts=len(samples),
            fresh_connect_success_fraction=len(successful)/len(samples),
            fresh_connect_mean_success_ms=row["connect_success_ms"]["mean"],
            fresh_connect_p95_success_ms=row["connect_success_ms"]["p95"],
            completed_admitted_attempts=n,
            successful_admitted_attempts=ok["n"],
            exchange_success_fraction=ok["n"]/n if n else None,
            successful_attempt_mean_ms=ok["mean"],
            successful_attempt_p50_ms=ok["p50"],
            successful_attempt_p95_ms=ok["p95"],
            nominal_mean_pairs=(row.get("geometry") or {}).get("mean_pairs_within_nominal_range"),
            receiver_retained_matches=row.get("receiver_retained_matches"),
            bundle_attempts=row.get("bundle_attempts")))
        for d in deadlines:
            count = sum(t <= d for t in successful)
            curves.append(dict(case=name, deadline_ms=d, successful_by_deadline=count,
                fresh_connect_attempts=len(samples),
                success_by_deadline_fraction=count/len(samples)))
    if not cases:
        raise ValueError("no valid cases")
    return dict(cases=cases, setup_deadlines=curves,
        scope="Empirical success by time budget after fresh connect begins; denominator is recorded completed connection attempts. Not a contact-duration prediction. Admitted exchange outcomes include fresh and reused sessions. Successful attempt time already includes setup if applicable; do not add fresh-connect mean. Physical contact boundaries and joint setup/exchange durations require raw traces. Single-run descriptive estimates.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="phase1_report.json or retained summary tar.gz")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--deadlines-ms", nargs="+", type=float, default=DEFAULT_DEADLINES_MS)
    args = parser.parse_args()
    result = summarize(load_report(args.report), args.deadlines_ms)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output/"summary.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
    for filename, rows in (("cases.csv", result["cases"]), ("setup_deadlines.csv", result["setup_deadlines"])):
        with (args.output/filename).open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
