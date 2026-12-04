"""Legacy log compatibility plus strict, non-imputing audit readers."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    """Preserve the old metrics reader: missing/invalid lines are ignored."""
    if not path.exists():
        return []
    records = []
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def validate_event(event: dict) -> None:
    """Validate the legacy envelope; this is not the Gate 2 event schema."""
    if not isinstance(event.get("event"), str) or not event["event"]:
        raise ValueError("event must have a nonempty event name")
    timestamp = event.get("time")
    if isinstance(timestamp, bool) or not isinstance(timestamp, (float, int)) or not math.isfinite(timestamp):
        raise ValueError("event time must be a finite number")


def read_jsonl_strict(path: Path, *, events: bool = False) -> list[dict]:
    """Reject missing files, corrupt JSON, nonobjects and malformed envelopes."""
    records = []
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise ValueError("record must be a JSON object")
                if events:
                    validate_event(record)
            except (ValueError, TypeError) as exc:
                raise ValueError(f"{path}:{number}: {exc}") from exc
            records.append(record)
    return records
