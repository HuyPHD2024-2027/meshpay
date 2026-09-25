from __future__ import annotations

import threading

from meshpay.cli.meshpay_cli import MeshPayRuntime
from meshpay.offline.weighted_quorum import WeightRegistry


def _transfer_payload(order_id: str) -> dict:
    return {
        "app": "meshpay.offline",
        "type": "transfer_order",
        "data": {"order_id": order_id, "sender": "sta1", "recipient": "sta2", "amount": 1},
    }


def _confirmation_payload(order_id: str) -> dict:
    return {
        "app": "meshpay.offline",
        "type": "confirmation_order",
        "data": {"order_id": order_id, "sender": "sta1", "recipient": "sta2"},
    }


def _batch_runtime():
    runtime = object.__new__(MeshPayRuntime)
    runtime._payload_batch_lock = threading.RLock()
    runtime._pending_payload_batches = {}
    runtime._payload_batch_bytes = {}
    runtime._payload_batch_timers = {}
    runtime.add_routing_hints = lambda payload: dict(payload)
    runtime.record_event = lambda _event: None
    injected = []
    runtime.inject_payload = lambda src, dst, payload: injected.append(("single", src, dst, payload))
    runtime.inject_payload_batch = lambda src, dst, payloads: injected.append(("batch", src, dst, payloads))
    return runtime, injected


def test_four_same_destination_transfers_share_one_physical_batch():
    runtime, injected = _batch_runtime()

    for index in range(4):
        runtime.enqueue_payload("sta1", "auth1", _transfer_payload(str(index)))

    assert len(injected) == 1
    kind, src, dst, payloads = injected[0]
    assert (kind, src, dst) == ("batch", "sta1", "auth1")
    assert [payload["data"]["order_id"] for payload in payloads] == ["0", "1", "2", "3"]


def test_four_same_destination_confirmations_share_one_physical_batch():
    runtime, injected = _batch_runtime()

    for index in range(4):
        runtime.enqueue_payload("sta1", "auth1", _confirmation_payload(str(index)))

    assert len(injected) == 1
    kind, src, dst, payloads = injected[0]
    assert (kind, src, dst) == ("batch", "sta1", "auth1")
    assert [payload["data"]["order_id"] for payload in payloads] == ["0", "1", "2", "3"]


def test_weight_registry_writes_only_at_epoch_rollover(tmp_path, monkeypatch):
    registry = WeightRegistry(tmp_path / "weights.json", ["auth1", "auth2", "auth3"], epoch_size=3)
    writes = []
    original_write = registry._write

    def counted_write(state):
        writes.append(int(state["current_epoch"]))
        original_write(state)

    monkeypatch.setattr(registry, "_write", counted_write)
    assert registry.initialize().epoch == 0
    assert writes == [0]

    registry.record_finalization("one", ["auth1", "auth2", "auth3"])
    registry.current_snapshot()
    registry.snapshot_for_epoch(0)
    assert writes == [0]

    registry.record_finalization("two", ["auth1", "auth2", "auth3"])
    registry.record_finalization("three", ["auth1", "auth2", "auth3"])
    assert registry.current_snapshot().epoch == 1
    assert writes == [0, 1]


def test_stake_and_performance_weight_allocation(tmp_path):
    stakes = {"auth1": 350, "auth2": 350, "auth3": 150, "auth4": 150}
    registry = WeightRegistry(
        tmp_path / "weights.json",
        ["auth1", "auth2", "auth3", "auth4"],
        epoch_size=2,
        max_power_share=0.45,
        stakes=stakes,
        baseline_factor=0.5,
    )
    s0 = registry.initialize()
    # At epoch 0 (no txs yet), power matches stake ratio
    assert s0.weight_for("auth1") == 350_000
    assert s0.weight_for("auth2") == 350_000
    assert s0.weight_for("auth3") == 150_000
    assert s0.weight_for("auth4") == 150_000

    # auth1 and auth2 finalize orders; auth3 and auth4 are silent
    registry.record_finalization("order1", ["auth1", "auth2"])
    registry.record_finalization("order2", ["auth1", "auth2"])

    s1 = registry.current_snapshot()
    assert s1.epoch == 1
    # Silent auth3 and auth4 drop in power due to performance penalty
    assert s1.weight_for("auth3") < 150_000
    assert s1.weight_for("auth4") < 150_000
    assert s1.weight_for("auth1") > 350_000
    assert s1.weight_for("auth2") > 350_000
    assert sum(s1.weights.values()) == 1_000_000

