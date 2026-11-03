"""Run reservation and provenance; execution success is not scientific validity."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import subprocess
import sys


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
    for directory in ("dtn", "attacks", "meshpay", "examples", "scripts"):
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
