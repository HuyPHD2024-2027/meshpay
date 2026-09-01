"""Stable experiment identities for matrix resume and comparison safety."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def _digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def file_hash(path: str | None) -> str | None:
    if not path:
        return None
    candidate = Path(path)
    if not candidate.is_file():
        return f"unavailable:{candidate.name}"
    return hashlib.sha256(candidate.read_bytes()).hexdigest()


def fingerprints(spec: Any) -> tuple[str, str]:
    """Return (comparison, full-run) fingerprints without output identity."""
    raw = dict(vars(spec))
    raw.pop("run_index", None)
    raw.pop("profile", None)
    raw.pop("save_model_dir", None)
    speed = raw.pop("speed")
    raw["min_velocity"] = speed.min_velocity
    raw["max_velocity"] = speed.max_velocity
    comparison = dict(raw)
    for key in ("routing", "learning_mode", "load_model_dir", "learning_byte_fraction"):
        comparison.pop(key, None)
    comparison_id = _digest(comparison)
    full = dict(raw)
    full["comparison_fingerprint"] = comparison_id
    full["load_model_hash"] = file_hash(getattr(spec, "load_model_dir", None))
    return comparison_id, _digest(full)
