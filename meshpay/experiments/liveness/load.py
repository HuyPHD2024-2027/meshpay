from __future__ import annotations
from meshpay.paths import ROOT
"""Inventory the focused BTVN load sweep and run its benign emulations.

python3 -m meshpay.experiments.liveness.load inventory
sudo python3 -m meshpay.experiments.liveness.load pilot
sudo python3 -m meshpay.experiments.liveness.load benign
"""
import argparse
import csv
import gzip
import hashlib
import shutil
import tempfile
from dataclasses import replace
import json
import os
from pathlib import Path

from meshpay.experiments.liveness import suite

ROOT = suite.ROOT / "results/btvn_load_stress"
RATES = (0.5, 1, 2, 5)
SEEDS = (20, 21, 22)


def matrix():
    for seed in SEEDS:
        for name, changes in (
            ("medium", {}), ("low", dict(min_velocity=0.5, max_velocity=2)),
            ("high", dict(min_velocity=8, max_velocity=12)),
            ("mixed", dict(mobility_profile="mixed_bimodal", min_velocity=0.5, max_velocity=12)),
            ("store16", dict(max_store_bundles=16)),
            ("exchange2", dict(max_bundles_per_exchange=2)),
            ("tight", dict(max_store_bundles=16, max_bundles_per_exchange=2)),
            ("medium_random", {}), ("medium_top", {}),
            ("tight_random", dict(max_store_bundles=16, max_bundles_per_exchange=2)),
            ("tight_top", dict(max_store_bundles=16, max_bundles_per_exchange=2)),
        ):
            for rate in RATES:
                tag = str(rate).replace(".", "p")
                spec = suite.BtvnCaseSpec(f"{name}_r{tag}", "stress", name, duration=360,
                                          routing="epidemic", payment_rate=rate, **changes)
                if "_" in name:
                    capacity, placement = name.split("_")
                    spec = replace(spec, attack="relay", relay_policy="drop_all", relay_count=4,
                                   relay_selection={"random": "random", "top": "top_centrality"}[placement],
                                   control_case_id=f"{capacity}_r{tag}")
                yield seed, spec


def directory(root, seed, spec):
    return root / "stress" / f"{spec.case_id}_seed{seed}"


