"""Step 15B.2. Preview by default. Sweep persistent storage caps at the selected offered load."""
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

from .icdcs2027 import LOADS, case, manifest
from .icdcs_load import PILOT, ROOT, MIN_FREE, summarize, write_json

LOAD_V1_BASE = "8854263537c8e1a90ffa4ec1c48533649572d375"
STORES = (0, 16, 32, 128, 512)
SEEDS = (30, 31, 32)


def plan(root: Path, rate: float = 1):
    rate = next(x for x in LOADS if x == rate)
    base = root / "results/icdcs27"
    for store in STORES:
        for seed in SEEDS:
            spec = case(seed, rate, store=store)
            reuse = store == 0
            dest = (base / "load-v1" / f"rate-{rate:g}" / f"seed-{seed}" if reuse else
                    base / "buffer-v1" / f"store-{store}" / f"seed-{seed}")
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
    allowed = {"meshpay/experiments/mobility/icdcs_buffer.py",
               "meshpay/experiments/mobility/icdcs_pilot.py"}
    changed = set(git("diff", "--name-only", LOAD_V1_BASE, "HEAD", "--",
                      "meshpay", "examples").splitlines())
    if changed - allowed:
        raise SystemExit(f"Benchmark differs from 15B.1: {sorted(changed - allowed)}")
    return git("rev-parse", "HEAD")


def verify_manifest(dest: Path, spec: dict, revision: str | None):
    saved = json.loads((dest / "manifest.json").read_text())
    expected = dict(spec, host=platform.node())
    if revision is not None:
        expected["revision"] = revision
    mismatch = [k for k, v in expected.items() if k not in saved or saved[k] != v]
    if mismatch:
        raise SystemExit(f"{dest}: incompatible manifest fields {mismatch}")


def save_summary(out: Path, results: list[dict]):
    results = sorted(results, key=lambda x: (x["store"], x["seed"]))
    write_json(out / "summary.json", results)
    tmp = out / "buffers.tmp"
    with tmp.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, [k for k in results[0] if k != "requester_counts"],
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results)
    tmp.replace(out / "buffers.csv")


def execute(out: Path, entries, resume: bool):
    revision = check_sources()
    results = []
    for reuse, dest, spec in sorted(entries, key=lambda item: not item[0]):
        marker = dest / "completed.json"
        finished_run = (dest / "run-0000/benchmark.json").is_file()
        if reuse or dest.exists():
            if not reuse and (not resume or (not marker.is_file() and not finished_run)):
                raise SystemExit(f"{dest}: existing or incomplete run. Inspect before retrying.")
            expected_rev = (PILOT if (spec["rate"], spec["seed"]) == (2, 30) else None) if reuse else (revision if marker.is_file() else None)
            verify_manifest(dest, spec, expected_rev)
            print("Rechecking", dest, flush=True)
        else:
            if check_sources() != revision:
                raise SystemExit("Revision changed during buffer calibration")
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
        result = dict(store=spec["store"], **summarize(dest, spec, reuse))
        if not reuse and not marker.exists():
            write_json(marker, result)
        results.append(result)
        save_summary(out, results)
        print(f"{len(results)}/{len(entries)} verified, store={spec['store']}, P60={result['p60']:.3f}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rate", type=float, choices=LOADS, default=1)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    entries = list(plan(ROOT, rate=args.rate))
    if args.resume and not args.run:
        parser.error("--resume requires --run")
    if not args.run:
        for reuse, dest, spec in entries:
            print("reuse" if reuse else "plan", dest, f"store={spec['store']}", spec["expected"], "requests")
        new_count = sum(1 for reuse, _, _ in entries if not reuse)
        print(f"{new_count} new runs, {new_count * 185} scheduled seconds plus setup and teardown")
        return
    if os.geteuid() != 0:
        parser.error("Mininet requires root")
    if not Path(entries[0][2]["environment"]["WMEDIUMD_DIR"]).is_dir():
        parser.error("Check WMEDIUMD_DIR")
    out = ROOT / "results/icdcs27/buffer-v1"
    if out.exists() and not args.resume:
        parser.error("Existing campaign. Inspect results before using --run --resume.")
    out.mkdir(parents=True, exist_ok=args.resume)
    with (out / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        execute(out, entries, args.resume)


if __name__ == "__main__":
    main()
