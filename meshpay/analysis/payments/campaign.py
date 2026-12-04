from __future__ import annotations
from meshpay.paths import ROOT
"""Audit the Campaign T matrix from effective configs and retained payment events."""

import argparse
import csv
import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

from meshpay.experiments.liveness.load import compress_payment_trace
from meshpay.experiments.liveness.suite import (
    DEFAULT_BASELINE, ROOT, build_benchmark_config, build_campaign_specs, load_baseline_config,
)

CAMPAIGN = ROOT / "results/btvn_ax5_density_epidemic"
TR = "traces/payments.jsonl"


def read_json(path):
    return json.loads(path.read_text())


def audit(run, spec, seed, baseline):
    status = read_json(run / "btvn_run_status.json")
    if (status["status"], status["case_id"], status["seed"], status["exit_code"]) != (
        "PASS", spec.case_id, seed, 0
    ):
        raise ValueError("run status or identity mismatch")
    cfg = read_json(run / "benchmark_config.json")
    expected = build_benchmark_config(baseline, spec, run, seed).to_dict()
    mismatch = [key for key, value in expected.items() if cfg[key] != value]
    if mismatch:
        raise ValueError(f"effective configuration differs in {mismatch}")
    retained = read_json(run / "storage_manifest.json")["retained"][TR]
    trace = run / TR
    digest = hashlib.sha256()
    created, confirmed, returned = {}, {}, {}
    stop = submission_end = None
    kinds = (b'"payment_created"', b'"confirmation_created"', b'"runtime_stopped"',
             b'"signed_transfer_order_delivered_to_collector"', b'"payment_submission_finished"')
    with (trace.open("rb") if trace.exists() else gzip.open(str(trace) + ".gz", "rb")) as stream:
        for line in stream:
            digest.update(line)
            if not any(kind in line for kind in kinds):
                continue
            ev = json.loads(line)
            t = ev["time"]
            kind = ev["event"]
            if kind == "runtime_stopped":
                stop = t
            elif kind == "payment_submission_finished":
                submission_end = t
            elif kind == "payment_created":
                oid = ev["order_id"]
                if oid in created:
                    raise ValueError("duplicate creation")
                created[oid] = t
            elif kind == "confirmation_created":
                oid = ev["order_id"]
                confirmed[oid] = min(t, confirmed.get(oid, t))
            elif (kind == "signed_transfer_order_delivered_to_collector"
                  and ev["signature_valid"] and ev["matches_created_order"]):
                pair = (ev["order_id"], ev["authority"])
                returned[pair] = min(t, returned.get(pair, t))
    if digest.hexdigest() != retained["sha256"]:
        raise ValueError("trace digest differs from original")
    if not created or stop is None or submission_end is None:
        raise ValueError("missing creation, submission end, or runtime stop")
    timely = sum(0 <= t - created[oid] <= 60 for oid, t in confirmed.items())
    pairs = sum(0 <= t - created[oid] <= 60 for (oid, _), t in returned.items())
    metrics = read_json(run / "btvn_metrics.json")
    if (len(created), timely) != (metrics["n_created"], metrics["n_certified_60s"]):
        raise ValueError("payment counts disagree with stored metrics")
    # The benchmark finishes submission before entering its configured settle sleep.
    followup = min(stop, submission_end + cfg["settle_time"]) - max(created.values())
    if followup < 60:
        raise ValueError(f"last payment observed for {followup:.3f}s")
    return dict(metrics, status="verified", certified_percent=100 * timely / len(created),
                density_per_ha=(cfg["clients"] + cfg["authorities"]) * 10000 /
                               (cfg["area_width"] * cfg["area_height"]),
                signed_pairs_60s=pairs, possible_pairs=len(created) * cfg["authorities"],
                min_followup_s=followup, payment_trace_sha256=digest.hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=CAMPAIGN)
    parser.add_argument("--compress", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    baseline = load_baseline_config(DEFAULT_BASELINE)
    rows = []
    for spec in build_campaign_specs():
        if spec.campaign != "T":
            continue
        for seed in (20, 21, 22):
            run = root / "t" / f"{spec.case_id}_seed{seed}"
            row = dict(case_id=spec.case_id, seed=seed, clients=spec.clients,
                       authorities=spec.authorities, payment_rate=spec.payment_rate, status="missing")
            if run.exists():
                try:
                    row.update(audit(run, spec, seed, baseline))
                    if args.compress:
                        compress_payment_trace(run)
                except (OSError, KeyError, ValueError, EOFError) as exc:
                    row.update(status="invalid", error=str(exc))
            rows.append(row)
    with NamedTemporaryFile(mode="w", dir=root, delete=False, newline="") as output:
        writer = csv.DictWriter(output, sorted(set().union(*(row.keys() for row in rows))))
        writer.writeheader()
        writer.writerows(rows)
    Path(output.name).chmod(0o644)
    Path(output.name).replace(root / "campaign_t_per_seed.csv")
    counts = Counter(row["status"] for row in rows)
    print(dict(counts))
    return int(counts["verified"] != len(rows) or not rows)


if __name__ == "__main__":
    raise SystemExit(main())
