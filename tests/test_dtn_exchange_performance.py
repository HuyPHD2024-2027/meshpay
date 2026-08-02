import io
import json

from dtn.bundle import Bundle
from dtn.epidemic import EpidemicRouter
from dtn.prophet import ProphetRouter
from dtn.spray_and_wait import SprayAndWaitRouter


def _router(tmp_path, cls=EpidemicRouter, **kwargs):
    return cls(node="n1", store_path=tmp_path / cls.__name__, static_peers=[], **kwargs)


class _MemoryConnection:
    def __init__(self, messages):
        self.reader = io.StringIO("".join(json.dumps(message) + "\n" for message in messages))
        self.writer = io.StringIO()

    def settimeout(self, _timeout):
        return None

    def makefile(self, mode):
        return self.reader if "r" in mode else self.writer

    def close(self):
        return None


def test_incremental_summary_is_bounded_and_eventually_covers_store(tmp_path):
    router = _router(tmp_path, max_summary_ids=2)
    for index in range(5):
        router.store.save(Bundle.create("n1", "n2", {"index": index}))

    bundles, ids = router.store.snapshot()
    advertised = []
    for _ in range(3):
        summary = router._summary_message("n2", bundles, ids)
        assert len(summary["ids"]) <= 2
        advertised.extend(summary["ids"])

    assert set(advertised) == ids
    assert len(advertised) == len(set(advertised))


def test_peer_epoch_change_resets_incremental_inventory(tmp_path):
    router = _router(tmp_path)
    router._observe_peer_inventory("n2", {"epoch": "old", "ids": ["a", "b"]})
    assert router._observe_peer_inventory("n2", {"epoch": "old", "ids": ["c"]}) == {"a", "b", "c"}
    assert router._observe_peer_inventory("n2", {"epoch": "new", "ids": ["d"]}) == {"d"}


def test_exchange_byte_budget_keeps_first_oversized_bundle(tmp_path):
    router = _router(tmp_path, max_bytes_per_exchange=1024)
    first = Bundle.create("n1", "n2", {"blob": "x" * 4096})
    second = Bundle.create("n1", "n2", {"blob": "y" * 4096})
    assert router._bounded_bundles([first, second]) == [first]


def test_all_protocols_prioritise_direct_destination_without_payload_awareness(tmp_path):
    for cls in (EpidemicRouter, SprayAndWaitRouter, ProphetRouter):
        router = _router(tmp_path, cls=cls)
        relay = Bundle.create("n1", "n3", {"opaque": "relay"})
        direct = Bundle.create("n1", "n2", {"opaque": "direct"})
        router.store.save(relay)
        router.store.save(direct)
        if isinstance(router, ProphetRouter):
            router._peer_predictabilities["n2"] = {"n3": 1.0}
        selected = router.select_bundles_for_peer(set(), "n2")
        assert selected
        assert selected[0].bundle_id == direct.bundle_id


def test_server_connection_carries_multiple_exchange_cycles(tmp_path):
    router = _router(tmp_path)
    messages = []
    for _ in range(2):
        messages.append({
            "type": "summary",
            "node": "n2",
            "epoch": "peer-epoch",
            "ids": [],
            "routing": {},
        })
        messages.append({"type": "bundle_batch", "bundles": [], "ack_ids": []})
    conn = _MemoryConnection(messages)
    router._handle_incoming_exchange(conn, ("local", 0))
    output = [json.loads(line) for line in conn.writer.getvalue().splitlines()]
    assert [message["type"] for message in output] == [
        "summary", "bundle_batch", "exchange_ack",
        "summary", "bundle_batch", "exchange_ack",
    ]


def test_control_connection_accepts_multiple_injections(tmp_path):
    router = _router(tmp_path)
    messages = []
    for index in range(2):
        bundle = Bundle.create("n1", "n2", {"index": index})
        messages.append({"type": "inject", "bundle": bundle.to_dict()})
    conn = _MemoryConnection(messages)
    router._handle_control_socket_conn(conn)
    output = [json.loads(line) for line in conn.writer.getvalue().splitlines()]
    assert len(output) == 2
    assert all(message["type"] == "inject_ack" for message in output)
    assert all(message["stored"] is True for message in output)
