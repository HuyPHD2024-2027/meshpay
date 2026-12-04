"""Offline contact diagnostics. Geometry is nominal, not a radio delivery oracle."""
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
import argparse
import gzip
import json
import math


def records(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def analyze(run_dir):
    root = Path(run_dir)
    report = json.loads((root / "benchmark.json").read_text())
    start, end = (report["timing"][k] for k in ("started_at", "ended_at"))
    radius = float(report["config"]["node_range"])
    pairs = defaultdict(Counter)
    ids = defaultdict(set)
    phases = defaultdict(Counter)
    coverage = {}
    files = sorted((root / "traces").glob("router-*.jsonl*"))
    for path in files:
        last = None
        count = 0
        error = None
        try:
            for e in records(path):
                last = e.get("event")
                count += 1
                if not start <= e.get("time", 0) <= end:
                    continue
                node, peer = e.get("node"), e.get("peer")
                if not node or not peer or node == peer:
                    continue
                key = (node, peer)
                kind = e.get("event")
                row = pairs[key]
                row[kind] += 1
                if kind in {"exchange", "incoming_exchange"}:
                    for field in ("summary_tx_bytes", "sent_bytes", "acknowledged_count", "unacknowledged_count"):
                        if isinstance(e.get(field), (int, float)):
                            row[field] += e[field]
                if kind in {"exchange_failed", "contact_missed", "exchange_deferred", "incoming_contact_missed"}:
                    phases[key][str(e.get("phase", e.get("reason", "unknown")))] += 1
                if kind == "bundle_forward_succeeded" and e.get("bundle_id"):
                    ids[key].add(e["bundle_id"])
                if kind == "exchange_worker_started":
                    row["dispatch_delay_ms_sum"] += e.get("dispatch_delay_ms", 0)
                    row["dispatch_delay_ms_max"] = max(row["dispatch_delay_ms_max"], e.get("dispatch_delay_ms", 0))
        except (OSError, EOFError, ValueError) as exc:
            error = str(exc)
        coverage[path.name] = {"records": count, "complete": last == "trace_ended" and error is None, "error": error}
    geometry = Counter()
    observed = Counter()
    samples = 0
    position_file = root / "positions.jsonl"
    if position_file.exists():
        previous = None
        for current in records(position_file):
            if previous is not None:
                a = max(start, previous["time"])
                b = min(end, current["time"])
                # Do not extrapolate across missing sampling intervals.
                if 0 < b - a <= 2.5 and current["time"] - previous["time"] <= 2.5:
                    common = set(previous["positions"]) & set(current["positions"])
                    for x, y in combinations(sorted(common), 2):
                        key = (x, y)
                        observed[key] += b - a
                        if math.dist(previous["positions"][x], previous["positions"][y]) <= radius:
                            geometry[key] += b - a
            previous = current
            samples += 1
    links = {}
    for key in sorted(set(pairs) | {(a,b) for a,b in observed} | {(b,a) for a,b in observed}):
        row = dict(pairs[key])
        undirected = tuple(sorted(key))
        finished = row.get("exchange_attempt_finished", 0)
        ready = row.get("exchange_session_ready", 0)
        attempts = row.get("exchange_attempt_started", 0)
        row.update(nominal_contact_seconds=round(geometry[undirected], 3) if undirected in observed else None,
                   geometry_observed_seconds=round(observed[undirected], 3) if undirected in observed else None,
                   unique_acknowledged_bundle_ids=len(ids[key]) if files else None,
                   session_acquisition_fraction=ready / attempts if attempts else None,
                   unfinished_attempts_at_cutoff=max(0, attempts - finished),
                   failure_phases=dict(phases[key]))
        links[" -> ".join(key)] = row
    return {"schema_version": 1, "window": [start, end], "nominal_range_m": radius,
            "position_samples": samples, "trace_coverage": coverage, "links": links,
            "notes": ["Nominal geometry is sampled at 1s, not measured PHY connectivity.",
                      "Session acquisition includes reused TCP sessions, not a fresh connect success rate.",
                      "Bundle ACK evidence is retention, not application acceptance.",
                      "Missing or incomplete traces are not evidence of zero activity.",
                      "No temporal quorum reachability guarantee or contact-capacity estimate is inferred."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    result = analyze(args.run_dir)
    output = args.run_dir / "contact_diagnostics.json"
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(output)


if __name__ == "__main__":
    main()
