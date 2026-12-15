"""Conservative, per-run cleanup after independently verified extraction.

Only explicitly registered files inside a dedicated run directory may be
removed. The caller must validate retained scientific data and provide a
successful recomputation callback before cleanup begins.
"""

from __future__ import annotations

from dataclasses import dataclass
import gzip
import hashlib
import json
from pathlib import Path
import shutil
from typing import Callable


@dataclass(frozen=True)
class DiskState:
    free_bytes: int
    total_bytes: int
    level: str


def disk_state(path: Path, *, reserve_bytes: int = 10 * 1024**3,
               expected_next_bytes: int = 0) -> DiskState:
    usage = shutil.disk_usage(path)
    remaining = usage.free - expected_next_bytes
    ratio = remaining / usage.total
    level = "CRITICAL" if remaining < reserve_bytes or ratio < 0.10 else (
        "WARNING" if ratio <= 0.20 else "NORMAL")
    return DiskState(usage.free, usage.total, level)


def _inside(run_dir: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError("registered paths must be relative to the run directory")
    candidate = run_dir / path
    if candidate.is_symlink() or not candidate.resolve().is_relative_to(run_dir.resolve()):
        raise ValueError("registered path escapes the run directory")
    return candidate


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def cleanup_completed_run(run_dir: Path, *, required: list[str], disposable: list[str],
                          verify: Callable[[], bool], status: str,
                          diagnostics: list[str] | None = None) -> dict:
    """Compress diagnostics and delete only registered disposable files.

    A failed validation raises before any file is removed. Repeated calls are
    safe: a manifest records every completed step and retained hash.
    """
    run_dir = Path(run_dir).resolve()
    if not run_dir.is_dir() or status not in {"completed", "failed"}:
        raise ValueError("run directory and terminal status required")
    if (not required or set(required) & set(disposable)
            or set(required) & set(diagnostics or [])
            or set(disposable) & set(diagnostics or [])):
        raise ValueError("essential and disposable files must be disjoint")
    essential = {name: _inside(run_dir, name) for name in required}
    if any(not path.is_file() for path in essential.values()):
        raise ValueError("essential run artifact missing; cleanup refused")
    for name in disposable + (diagnostics or []):
        _inside(run_dir, name)
    if not verify():
        raise ValueError("scientific recomputation failed; cleanup refused")
    manifest_path = run_dir / "storage_manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {
        "status": status, "retained": {}, "compressed": {}, "deleted": []}
    if manifest["status"] != status:
        raise ValueError("terminal status changed")
    for name, path in essential.items():
        manifest["retained"][name] = {"bytes": path.stat().st_size, "sha256": _sha256(path)}
    def save() -> None:
        temporary = run_dir / "storage_manifest.json.tmp"
        temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        temporary.replace(manifest_path)
    save()
    for name in diagnostics or []:
        path = _inside(run_dir, name)
        if not path.is_file():
            continue
        target = _inside(run_dir, name + ".gz")
        if not target.exists():
            with path.open("rb") as source, gzip.open(target, "wb") as sink:
                shutil.copyfileobj(source, sink)
        with gzip.open(target, "rb") as source:
            if hashlib.sha256(source.read()).hexdigest() != _sha256(path):
                raise ValueError("diagnostic compression verification failed")
        manifest["compressed"][name] = {"archive": name + ".gz", "sha256": _sha256(target)}
        save()
        path.unlink()
        manifest["deleted"].append(name)
        save()
    for name in disposable:
        path = _inside(run_dir, name)
        if path.is_file():
            path.unlink()
            manifest["deleted"].append(name)
            save()
    return manifest


def compact_failed_router_traces(run_dir: Path) -> int:
    """Keep a failed run's router evidence, releasing space before retry."""
    status_path = run_dir / "btvn_run_status.json"
    if not status_path.is_file() or json.loads(status_path.read_text()).get("status") != "FAILED":
        return 0
    manifest_path = run_dir / "failed_run_compaction.json"
    manifest = (json.loads(manifest_path.read_text()) if manifest_path.exists()
                else {"saved_bytes": 0, "verified_archives": [],
                      "note": "output_hashes.json describes the original files; each uncompressed SHA-256 below identifies the preserved content"})
    saved = 0
    for source in sorted((run_dir / "traces").glob("router-*.jsonl")):
        archive = source.with_suffix(source.suffix + ".gz")
        temporary = source.with_suffix(source.suffix + ".gz.tmp")
        if archive.exists() or temporary.exists():
            raise RuntimeError(f"Refusing to overwrite an existing trace archive: {source}")
        digest = hashlib.sha256()
        with source.open("rb") as reader, gzip.open(temporary, "wb", compresslevel=5) as writer:
            for block in iter(lambda: reader.read(1024 * 1024), b""):
                digest.update(block)
                writer.write(block)
        verified = hashlib.sha256()
        with gzip.open(temporary, "rb") as reader:
            for block in iter(lambda: reader.read(1024 * 1024), b""):
                verified.update(block)
        if verified.digest() != digest.digest():
            temporary.unlink(missing_ok=True)
            raise RuntimeError(f"Trace compression verification failed: {source}")
        original_size = source.stat().st_size
        temporary.replace(archive)
        source.unlink()
        compressed_size = archive.stat().st_size
        saved += original_size - compressed_size
        manifest["saved_bytes"] += original_size - compressed_size
        manifest["verified_archives"].append({
            "original": source.name, "archive": archive.name,
            "original_bytes": original_size, "archive_bytes": compressed_size,
            "uncompressed_sha256": digest.hexdigest()})
        temp_manifest = manifest_path.with_suffix(".json.tmp")
        temp_manifest.write_text(json.dumps(manifest, indent=2) + "\n")
        temp_manifest.replace(manifest_path)
    return saved
