from __future__ import annotations
from meshpay.paths import ROOT

import gzip
import json

from meshpay.telemetry.tracing import EventWriter, TraceContext
from meshpay.experiments.liveness.suite import _read_router_events, _read_router_events_status
from meshpay.experiments.common.storage import compact_failed_router_traces


def test_streamed_router_trace_remains_readable_for_metrics(tmp_path):
    trace = tmp_path / "traces/router-sta1.jsonl.gz"
    writer = EventWriter(trace, TraceContext("tplus", 20, "sta1", "user", "router"))
    writer.emit({"event": "exchange", "exchange_duration_ms": 4})
    writer.close()

    assert _read_router_events(tmp_path, "sta1")[0]["exchange_duration_ms"] == 4


def test_router_trace_with_missing_gzip_footer_keeps_complete_records(tmp_path):
    trace = tmp_path / "traces/router-sta1.jsonl.gz"
    writer = EventWriter(trace, TraceContext("tplus", 20, "sta1", "user", "router"))
    writer.emit({"event": "exchange", "exchange_duration_ms": 4})
    writer.close()
    trace.write_bytes(trace.read_bytes()[:-8])

    events, complete = _read_router_events_status(tmp_path, "sta1")

    assert not complete
    assert [event["exchange_duration_ms"] for event in events] == [4]


def test_failed_router_trace_is_verified_and_compacted(tmp_path):
    traces = tmp_path / "traces"
    traces.mkdir()
    source = traces / "router-sta1.jsonl"
    original = (json.dumps({"event": "exchange", "value": "repeated" * 100}) + "\n") * 100
    source.write_text(original)
    (tmp_path / "btvn_run_status.json").write_text(json.dumps({"status": "FAILED"}))

    saved = compact_failed_router_traces(tmp_path)

    assert saved > 0
    assert not source.exists()
    with gzip.open(str(source) + ".gz", "rt") as stream:
        assert stream.read() == original
    assert json.loads((tmp_path / "failed_run_compaction.json").read_text())["saved_bytes"] == saved
