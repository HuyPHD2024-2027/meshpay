"""Verified summary archives, with optional full trace retention."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
from pathlib import PurePosixPath
import subprocess
import tarfile
import tempfile


def digest(stream):
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(chunk)
    return h.hexdigest()


def inventory(root):
    result = {}
    for p in sorted(root.rglob("*")):
        mode = p.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            raise ValueError(f"Unsupported special file or symlink: {p}")
        with p.open("rb") as stream:
            result[p.relative_to(root).as_posix()] = digest(stream)
    return result


SUMMARY_FILES = {
    "benchmark.json", "benchmark.csv", "benchmark_config.json",
    "requested_config.json", "manifest.json", "radio_provenance.json",
    "instrumentation_config.json", "wmediumd_stats.json", "byzantine_safety.json",
    "phase0_status.json", "phase1_status.json", "run_status.json",
    "phase0_report.json", "phase0_runs.csv", "phase0_groups.csv",
    "phase0_provenance.json", "phase0_excluded_originals.csv", "SHA256SUMS",
    "phase1_report.json", "phase1_summary.csv", "summary.json", "summary.csv",
    "analytical_reference.json", "quorum_diagnostics.json", "contact_diagnostics.json",
}


def retain_summary(name):
    p = PurePosixPath(name)
    if any(part in {"traces", "stores", "radio_sidecars", "phase1_handshakes"} for part in p.parts):
        return False
    return (p.name in SUMMARY_FILES or p.suffix.lower() in {".pdf", ".png", ".svg", ".md"}
            or (p.suffix.lower() in {".json", ".csv"} and
                (p.name.startswith(("phase0_", "phase1_")) or
                 any(part.startswith(("analysis", "phase0_full_analysis")) for part in p.parts[:-1]))))


def verify_summary(path, expected):
    actual = {}
    with tarfile.open(path, "r:gz") as tar:
        for member in tar:
            if not member.isfile() or member.name in actual:
                raise ValueError("Unexpected or duplicate archive member")
            with tar.extractfile(member) as stream:
                actual[member.name] = digest(stream)
    if actual != expected:
        raise ValueError("Summary archive verification failed")


def summary_archive(root, *, remove=False):
    """Keep final reports, figures and provenance; discard raw only after verification."""
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Expected a real run directory")
    root = root.resolve()
    target = root.with_name(root.name + ".tar.gz")
    expected = {}
    selected = []
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            raise ValueError(f"Unexpected symlink: {p}")
        if p.is_file() and retain_summary(p.relative_to(root).as_posix()):
            selected.append(p)
    if not any(p.name in {"benchmark.json", "phase0_report.json", "phase1_report.json", "summary.json"} for p in selected):
        raise ValueError("No final report; original retained")
    fd, name = tempfile.mkstemp(dir=root.parent, suffix=".tmp")
    os.close(fd)
    temp = Path(name)
    try:
        with tarfile.open(temp, "w:gz", compresslevel=3) as tar:
            for p in selected:
                key = root.name + "/" + p.relative_to(root).as_posix()
                with p.open("rb") as stream:
                    expected[key] = digest(stream)
                tar.add(p, arcname=key, recursive=False)
        verify_summary(temp, expected)
        for p in selected:
            with p.open("rb") as stream:
                if digest(stream) != expected[root.name + "/" + p.relative_to(root).as_posix()]:
                    raise ValueError("Summary changed during archival")
        os.link(temp, target)
        if remove:
            shutil.rmtree(root)
        return target
    finally:
        temp.unlink(missing_ok=True)


def shrink_archive(source):
    """Stream an existing archive to a verified summary archive, without extraction."""
    source = Path(source)
    if source.is_symlink() or not source.is_file() or not source.name.endswith(".tar.gz"):
        raise ValueError("Expected a regular .tar.gz archive")
    target = source.with_name(source.name[:-7] + "_summary.tar.gz")
    expected = {}
    fd, name = tempfile.mkstemp(dir=source.parent, suffix=".tmp")
    os.close(fd)
    temp = Path(name)
    try:
        with tarfile.open(source, "r|gz") as old, tarfile.open(temp, "w:gz", compresslevel=3) as new:
            for member in old:
                if not member.isfile() or not retain_summary(member.name):
                    continue
                p = PurePosixPath(member.name)
                if p.is_absolute() or ".." in p.parts or member.name in expected:
                    raise ValueError("Unsafe or duplicate archive member")
                # Spool one selected report at a time, never extract raw traces.
                with tempfile.SpooledTemporaryFile(max_size=8*1024*1024) as spool:
                    with old.extractfile(member) as stream:
                        shutil.copyfileobj(stream, spool)
                    spool.seek(0)
                    expected[member.name] = digest(spool)
                    spool.seek(0)
                    new.addfile(member, spool)
        if not any(PurePosixPath(k).name in {"benchmark.json", "phase0_report.json", "phase1_report.json", "summary.json"} for k in expected):
            raise ValueError("No final report; original retained")
        verify_summary(temp, expected)
        os.link(temp, target)
        return target
    finally:
        temp.unlink(missing_ok=True)


def archive(root, *, remove=False):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Expected a real run directory")
    root = root.resolve()
    target = root.with_name(root.name + ".tar.gz")
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    before = inventory(root)
    if not before:
        raise ValueError("Empty run")
    fd, name = tempfile.mkstemp(prefix="." + root.name + ".", suffix=".tmp", dir=root.parent)
    os.close(fd)
    temp = Path(name)
    try:
        with tarfile.open(temp, "w:gz", compresslevel=3) as tar:
            tar.add(root, arcname=root.name, recursive=True)
        actual = {}
        with tarfile.open(temp, "r:gz") as tar:
            for member in tar:
                if member.isdir():
                    continue
                if not member.isfile() or not member.name.startswith(root.name + "/"):
                    raise ValueError("Unexpected archive member")
                key = member.name[len(root.name)+1:]
                if key in actual:
                    raise ValueError("Duplicate archive member")
                with tar.extractfile(member) as stream:
                    actual[key] = digest(stream)
        if actual != before or inventory(root) != before:
            raise ValueError("Archive verification failed or source changed")
        # Atomic publication without replacing an existing archive.
        os.link(temp, target)
        if remove:
            shutil.rmtree(root)
        return target
    finally:
        temp.unlink(missing_ok=True)


def completed_campaign(root):
    """Recognize only explicit, successful Phase 1 reports; other runs require selection."""
    try:
        rows = json.loads((root / "analysis/phase1_report.json").read_text())
        if not isinstance(rows, list) or not rows:
            return False
        cases = {r["run_id"] for r in rows}
        if len(cases) != len(rows) or not cases <= {"static2", "mobile2", "mobile_low"}:
            return False
        actual = {p.name for p in root.iterdir() if p.is_dir() and p.name != "analysis"}
        return actual == cases and all(
            r.get("status") == "observed" and r.get("baseline_comparable") is True
            and json.loads((root/r["run_id"]/"phase1_status.json").read_text()).get("exit_code") == 0
            for r in rows)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("results"))
    parser.add_argument("--run", action="append", default=[], help="Explicit relative directory of a finished run; repeatable")
    parser.add_argument("--execute", nargs=argparse.REMAINDER, help="Run a command with {result_dir} placeholder, then archive on successful completion")
    parser.add_argument("--full", action="store_true", help="Retain all raw traces instead of summaries")
    parser.add_argument("--shrink", type=Path, action="append", default=[], help="Convert existing archive to a separate verified summary archive")
    parser.add_argument("--apply", action="store_true", help="Create and verify archives")
    parser.add_argument("--remove-originals", action="store_true", help="Remove originals only after verification")
    args = parser.parse_args()
    root = args.root.resolve()
    if args.remove_originals and not args.apply:
        parser.error("--remove-originals requires --apply")
    if args.shrink:
        for source in args.shrink:
            print("Verified summary:" if args.apply else "DRY RUN:", shrink_archive(source) if args.apply else source)
        return
    pack = archive if args.full else summary_archive
    if not root.is_dir():
        parser.error("Results directory does not exist")
    if args.execute is not None:
        if len(args.run) != 1 or not args.execute or not any("{result_dir}" in a for a in args.execute):
            parser.error("--execute requires one --run and a command containing {result_dir}")
        target = root / args.run[0]
        if target.resolve().parent != root or target.exists() or target.is_symlink() or target.with_name(target.name+".tar.gz").exists():
            parser.error("Choose a fresh immediate child of --root")
        command = [a.replace("{result_dir}", str(target)) for a in args.execute]
        subprocess.run(command, check=True)
        if not (target/"benchmark.json").is_file():
            raise SystemExit("No benchmark.json; original results preserved")
        report = json.loads((target/"benchmark.json").read_text())
        if not isinstance(report, dict) or not {"payment_metrics","timing"} <= report.keys():
            raise SystemExit("Invalid benchmark report; original results preserved")
        print("Final result:", pack(target, remove=True))
        return
    if args.run:
        selected = []
        for name in args.run:
            p = root / name
            if p.is_symlink() or p.resolve().parent != root or not p.is_dir():
                parser.error("Select a real immediate child of --root: " + name)
            selected.append(p)
    else:
        selected = [p for p in sorted(root.iterdir()) if not p.is_symlink()
                    and p.is_dir() and completed_campaign(p)]
        for p in sorted(root.iterdir()):
            if p.is_dir() and p not in selected:
                print("SKIP (not verified completed Phase 1 campaign):", p)
    for p in dict.fromkeys(selected):
        print(("ARCHIVE" if args.apply else "DRY RUN"), p, "->", p.with_name(p.name+".tar.gz"))
        if args.apply:
            print("Verified:", pack(p, remove=args.remove_originals))


if __name__ == "__main__":
    main()
