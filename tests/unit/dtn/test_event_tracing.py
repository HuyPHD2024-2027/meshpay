from __future__ import annotations
from meshpay.paths import ROOT

from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from meshpay.telemetry.tracing import EventWriter, TraceContext, read_traces


def test_append_trace_is_complete_under_concurrent_writers(tmp_path):
    path = tmp_path / "trace.jsonl"
    context = TraceContext("benign", 20, "sta1", "user", "runtime")
    writer = EventWriter(path, context)
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(lambda i: writer.emit({"event": "observed", "value": i}), range(40)))
    writer.close()
    events = read_traces([path])
    assert len({e["event_id"] for e in events}) == len(events) == 40
    assert {e["value"] for e in events} == set(range(40))
    with pytest.raises(FileExistsError):
        EventWriter(path, context)


@pytest.mark.parametrize("fault", ["duplicate", "sequence_gap", "clock_reverse", "nan_time"])
def test_trace_validation_rejects_lost_or_corrupted_evidence(tmp_path, fault):
    path = tmp_path / "trace.jsonl"
    writer = EventWriter(path, TraceContext("test", 20, "a", "relay", "router"))
    writer.emit({"event": "first"})
    writer.emit({"event": "second"})
    writer.close()
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    if fault == "duplicate":
        lines[1] = lines[0]
    elif fault == "sequence_gap":
        lines[1]["event_sequence"] = 3
    elif fault == "clock_reverse":
        lines[1]["monotonic_ns"] = 0
    else:
        lines[1]["time"] = float("nan")
    path.write_text("".join(json.dumps(e) + "\n" for e in lines))
    with pytest.raises(ValueError):
        read_traces([path])
