from experiments.paths import ROOT
"""Flushed payment events release memory while preserving log contents."""
import json
import threading
from meshpay.cli.meshpay_cli import MeshPayRuntime


def test_periodic_flush_releases_events_and_preserves_order(tmp_path):
    runtime = MeshPayRuntime.__new__(MeshPayRuntime)
    runtime.payment_log = tmp_path / "payment.log"
    runtime._log_lock = threading.RLock()
    runtime._payment_events = []
    runtime._payment_log_flushed = 0
    runtime._payment_log_flush_events = 10
    runtime.trace = None
    for sequence in range(103):
        runtime.record_event({"event": "test", "sequence": sequence})
        assert len(runtime._payment_events) < 10
    runtime.flush_payment_log()
    assert runtime._payment_events == []
    runtime.flush_payment_log()
    rows = [json.loads(line) for line in runtime.payment_log.read_text().splitlines()]
    assert [row["sequence"] for row in rows] == list(range(103))
