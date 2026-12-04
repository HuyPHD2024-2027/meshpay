import json
from meshpay.experiments.benchmark.contact_diagnostics import analyze


def test_contact_layers_are_distinct(tmp_path):
    (tmp_path / "benchmark.json").write_text(json.dumps({
        "timing": {"started_at": 1, "ended_at": 4}, "config": {"node_range": 30}}))
    positions = [{"time": t, "positions": {"a": [0, 0, 0], "b": [d, 0, 0]}}
                 for t, d in [(1, 10), (2, 10), (3, 40), (4, 40)]]
    (tmp_path / "positions.jsonl").write_text("\n".join(map(json.dumps, positions)) + "\n")
    traces = tmp_path / "traces"
    traces.mkdir()
    events = [{"time": 2, "node": "a", "peer": "b", "event": kind, **extra}
              for kind, extra in [
                  ("peer_reply_received", {}),
                  ("exchange_attempt_started", {}),
                  ("exchange_session_ready", {}),
                  ("bundle_forward_succeeded", {"bundle_id": "x"}),
                  ("bundle_forward_succeeded", {"bundle_id": "x"}),
                  ("exchange_attempt_finished", {"success": True}),
              ]]
    events.append({"event": "trace_ended", "time": 5})
    (traces / "router-a.jsonl").write_text("\n".join(map(json.dumps, events)) + "\n")
    result = analyze(tmp_path)
    forward = result["links"]["a -> b"]
    reverse = result["links"]["b -> a"]
    assert forward["nominal_contact_seconds"] == reverse["nominal_contact_seconds"] == 2
    assert forward["session_acquisition_fraction"] == 1
    assert forward["unique_acknowledged_bundle_ids"] == 1
    assert reverse["session_acquisition_fraction"] is None
    assert result["trace_coverage"]["router-a.jsonl"]["complete"]
