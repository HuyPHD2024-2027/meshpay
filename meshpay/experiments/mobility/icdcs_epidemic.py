"""Phase 1 confirmatory non-QAE (Vanilla Epidemic) campaign. Preview by default."""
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

from .icdcs2027 import CLIENTS, case, manifest
from .icdcs_audit import audit, records
from .icdcs_load import ROOT, MIN_FREE, breakdown, write_json

RATE = 1
BLOCKS = ("honest", "sensitivity", "relay", "joint")


def _rank_busiest_relays(honest_store0_dir: Path) -> list[str]:
    """Rank all 16 clients by prior transit forwarding counts (station ID breaks ties)."""
    counts = dict.fromkeys(CLIENTS, 0)
    traces_dir = honest_store0_dir / "run-0000/traces"
    for client in CLIENTS:
        path = traces_dir / f"router-{client}.jsonl.gz"
        if not path.is_file():
            path = traces_dir / f"router-{client}.jsonl"
        if not path.is_file():
            continue
        for event in records(path):
            if event.get("event") in {"received", "delivered"} and event.get("src") != client and event.get("dst") != client:
                counts[client] += 1
    return sorted(CLIENTS, key=lambda c: (-counts[c], c))


def plan_entries(root: Path, block: str):
    """Yield (block_name, tag, dest, spec_builder_fn) without touching disk."""
    out = root / "results/icdcs27/epidemic-core-v1"
    selected = BLOCKS if block == "all" else (block,)

    if "honest" in selected:
        for store in (0, 128, 16):
            for seed in range(20, 30):
                spec = case(seed, RATE, speed="low", exchange=64, store=store)
                dest = out / "honest" / f"store-{store}" / f"seed-{seed}"
                yield "honest", f"store={store}", dest, (lambda s=spec: s)

    if "sensitivity" in selected:
        for tag, speed, exchange in (("ex2", "low", 2), ("med", "medium", 64)):
            for seed in range(20, 25):
                spec = case(seed, RATE, speed=speed, exchange=exchange, store=128)
                dest = out / "sensitivity" / tag / f"seed-{seed}"
                yield "sensitivity", f"{tag},store=128", dest, (lambda s=spec: s)

    if "relay" in selected:
        for k in (2, 4, 8):
            for seed in range(20, 25):
                spec = case(seed, RATE, speed="low", exchange=64, store=128, k=k)
                dest = out / "relay" / f"random-k{k}" / f"seed-{seed}"
                yield "relay", f"random,k={k},store=128", dest, (lambda s=spec: s)
        for k in (2, 4):
            for seed in range(20, 25):
                dest = out / "relay" / f"busiest-k{k}" / f"seed-{seed}"
                def _build_busiest(s=seed, kk=k, base=out):
                    ranking = _rank_busiest_relays(base / "honest/store-0" / f"seed-{s}")
                    return case(s, RATE, speed="low", exchange=64, store=128, k=kk, ranking=ranking)
                yield "relay", f"busiest,k={k},store=128", dest, _build_busiest

    if "joint" in selected:
        for a, k in ((2, 0), (2, 4), (3, 0)):
            for seed in range(20, 25):
                spec = case(seed, RATE, speed="low", exchange=64, store=128, a=a, k=k)
                dest = out / "joint" / f"a{a}-k{k}" / f"seed-{seed}"
                yield "joint", f"a={a},k={k},store=128", dest, (lambda s=spec: s)


def git(*args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", "-c", f"safe.directory={ROOT}", *args],
        cwd=ROOT, text=True).strip()


def check_sources():
    if git("status", "--porcelain", "--", "meshpay", "examples"):
        raise SystemExit("Local benchmark changes detected. Commit or clean before running.")
    return git("rev-parse", "HEAD")


