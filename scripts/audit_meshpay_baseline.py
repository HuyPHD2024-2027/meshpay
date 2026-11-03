#!/usr/bin/env python3
"""Record Gate 0 evidence without restoring deleted tests or starting Mininet.

This is an audit utility, not the conditional-liveness scientific validator.
Historical tests run unchanged against current code in a temporary directory.
Collection errors remain errors. No sudo, network cleanup, or plotting is invoked
by this utility; historical tests may themselves exercise plotting fixtures.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def capture(command: list[str], cwd: Path = ROOT, env=None) -> dict:
    result = subprocess.run(
        command, cwd=cwd, env=env, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False,
    )
    return {"command": command, "cwd": str(cwd), "exit_code": result.returncode,
            "output": result.stdout}


def save_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run_tests(directory: Path, output: Path, label: str, env: dict) -> dict:
    command = [sys.executable, "-m", "pytest", "tests", "-q", "--tb=short",
               "--continue-on-collection-errors", "--disable-warnings",
               f"--junitxml={output / (label + '.xml')}"]
    result = capture(command, cwd=directory, env=env)
    (output / (label + ".log")).write_text(result.pop("output"), encoding="utf-8")
    xml_path = output / (label + ".xml")
    if xml_path.exists():
        suites = list(ET.parse(xml_path).getroot().iter("testsuite"))
        result["counts"] = {key: sum(int(s.get(key, "0")) for s in suites)
                            for key in ("tests", "failures", "errors", "skipped")}
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--recover-head-tests", action="store_true",
                        help="Run HEAD test blobs in an isolated temporary view of current code.")
    parser.add_argument("--preflight-run", type=Path,
                        help="Also review a completed benign legacy run as Gate 0 evidence.")
    args = parser.parse_args()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=False)

    sha = capture(["git", "rev-parse", "HEAD"])["output"].strip()
    status = capture(["git", "status", "--porcelain=v1"])["output"]
    (output / "working_tree_status.txt").write_text(status, encoding="utf-8")
    versions = {}
    for name in ("pytest", "mininet", "mininet-wifi", "numpy", "matplotlib", "psutil"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    save_json(output / "environment.json", {
        "python": sys.version, "executable": sys.executable,
        "platform": platform.platform(), "uid": os.geteuid(), "versions": versions,
        "wmediumd": shutil.which("wmediumd"),
        "mac80211_hwsim_loaded": Path("/sys/module/mac80211_hwsim").exists(),
    })
    files = capture(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"])["output"].split("\0")
    source_hashes = {}
    for name in files:
        if name.endswith(".py") and name.startswith(("attacks/", "dtn/", "meshpay/", "scripts/", "examples/", "tests/")):
            path = ROOT / name
            source_hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    save_json(output / "source_hashes.json", source_hashes)
    env = dict(os.environ, PYTHONPATH=str(ROOT), MPLBACKEND="Agg",
               MPLCONFIGDIR=str(output / "mplconfig"))
    report = {"schema_version": 1, "commit": sha,
              "recorded_at": datetime.now(timezone.utc).isoformat(),
              "audit_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "scientific_results": False, "emulation": "NOT_RUN",
              "working_tree_tests": run_tests(ROOT, output, "working_tree_tests", env)}
    if args.recover_head_tests:
        names = capture(["git", "ls-tree", "-r", "--name-only", sha, "tests"])["output"].splitlines()
        with tempfile.TemporaryDirectory(prefix="meshpay-baseline-") as temporary:
            view = Path(temporary)
            recovered = view / "tests"
            recovered.mkdir()
            for name in names:
                target = view / name
                target.parent.mkdir(parents=True, exist_ok=True)
                blob = subprocess.check_output(["git", "show", f"{sha}:{name}"], cwd=ROOT)
                target.write_bytes(blob)
                archive = output / "head_tests" / name
                archive.parent.mkdir(parents=True, exist_ok=True)
                archive.write_bytes(blob)
            additional_tests = []
            for path in sorted((ROOT / "tests").rglob("*")):
                if not path.is_file() or path.is_symlink() or "__pycache__" in path.parts or path.suffix == ".pyc":
                    continue
                name = str(path.relative_to(ROOT))
                if name not in names:
                    target = view / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(path.read_bytes())
                    archive = output / "additional_tests" / name
                    archive.parent.mkdir(parents=True, exist_ok=True)
                    archive.write_bytes(path.read_bytes())
                    additional_tests.append(name)
            report["additional_test_files"] = additional_tests
            for child in ROOT.iterdir():
                if child.name not in {"tests", ".git"}:
                    (view / child.name).symlink_to(child, target_is_directory=child.is_dir())
            report["head_tests_against_working_tree"] = run_tests(view, output, "head_tests", env)
            report["head_test_count"] = len(names)
    report["software_baseline_status"] = (
        "PASS" if report["working_tree_tests"]["exit_code"] == 0
        and report.get("head_tests_against_working_tree", {"exit_code": 0})["exit_code"] == 0
        else "FAIL"
    )
    # A software pass cannot establish a transport-valid baseline.
    report["gate0_status"] = "INCOMPLETE"
    if args.preflight_run is not None:
        from meshpay.benchmark.preflight import review_preflight
        report["baseline_preflight"] = review_preflight(args.preflight_run)
        if report["software_baseline_status"] == "PASS" and report["baseline_preflight"]["preflight_status"] == "PASS":
            report["gate0_status"] = "PASS"
        report["gate0_scope"] = "Benign certification preflight only; not scientific eligibility or final E0 calibration."
    save_json(output / "baseline_report.json", report)
    hashes = {str(p.relative_to(output)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in output.rglob("*") if p.is_file()}
    save_json(output / "artifact_hashes.json", hashes)
    print(json.dumps(report, indent=2))
    return 0 if report["software_baseline_status"] == "PASS" and (
        args.preflight_run is None or report["gate0_status"] == "PASS"
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
