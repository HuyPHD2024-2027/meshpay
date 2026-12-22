"""Step 15B.1. Preview by default. Launch only the 17 remaining honest probes."""
import argparse
import csv
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from .icdcs2027 import cases, manifest
from .icdcs_audit import records
from .icdcs_pilot import review

PILOT = "f9508a923406cc6cf99db9408c1f840d9ef47eaf"
ROOT = Path(__file__).resolve().parents[3]
MIN_FREE = 2 * 1024**3


def write_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2) + "\n")
    tmp.replace(path)


def plan(root):
    base = root / "results/icdcs27"
    for spec in cases("pilot"):
        seed, rate = spec["seed"], spec["rate"]
        reuse = (rate, seed) == (2, 30)
        dest = (base / "pilot-2-seed30" if reuse else
                base / "load-v1" / f"rate-{rate:g}" / f"seed-{seed}")
        item = manifest(dest, 0, spec)
        item["command"][0] = sys.executable
        item["environment"] = dict(item["environment"], WMEDIUMD_DIR=os.environ.get(
            "WMEDIUMD_DIR", str(root.parent / "wmediumd")))
        yield reuse, dest, item


def git(*args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", "-c", f"safe.directory={ROOT}", *args],
        cwd=ROOT, text=True).strip()


def check_sources():
    if git("status", "--porcelain", "--", "meshpay", "examples"):
        raise SystemExit("Local benchmark changes detected. Inspect git status first.")
    allowed = {"meshpay/experiments/mobility/icdcs_pilot.py",
               "meshpay/experiments/mobility/icdcs_load.py"}
    changed = set(git("diff", "--name-only", PILOT, "HEAD", "--",
                      "meshpay", "examples").splitlines())
    if changed - allowed:
        raise SystemExit(f"Benchmark differs from pilot: {sorted(changed - allowed)}")
    return git("rev-parse", "HEAD")


def verify_manifest(dest, spec, revision):
    saved = json.loads((dest / "manifest.json").read_text())
    expected = dict(spec, revision=revision, host=platform.node())
    mismatch = [k for k, v in expected.items() if k not in saved or saved[k] != v]
    if mismatch:
        raise SystemExit(f"{dest}: incompatible manifest fields {mismatch}")


def breakdown(folder, rows):
    """Count distinct request recipients by deadline and separate return shortfalls."""
    receipts = {r["order_id"]: set() for r in rows}
    start = json.loads((folder / "benchmark.json").read_text())["timing"]["started_at"]
    issued = {r["order_id"]: start + r["created_s"] for r in rows}
    for e in records(folder / "traces/payments.jsonl"):
        if e["event"] == "transfer_order_delivered_to_authority":
            oid = e["order_id"]
            if oid in issued and 0 <= e["time"] - issued[oid] <= 60:
                receipts[oid].add(e["node"])
    hosts = {}
    for r in rows:
        counts = hosts.setdefault(r["host"], dict(created=0, on_time=0,
                                  fewer_than_six_recipients=0, other_misses=0))
        counts["created"] += 1
        if r["deadlines"][60]["success"]:
            counts["on_time"] += 1
        elif len(receipts[r["order_id"]]) < 6:
            counts["fewer_than_six_recipients"] += 1
        else:
            counts["other_misses"] += 1
    return hosts


def summarize(dest, spec, reuse):
    folder = dest / "run-0000"
    result = review(folder, spec, include_rows=True)
    rows = result.pop("requests")
    if result["issues"]:
        raise SystemExit(f"{dest}: {result['issues']}. Preserve artifacts and investigate.")
    hosts = breakdown(folder, rows)
    bins = result["certifications_per_10s"]
    return dict(rate=spec["rate"], seed=spec["seed"], reused=reuse,
                created=len(rows), deadline_hits=result["deadline_hits"],
                p60=result["deadline_hits"] / len(rows), certified=sum(bins),
                accepted=result["accepted"], certified_tps=sum(bins) / 180,
                tail_tps=result["last_30s_injection_certified_tps"],
                pending_90=result["pending_every_10s"][8],
                pending_120=result["pending_every_10s"][11],
                pending_180=result["pending_every_10s"][-1],
                requester_counts=hosts, source=str(dest))


def save_summary(out, results):
    results = sorted(results, key=lambda x: (x["rate"], x["seed"]))
    write_json(out / "summary.json", results)
    tmp = out / "rates.tmp"
    with tmp.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, [k for k in results[0] if k != "requester_counts"],
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results)
    tmp.replace(out / "rates.csv")


def execute(out, entries, resume):
    revision = check_sources()
    results = []
    # Re-audit the immutable pilot before starting a new process.
    for reuse, dest, spec in sorted(entries, key=lambda item: not item[0]):
        marker = dest / "completed.json"
        if reuse or dest.exists():
            if not reuse and (not resume or not marker.is_file()):
                raise SystemExit(f"{dest}: existing or incomplete run. Inspect before retrying.")
            verify_manifest(dest, spec, PILOT if reuse else revision)
            print("Rechecking", dest, flush=True)
        else:
            if check_sources() != revision:
                raise SystemExit("Revision changed during calibration")
            free = shutil.disk_usage(out).free
            if free < MIN_FREE:
                raise SystemExit("Less than 2 GiB free. Free space and use --run --resume.")
            dest.mkdir(parents=True, exist_ok=False)
            write_json(dest / "manifest.json", dict(spec, host=platform.node(),
                       revision=revision, free_bytes=free,
                       start_utc=datetime.now(timezone.utc).isoformat()))
            print("Launching", dest, flush=True)
            with (dest / "console.log").open("x") as log:
                subprocess.run(spec["command"], cwd=ROOT, check=True,
                               env={**os.environ, **spec["environment"]},
                               stdout=log, stderr=subprocess.STDOUT)
        result = summarize(dest, spec, reuse)
        if not reuse and not marker.exists():
            write_json(marker, result)
        results.append(result)
        save_summary(out, results)
        print(f"{len(results)}/18 verified, P60={result['p60']:.3f}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    entries = list(plan(ROOT))
    if args.resume and not args.run:
        parser.error("--resume requires --run")
    if not args.run:
        for reuse, dest, spec in entries:
            print("reuse" if reuse else "plan", dest, spec["expected"], "requests")
        print("17 new runs, 3145 scheduled seconds plus setup and teardown")
        return
    if os.geteuid() != 0:
        parser.error("Mininet requires root")
    if not Path(entries[0][2]["environment"]["WMEDIUMD_DIR"]).is_dir():
        parser.error("Check WMEDIUMD_DIR")
    out = ROOT / "results/icdcs27/load-v1"
    if out.exists() and not args.resume:
        parser.error("Existing campaign. Inspect results before using --run --resume.")
    out.mkdir(parents=True, exist_ok=args.resume)
    with (out / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        execute(out, entries, args.resume)


if __name__ == "__main__":
    main()
