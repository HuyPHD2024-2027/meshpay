"""Explicit, append-only observational tracing with a validated common envelope."""

from __future__ import annotations

from dataclasses import dataclass
import gzip
import json
import math
from pathlib import Path
import threading
import time
from uuid import uuid4


ROLES = {"user", "authority", "relay", "coordinator", "unknown"}


@dataclass(frozen=True)
class TraceContext:
    scenario_id: str
    seed: int
    node: str
    node_role: str
    source: str

    def __post_init__(self):
        if not self.scenario_id or not self.node or not self.source or self.node_role not in ROLES:
            raise ValueError("invalid trace context")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise ValueError("trace seed must be an integer")


def validate_envelope(event: dict) -> None:
    if not isinstance(event, dict) or type(event.get("schema_version")) is not int or event["schema_version"] != 1:
        raise ValueError("unsupported trace event schema")
    for field in ("event_id", "producer_id", "scenario_id", "node", "event", "source"):
        if not isinstance(event.get(field), str) or not event[field]:
            raise ValueError(f"{field} must be a nonempty string")
    for field, minimum in (("seed", None), ("event_sequence", 1), ("monotonic_ns", 0)):
        value = event.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or (minimum is not None and value < minimum):
            raise ValueError(f"invalid integer trace field: {field}")
    timestamp = event.get("time")
    if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp):
        raise ValueError("trace time must be finite")
    if event.get("node_role") not in ROLES:
        raise ValueError("unknown trace node role")


class EventWriter:
    def __init__(self, path: Path, context: TraceContext):
        self.path, self.context = Path(path), context
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Router traces can be large in long epidemic runs. A .gz path opts in
        # to streaming compression while keeping the same event envelope.
        self._stream = (gzip.open(self.path, "xt", encoding="utf-8")
                        if self.path.suffix == ".gz" else
                        self.path.open("x", encoding="utf-8", buffering=1))
        self._lock = threading.RLock()
        self.producer_id = uuid4().hex
        self.sequence = 0

    def emit(self, event: dict) -> dict:
        with self._lock:
            record = dict(event)
            emitted_at = time.time()
            record.setdefault("time", emitted_at)
            record["emitted_at"] = emitted_at
            record.setdefault("node", self.context.node)
            record.setdefault("node_role", self.context.node_role)
            record.update(schema_version=1, scenario_id=self.context.scenario_id,
                          seed=self.context.seed, source=self.context.source,
                          producer_id=self.producer_id, event_sequence=self.sequence + 1,
                          event_id=f"{self.producer_id}:{self.sequence + 1}", monotonic_ns=time.monotonic_ns())
            validate_envelope(record)
            wire = json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False)
            self._stream.write(wire + "\n")
            self.sequence += 1
            return record

    def close(self):
        with self._lock:
            self._stream.close()


def read_traces(paths: list[Path]) -> list[dict]:
    events, ids, sequences, clocks = [], set(), {}, {}
    for path in paths:
        with Path(path).open(encoding="utf-8") as stream:
            for number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    if not line.endswith("\n"):
                        raise ValueError("unterminated trace record")
                    event = json.loads(line)
                    validate_envelope(event)
                    if event["event_id"] in ids:
                        raise ValueError("duplicate event ID")
                    producer = event["producer_id"]
                    if event["event_sequence"] != sequences.get(producer, 0) + 1:
                        raise ValueError("missing, duplicate or reordered producer sequence")
                    if event["monotonic_ns"] < clocks.get(producer, 0):
                        raise ValueError("producer monotonic clock moved backwards")
                    ids.add(event["event_id"])
                    sequences[producer] = event["event_sequence"]
                    clocks[producer] = event["monotonic_ns"]
                    events.append(event)
                except (ValueError, TypeError) as exc:
                    raise ValueError(f"{path}:{number}: {exc}") from exc
    return events