def inventory(root):
    rows = []
    for seed, spec in matrix():
        path = directory(root, seed, spec)
        status = "INCOMPLETE" if path.exists() else "UNSTARTED"
        reason = ""
        record = path / "btvn_run_status.json"
        if record.exists():
            try:
                data = json.loads(record.read_text())
                status, reason = data["status"], data.get("error") or ""
            except (ValueError, KeyError) as exc:
                status, reason = "INVALID_STATUS", str(exc)
        rows.append(dict(seed=seed, case=spec.case_id, rate=spec.payment_rate,
                         profile=spec.mobility_profile, min_speed=spec.min_velocity,
                         max_speed=spec.max_velocity, store=spec.max_store_bundles,
                         exchange=spec.max_bundles_per_exchange, placement=spec.relay_selection,
                         relays=spec.relay_count, control=spec.control_case_id or "",
                         status=status, error=reason, run_dir=str(path)))
    root.mkdir(parents=True, exist_ok=True)
    with (root / "inventory.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    return rows


def pilot_transport_failed(path):
    metrics_file = path / "btvn_metrics.json"
    if not metrics_file.exists():
        return False
    metrics = json.loads(metrics_file.read_text())
    return metrics.get("dtn_exchanges_ok") == 0 and metrics.get("n_to_deliveries") == 0


def working_space(root, rate):
    # Prefer a successful pilot at the same or next higher offered rate.
    for pilot_rate in RATES:
        if pilot_rate < rate:
            continue
        tag = str(pilot_rate).replace(".", "p")
        path = root / "stress" / f"medium_r{tag}_seed20"
        samples = path / "host_resources.jsonl"
        if samples.exists() and not pilot_transport_failed(path):
            free = [json.loads(line)["disk_free_bytes"] for line in samples.read_text().splitlines()]
            if free:
                return max(560 * 1024**2, free[0] - min(free))
    return 560 * 1024**2


def compress_failed_attempt_logs(root):
    """Compress raw logs from failed runs while preserving their contents."""
    candidates = list((root / "stress").glob("*/btvn_run_status.json"))
    candidates += list((root.parent / f"{root.name}_archives" / "stress").glob(
        "*/btvn_run_status.json"
    ))
    saved = 0
    for status_file in candidates:
        try:
            status = json.loads(status_file.read_text())
        except (OSError, ValueError):
            continue
        if status.get("status") not in {"FAILED", "FAIL"}:
            continue
        for source in status_file.parent.rglob("*"):
            if not source.is_file() or source.suffix not in {".jsonl", ".log"}:
                continue
            target = source.with_name(source.name + ".gz")
            if target.exists():
                continue
            temporary = target.with_name(target.name + ".tmp")
            digest = hashlib.sha256()
            with source.open("rb") as plain, gzip.open(temporary, "wb", compresslevel=1) as archive:
                for block in iter(lambda: plain.read(1024 * 1024), b""):
                    digest.update(block)
                    archive.write(block)
            decoded = hashlib.sha256()
            with gzip.open(temporary, "rb") as archive:
                for block in iter(lambda: archive.read(1024 * 1024), b""):
                    decoded.update(block)
            if decoded.digest() != digest.digest():
                temporary.unlink()
                raise ValueError(f"Compressed log failed verification: {source}")
            temporary.replace(target)
            saved += source.stat().st_size - target.stat().st_size
            source.unlink()
    return saved


def compress_payment_trace(path):
    """Keep a verified gzip copy of a completed run's payment trace."""
    name = "traces/payments.jsonl"
    source = path / name
    archive = path / (name + ".gz")
    if not source.exists():
        if archive.is_file():
            return 0
        raise FileNotFoundError(source)
    manifest = path / "storage_manifest.json"
    record = json.loads(manifest.read_text())
    if record["status"] != "completed":
        raise ValueError(f"{path}: missing completed storage manifest")
    expected = record["retained"][name]["sha256"]
    with tempfile.TemporaryDirectory(dir=path) as scratch:
        scratch = Path(scratch)
        candidate = archive if archive.exists() else scratch / "payments.gz"
        if candidate != archive:
            with source.open("rb") as src, gzip.open(candidate, "wb", compresslevel=1) as dest:
                shutil.copyfileobj(src, dest, length=1024 * 1024)
        with gzip.open(candidate, "rb") as decoded, source.open("rb") as plain:
            if any(hashlib.file_digest(stream, "sha256").hexdigest() != expected
                   for stream in (decoded, plain)):
                raise ValueError(f"{path}: payment trace checksum mismatch")
        with candidate.open("rb") as compressed:
            digest = hashlib.file_digest(compressed, "sha256").hexdigest()
        saved = source.stat().st_size - candidate.stat().st_size
        if candidate != archive:
            candidate.chmod(source.stat().st_mode & 0o777)
            candidate.replace(archive)
        record["compressed"][name] = {"archive": name + ".gz", "sha256": digest}
        updated = scratch / "storage_manifest.json"
        updated.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        updated.chmod(manifest.stat().st_mode & 0o777)
        updated.replace(manifest)
        source.unlink()
    return saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("inventory", "pilot", "benign", "byzantine"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--compress-payments", action="store_true",
                        help="Verify and gzip payment traces for passing runs during resume")
    parser.add_argument("--max-new-runs", type=int,
                        help="Run a bounded batch with a per-run peak-space check")
    args = parser.parse_args()
    if args.max_new_runs is not None and args.max_new_runs < 1:
        parser.error("--max-new-runs must be positive")
    root = args.root.resolve()
    rows = inventory(root)
    if args.action == "inventory":
        return
    if os.geteuid():
        parser.error("real Mininet-WiFi emulation requires root")
    recovered = compress_failed_attempt_logs(root)
    if recovered:
        print(f"Compressed failed-attempt logs: recovered {recovered / 1024**3:.2f} GiB", flush=True)
    cfg = suite.load_baseline_config(suite.DEFAULT_BASELINE)
    for _seed, _spec in matrix():
        suite.SPEC_LOOKUP.setdefault(_spec.case_id, _spec)
    started = 0
    for seed, spec in matrix():
        pilot = seed == 20 and spec.description == "medium"
        if args.action == "byzantine":
            if spec.attack == "none":
                continue
        elif spec.attack != "none" or (args.action == "pilot" and not pilot):
            continue
        path = directory(root, seed, spec)
        retry = pilot and pilot_transport_failed(path)
        passed = suite._case_passed(path, spec)
        if not passed or retry:
            peak = working_space(root, spec.payment_rate)
            if suite.disk_state(root, expected_next_bytes=peak).level == "CRITICAL":
                raise SystemExit(f"Paused before {path.name}: expected peak {peak / 1024**3:.2f} GiB exceeds available space above reserve")
            if (spec.attack != "none" and spec.payment_rate == 5
                    and suite.memory_available_bytes() < 6 * 1024**3):
                raise SystemExit(
                    f"Paused before {path.name}: high-load relay reruns need at least "
                    "6 GiB available memory at start, based on the two failed attempts"
                )
            started += 1
        result = suite.execute_case(spec, seed, root, cfg, channel=36, skip_existing=not retry,
                                    retain_router_traces=spec.description in ("medium", "tight"))
        rows = inventory(root)
        if result["status"] not in {"PASS", "SKIPPED_PASS"}:
            raise SystemExit(f"{path}: {result['status']}")
        if args.compress_payments:
            saved = compress_payment_trace(path)
            if saved:
                print(f"{path.name}: recovered {saved / 1024**2:.1f} MiB", flush=True)
        if pilot:
            from meshpay.analysis.payments.liveness import observe
            observed = observe(path)
            metrics = json.loads((path / "btvn_metrics.json").read_text())
            size = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
            print(json.dumps(dict(case=spec.case_id, created=observed["created"],
                                  achieved_tps=observed["created"]/spec.duration,
                                  timely=observed["certified"], retained_bytes=size,
                                  cpu_p95=metrics.get("host_cpu_utilization_p95_pct"),
                                  host_load=metrics.get("host_load1_mean"))), flush=True)
            if not observed["created"] or not observed["complete"] or metrics.get("host_cpu_utilization_p95_pct") is None:
                raise SystemExit("Pilot evidence incomplete")
            if pilot_transport_failed(path):
                raise SystemExit(f"{path.name}: zero completed exchanges and zero authority deliveries")
            if spec.payment_rate == 5:
                remaining = sum(row["status"] != "PASS" for row in rows)
                estimate = size * remaining
                print(f"High-load projection for {remaining} remaining runs: {estimate} bytes")
                if args.max_new_runs is None and suite.disk_state(root, expected_next_bytes=estimate).level == "CRITICAL":
                    raise SystemExit("Projected campaign exceeds the storage reserve")
        if started == args.max_new_runs:
            print(f"Batch complete: {started} new runs", flush=True)
            return


if __name__ == "__main__":
    main()
