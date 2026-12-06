from __future__ import annotations
from meshpay.paths import ROOT

import io
import json

from meshpay.dtn.bundle import Bundle
from meshpay.dtn.routing.epidemic import EpidemicRouter
from meshpay.dtn.router import _decode_message
from meshpay.dtn.routing.spray_and_wait import DEFAULT_INITIAL_COPIES, SprayAndWaitRouter
from meshpay.telemetry.tracing import read_traces


def test_tracing_preserves_spray_copy_allocation_and_default_wire_message(tmp_path):
    plain = SprayAndWaitRouter("payer", tmp_path / "plain")
    traced = SprayAndWaitRouter("payer", tmp_path / "traced", trace_file=tmp_path / "router.jsonl",
                                trace_scenario="unit-fixture", trace_seed=20, trace_role="user")
    bundle = Bundle.create("payer", "authority", {"opaque": "unchanged"})
    for router in (plain, traced):
        router.store.save(bundle)
    frames = []
    for router in (plain, traced):
        selected = router.select_bundles_for_peer(set(), "relay")
        frames.append(router._bundles_to_batch(selected, "relay"))
        assert router._copies[bundle.bundle_id] == DEFAULT_INITIAL_COPIES // 2
    exchange_id = frames[1].pop("observation_exchange_id")
    assert frames[0] == frames[1]
    traced.trace.acknowledge("relay", exchange_id, [bundle.bundle_id])
    traced.trace.writer.close()
    events = read_traces([tmp_path / "router.jsonl"])
    assert any(e["event"] == "bundle_forward_succeeded" for e in events)
    contacts = [e for e in events if e["event"] == "contact_ended"]
    assert contacts[0]["contact_layer"] == "transport" and contacts[0]["physical_one_hop_verified"] is False
    assert contacts[0]["acknowledged_payload_bytes"] == bundle.size_bytes
    assert contacts[0]["achieved_payload_goodput_bytes_per_second"] > 0
    assert contacts[0]["measurement_basis"] == "peer_acknowledged_bundle_payload_over_exchange_window"


def test_actual_server_exchange_correlates_trace_acknowledgement(tmp_path):
    path = tmp_path / "router.jsonl"
    router = EpidemicRouter("a", tmp_path / "store", trace_file=path, trace_role="relay")
    bundle = Bundle.create("a", "b", {"opaque": "payload"})
    router.store.save(bundle)
    class CapturingWriter(io.StringIO):
        captured = None

        def close(self):
            if not self.closed:
                self.captured = self.getvalue()
            super().close()

    writer = CapturingWriter()

    class Reader:
        stage = 0
        closed = False

        def close(self):
            self.closed = True

        def readline(self):
            self.stage += 1
            if self.stage == 1:
                return json.dumps({"type": "summary", "node": "b", "epoch": "peer", "ids": [], "routing": {}}) + "\n"
            if self.stage == 2:
                batch = _decode_message(writer.getvalue().splitlines()[-1])
                return json.dumps({"type": "bundle_batch", "bundles": [], "ack_ids": [bundle.bundle_id],
                                   "observation_ack_exchange_id": batch["observation_exchange_id"],
                                   "observation_exchange_id": "peer-observation"}) + "\n"
            return ""

    reader = Reader()

    class Connection:
        closed = False

        def settimeout(self, value): pass
        def makefile(self, mode): return reader if "r" in mode else writer
        def close(self): self.closed = True

    conn = Connection()
    assert router._incoming_exchange_slots.acquire(blocking=False)
    router._handle_incoming_exchange(conn, ("127.0.0.1", 1234))
    assert writer.closed and reader.closed and conn.closed
    assert writer.captured is not None
    messages = [_decode_message(line) for line in writer.captured.splitlines()]
    ack = next(message for message in messages if message.get("type") == "exchange_ack")
    assert ack["observation_exchange_id"] == "peer-observation"
    router.trace.writer.close()
    events = read_traces([path])
    assert [e["bundle_id"] for e in events if e["event"] == "bundle_forward_succeeded"] == [bundle.bundle_id]


def test_expiry_duplicate_and_unconfirmed_exchange_are_observed(tmp_path):
    path = tmp_path / "router.jsonl"
    router = EpidemicRouter("a", tmp_path / "store", trace_file=path, trace_role="relay")
    bundle = Bundle.create("source", "destination", {})
    assert router.remember_bundle(bundle)
    assert not router.remember_bundle(bundle)
    router.trace.begin_batch("b", [bundle])
    router.trace.fail_pending("connection_lost", peer="b")
    bundle.created_at -= bundle.ttl + 1
    router.store.snapshot()
    router.trace.writer.close()
    events = read_traces([path])
    assert any(e["event"] == "bundle_dropped" and e["reason"] == "duplicate_bundle" for e in events)
    assert any(e["event"] == "bundle_expired" for e in events)
    assert any(e["event"] == "bundle_forward_failed" and e["delivery_outcome"] == "unknown_without_ack" for e in events)
    failed_contact = next(e for e in events if e["event"] == "contact_ended")
    assert failed_contact["acknowledged_payload_bytes"] is None
