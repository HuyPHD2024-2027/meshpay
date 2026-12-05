"""Lossless final-result archives. Never discard an unverified experiment."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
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
    parser.add_argument("--apply", action="store_true", help="Create and verify archives")
    parser.add_argument("--remove-originals", action="store_true", help="Remove originals only after verification")
    args = parser.parse_args()
    root = args.root.resolve()
    if args.remove_originals and not args.apply:
        parser.error("--remove-originals requires --apply")
    if not root.is_dir():
        parser.error("Results directory does not exist")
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
            print("Verified:", archive(p, remove=args.remove_originals))


if __name__ == "__main__":
    main()