def summarize_run(block_name: str, tag: str, dest: Path, spec: dict) -> dict:
    folder = dest / "run-0000"
    res = audit(folder, spec)
    if res["issues"]:
        raise SystemExit(f"{dest}: audit issues {res['issues']}. Preserve artifacts and investigate.")
    rows = res.pop("requests")
    bins = res["certifications_per_10s"]
    hosts = breakdown(folder, rows)
    lt6 = sum(v["fewer_than_six_recipients"] for v in hosts.values())
    oth = sum(v["other_misses"] for v in hosts.values())
    deadline_hits = sum(bool(r["deadlines"][60] and r["deadlines"][60]["success"]) for r in rows)
    accepted = sum(bool(r["accepted"]) for r in rows)
    return {
        "block": block_name,
        "tag": tag,
        "seed": spec["seed"],
        "rate": spec["rate"],
        "speed": spec["speed"],
        "exchange": spec["exchange"],
        "store": spec["store"],
        "a": len(spec["validators"]),
        "k": len(spec["relays"]),
        "placement": spec["placement"],
        "created": len(rows),
        "deadline_hits": deadline_hits,
        "p60": deadline_hits / len(rows),
        "certified": sum(bins),
        "accepted": accepted,
        "certified_tps": sum(bins) / 180,
        "misses_lt6": lt6,
        "misses_other": oth,
        "source": str(dest),
    }


def save_summary(out: Path, results: list[dict]) -> None:
    write_json(out / "summary.json", results)
    if not results:
        return
    tmp = out / "results.tmp"
    with tmp.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)
    tmp.replace(out / "results.csv")


def execute(out: Path, entries: list, resume: bool) -> None:
    revision = check_sources()
    results = []
    for idx, (block_name, tag, dest, spec_fn) in enumerate(entries, 1):
        spec = spec_fn()
        marker = dest / "completed.json"
        finished_run = (dest / "run-0000/benchmark.json").is_file()
        if dest.exists():
            if not resume or (not marker.is_file() and not finished_run):
                raise SystemExit(f"{dest}: existing or incomplete run. Inspect before retrying.")
            print("Rechecking", dest, flush=True)
        else:
            if check_sources() != revision:
                raise SystemExit("Revision changed during campaign")
            free = shutil.disk_usage(out).free
            if free < MIN_FREE:
                raise SystemExit("Less than 2 GiB free. Free space and use --run --resume.")
            dest.mkdir(parents=True, exist_ok=False)
            run_spec = manifest(dest, 0, spec)
            run_spec["command"][0] = sys.executable
            run_spec["environment"] = dict(
                run_spec["environment"],
                WMEDIUMD_DIR=os.environ.get("WMEDIUMD_DIR", str(ROOT.parent / "wmediumd")),
            )
            write_json(dest / "manifest.json", dict(
                run_spec, host=platform.node(), revision=revision,
                free_bytes=free, start_utc=datetime.now(timezone.utc).isoformat(),
            ))
            print(f"[{idx}/{len(entries)}] Launching {block_name}/{tag} seed={spec['seed']}", flush=True)
            with (dest / "console.log").open("x") as log:
                subprocess.run(
                    run_spec["command"], cwd=ROOT, check=True,
                    env={**os.environ, **run_spec["environment"]},
                    stdout=log, stderr=subprocess.STDOUT,
                )
        row = summarize_run(block_name, tag, dest, spec)
        if not marker.exists():
            write_json(marker, row)
        results.append(row)
        save_summary(out, results)
        print(f"{len(results)}/{len(entries)} verified ({block_name} {tag} seed={spec['seed']}): P60={row['p60']:.3f}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--block", choices=[*BLOCKS, "all"], default="all")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    entries = list(plan_entries(ROOT, args.block))
    if args.resume and not args.run:
        parser.error("--resume requires --run")
    if not args.run:
        for block_name, tag, dest, _ in entries:
            print(f"plan [{block_name}] {tag} -> {dest}")
        print(f"{len(entries)} runs, {len(entries) * 185} scheduled seconds (~{len(entries) * 210 / 3600:.1f} h with overhead)")
        return
    if os.geteuid() != 0:
        parser.error("Mininet requires root")
    wmediumd_dir = os.environ.get("WMEDIUMD_DIR", str(ROOT.parent / "wmediumd"))
    if not Path(wmediumd_dir).is_dir():
        parser.error("Check WMEDIUMD_DIR")
    out = ROOT / "results/icdcs27/epidemic-core-v1"
    if out.exists() and not args.resume:
        parser.error("Existing campaign. Inspect results before using --run --resume.")
    out.mkdir(parents=True, exist_ok=True)
    with (out / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        execute(out, entries, args.resume)


if __name__ == "__main__":
    main()
