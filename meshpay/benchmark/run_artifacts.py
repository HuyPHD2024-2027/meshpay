"""Run reservation and provenance; execution success is not scientific validity."""

from __future__ import annotations

from dataclasses import MISSING, fields
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import subprocess
import sys

ROOT_DIR = Path(__file__).resolve().parents[2]


def write_new_json(path: Path, value: dict) -> None:
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def reserve_run(run_dir: Path, config: dict, *, root: Path, baseline_id: str, command: list[str], instrumentation: dict | None = None, purpose: str = "refactor_equivalence_preflight") -> dict:
    """Atomically reserve a fresh output directory; never remove old artifacts."""
    run_dir = Path(run_dir)
    # Serialize before reserving so malformed config does not leave an empty run.
    canonical = json.dumps(config, sort_keys=True, separators=(",", ":"), allow_nan=False)
    config = json.loads(canonical)
    root = Path(root)
    source_hashes = {}
    for directory in ("dtn", "attacks", "meshpay", "examples", "scripts", "analysis", "experiments"):
        for path in sorted((root / directory).rglob("*.py")):
            if not path.is_symlink():
                source_hashes[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    versions = {}
    for package in ("mininet", "mininet-wifi", "pytest"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    manifest = {
        "schema_version": 1, "purpose": purpose,
        "run_id": run_dir.name, "matched_baseline_id": baseline_id,
        "reserved_at": datetime.now(timezone.utc).isoformat(), "command": list(command),
        "configuration_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
        "legacy_seed": config.get("seed"),
        "independent_subsystem_seeds": None,
        "source_commit": revision.stdout.strip() if revision.returncode == 0 else None,
        "source_hashes": source_hashes, "python": sys.version,
        "platform": platform.platform(), "versions": versions,
        "scientific_validation": "NOT_IMPLEMENTED",
    }
    if {"routing", "medium", "clients", "authorities"} <= config.keys():
        from dataclasses import fields
        from meshpay.benchmark.normalized_config import resolve_legacy_transport
        from meshpay.benchmark.payment_config import MeshPayBenchmarkConfig
        values = {field.name: config[field.name] for field in fields(MeshPayBenchmarkConfig)}
        values["log_dir"] = Path(values["log_dir"])
        if values["byzantine_config"] is not None:
            values["byzantine_config"] = Path(values["byzantine_config"])
        resolved = MeshPayBenchmarkConfig(**values)
        resolved.validate()
        manifest["resolved_legacy_transport"] = resolve_legacy_transport(resolved).to_dict()
    if instrumentation is not None:
        manifest["instrumentation"] = json.loads(json.dumps(instrumentation, allow_nan=False))
    run_dir.mkdir(parents=True, exist_ok=False)
    write_new_json(run_dir / "requested_config.json", config)
    write_new_json(run_dir / "manifest.json", manifest)
    return manifest


def output_hashes(run_dir: Path) -> dict[str, str]:
    return {str(path.relative_to(run_dir)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(Path(run_dir).rglob("*")) if path.is_file() and not path.is_symlink()}


def replay_command(baseline_config: dict, run_dir: Path) -> list[str]:
    """Replay resolved legacy fields, with cleanup disabled in the reserved run."""
    from meshpay.benchmark.payment_config import MeshPayBenchmarkConfig

    command = [sys.executable, str(ROOT_DIR / "examples/meshpay_benchmark.py")]
    bool_flags = {"no_mobility": "--no-mobility", "plot": "--plot", "keep_debug_logs": "--keep-debug-logs"}
    for field in fields(MeshPayBenchmarkConfig):
        name = field.name
        if name in {"log_dir", "clean", "run_fingerprint"}:
            continue
        value = baseline_config.get(name, field.default if field.default is not MISSING else None)
        if name in bool_flags:
            if value:
                command.append(bool_flags[name])
        elif value is not None:
            command.extend(["--" + name.replace("_", "-"),
                            ",".join(map(str, value)) if isinstance(value, (tuple, list)) else str(value)])
    command.extend(["--no-clean", "--log-dir", str(run_dir)])
    return command


def failure_reason(exit_code: int | None, launcher_error: str | None, console_log: Path) -> str | None:
    """Surface worker failures as well as launch/timeout errors in run_status."""
    if launcher_error:
        return launcher_error
    if exit_code == 0:
        return None
    try:
        lines = console_log.read_text(encoding="utf-8", errors="replace").splitlines()
        detail = next((line.strip() for line in reversed(lines) if line.strip()), "no console output")
    except OSError:
        detail = "console output unavailable"
    return f"benchmark exited with code {exit_code}: {detail[:1000]}"
