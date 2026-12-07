from __future__ import annotations
from meshpay.paths import ROOT

import threading
import time
import json
from types import SimpleNamespace

from meshpay.dtn.router import DTNRouter
from meshpay.experiments.liveness.suite import BtvnCaseSpec, _cleanup_btvn_run, _read_router_events, build_campaign_specs
from meshpay.experiments.liveness.diagnostics import diagnostic_spec


class FakeConnection:
    def __init__(self):
        self.closed = False

    def setsockopt(self, *_args):
        pass

    def settimeout(self, *_args):
        pass

    def makefile(self, _mode):
        return FakeConnection()

    def close(self):
        self.closed = True


def test_slow_peer_connect_does_not_block_another_peer(tmp_path, monkeypatch):
    router = DTNRouter("a", tmp_path)
    started = threading.Event()
    release = threading.Event()
    results = {}

    def connect(address, timeout):
        if address[0] == "10.0.0.1":
            started.set()
            assert release.wait(2)
        return FakeConnection()

    monkeypatch.setattr("meshpay.dtn.router.socket.create_connection", connect)
    slow = threading.Thread(target=lambda: results.setdefault("slow", router._peer_session("slow", "10.0.0.1", 7)))
    slow.start()
    assert started.wait(1)
    fast = threading.Thread(target=lambda: results.setdefault("fast", router._peer_session("fast", "10.0.0.2", 7)))
    fast.start()
    fast.join(0.5)
    try:
        assert not fast.is_alive(), "unrelated connect waited on the slow peer's session lock"
    finally:
        release.set()
        slow.join(2)
        fast.join(2)
    router._drop_peer_session("slow", "10.0.0.1", 7)
    router._drop_peer_session("fast", "10.0.0.2", 7)


def test_same_peer_connection_race_keeps_one_session(tmp_path, monkeypatch):
    router = DTNRouter("a", tmp_path)
    barrier = threading.Barrier(2)
    connections = []
    results = []

    def connect(_address, timeout):
        conn = FakeConnection()
        connections.append(conn)
        barrier.wait(timeout=2)
        return conn

    monkeypatch.setattr("meshpay.dtn.router.socket.create_connection", connect)
    workers = [threading.Thread(target=lambda: results.append(router._peer_session("b", "10.0.0.2", 7)))
               for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(2)
    assert all(not worker.is_alive() for worker in workers)
    assert len(router._peer_sessions) == 1
    assert results[0] is results[1]
    assert sum(conn.closed for conn in connections) == 1
    router._drop_peer_session("b", "10.0.0.2", 7)


def test_expired_adhoc_peer_is_removed_and_can_be_rediscovered(tmp_path, monkeypatch):
    router = DTNRouter("a", tmp_path, discovery_interval=2.0)
    events = []
    monkeypatch.setattr(router, "record_event", events.append)
    router.peers.update({"old": "10.0.0.1", "fresh": "10.0.0.2"})
    router._adhoc_peer_last_seen.update({"old": 10.0, "fresh": 16.0})
    assert router._fresh_adhoc_peers(now=20.0) == {"fresh": "10.0.0.2"}
    assert events[0]["event"] == "adhoc_peer_expired"
    monkeypatch.setattr("meshpay.dtn.router.time.time", lambda: 21.0)
    monkeypatch.setattr(router, "_start_exchange_thread", lambda *_args, **_kwargs: True)
    router._handle_discovery_message({"type": "peer", "node": "old", "exchange_port": 7}, ("10.0.0.1", 1), None)
    assert router._fresh_adhoc_peers(now=21.0)["old"] == "10.0.0.1"


def test_scheduled_outbound_threads_are_bounded(tmp_path, monkeypatch):
    router = DTNRouter("a", tmp_path, max_parallel_exchanges=2)
    entered = threading.Event()
    release = threading.Event()
    count = 0
    mu = threading.Lock()

    def exchange(*_args, **_kwargs):
        nonlocal count
        with mu:
            count += 1
            if count == 2:
                entered.set()
        release.wait(2)

    monkeypatch.setattr(router, "exchange_with_peer", exchange)
    assert router._start_exchange_thread("b", "10.0.0.2", 7)
    assert router._start_exchange_thread("c", "10.0.0.3", 7)
    assert entered.wait(1)
    assert not router._start_exchange_thread("d", "10.0.0.4", 7)
    assert not router._start_exchange_thread("b", "10.0.0.2", 7)
    release.set()
    for _ in range(100):
        if not router._scheduled_peers:
            break
        time.sleep(0.01)
    assert not router._scheduled_peers


def test_push_rotates_direct_peers_before_relay_peers(tmp_path, monkeypatch):
    router = DTNRouter("a", tmp_path)
    seen = []
    clock = [1.0]
    monkeypatch.setattr("meshpay.dtn.router.time.monotonic", lambda: clock[0])
    monkeypatch.setattr(router.store, "all", lambda: [SimpleNamespace(dst="b"), SimpleNamespace(dst="c")])
    monkeypatch.setattr(router, "_start_exchange_thread", lambda peer, *_args, **_kwargs: seen.append(peer))
    peers = {name: f"10.0.0.{i}" for i, name in enumerate(("b", "c", "d"), 1)}
    router._push_new_bundle_to_peers(peers)
    router._push_new_bundle_to_peers(peers)
    assert router._adhoc_push_pending
    clock[0] += 0.2
    router._push_new_bundle_to_peers(peers)
    assert seen == ["b", "c", "d", "c", "b", "d"]


def test_push_skips_full_slots_and_retries_when_available(tmp_path, monkeypatch):
    router = DTNRouter("a", tmp_path, max_parallel_exchanges=1)
    seen = []
    monkeypatch.setattr(router.store, "all", lambda: [])
    monkeypatch.setattr(router, "_start_exchange_thread", lambda peer, *_args, **_kwargs: seen.append(peer))
    assert router._schedule_slots.acquire(blocking=False)
    router._push_new_bundle_to_peers({"b": "10.0.0.2"})
    assert router._adhoc_push_pending and not seen
    router._schedule_slots.release()
    router._push_new_bundle_to_peers({"b": "10.0.0.2"})
    assert seen == ["b"]


def test_push_reserves_a_relay_candidate_with_many_direct_peers(tmp_path, monkeypatch):
    router = DTNRouter("a", tmp_path, max_parallel_exchanges=4)
    seen = []
    monkeypatch.setattr(router.store, "all", lambda: [SimpleNamespace(dst=x) for x in "bcdef"])
    monkeypatch.setattr(router, "_start_exchange_thread", lambda peer, *_args, **_kwargs: seen.append(peer))
    router._push_new_bundle_to_peers({x: f"10.0.0.{i}" for i, x in enumerate("bcdefg", 1)})
    assert seen[:4] == ["b", "c", "d", "g"]


def test_retention_compresses_router_traces_without_changing_campaigns(tmp_path, monkeypatch):
    specs = build_campaign_specs()
    assert len([spec for spec in specs if spec.campaign == "T"]) == 72
    assert {spec.campaign for spec in specs} == {"M", "C", "B", "X", "S", "T"}
    captured = {}

    def cleanup(_run_dir, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("meshpay.experiments.liveness.suite.cleanup_completed_run", cleanup)
    spec = BtvnCaseSpec("test", "D", "test", clients=1, authorities=1)
    _cleanup_btvn_run(tmp_path, spec, retain_router_traces=True)
    assert "traces/router-sta1.jsonl" in captured["diagnostics"]
    assert "traces/router-sta1.jsonl" not in captured["disposable"]


def test_diagnostic_cases_match_campaign_t_settings():
    t_specs = [spec for spec in build_campaign_specs() if spec.campaign == "T"]
    assert t_specs
    baseline_t = t_specs[0]
    for pair in ("20c8a", "30c12a"):
        diagnostic = diagnostic_spec(pair)
        assert diagnostic.duration == baseline_t.duration
        assert diagnostic.warmup == baseline_t.warmup
        assert diagnostic.settle_time == baseline_t.settle_time
        assert diagnostic.max_store_bundles == baseline_t.max_store_bundles
        assert diagnostic.max_bundles_per_exchange == baseline_t.max_bundles_per_exchange
        assert diagnostic.area_width == baseline_t.area_width
        assert diagnostic.area_height == baseline_t.area_height


def test_retained_router_trace_is_readable_after_cleanup(tmp_path):
    spec = BtvnCaseSpec("test", "D", "test", clients=1, authorities=1)
    required = ("manifest.json", "benchmark_config.json", "weighted_quorum_state.json",
                "traces/payments.jsonl", "btvn_metrics.json", "btvn_run_status.json")
    for name in required:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n")
    trace = tmp_path / "traces/router-sta1.jsonl"
    trace.write_text(json.dumps({"event": "contact_missed", "error": "TimeoutError('timed out')"}) + "\n")
    _cleanup_btvn_run(tmp_path, spec, retain_router_traces=True)
    assert not trace.exists()
    assert trace.with_suffix(".jsonl.gz").exists()
    assert _read_router_events(tmp_path, "sta1")[0]["event"] == "contact_missed"


def test_local_broadcast_addresses_omits_limited_broadcast_when_subnet_present(tmp_path, monkeypatch):
    router = DTNRouter("a", tmp_path)
    monkeypatch.setattr(
        "meshpay.dtn.router.subprocess.check_output",
        lambda *_args, **_kwargs: "3: a-wlan0    inet 10.0.0.1/8 brd 10.255.255.255 scope global a-wlan0\n",
    )
    assert router._local_broadcast_addresses() == ["10.255.255.255"]
    monkeypatch.setattr("meshpay.dtn.router.subprocess.check_output", lambda *_args, **_kwargs: "")
    assert router._local_broadcast_addresses() == ["255.255.255.255"]


def test_passive_beacon_verifies_bidirectionality_symmetry_and_empty_skip(tmp_path, monkeypatch):
    router = DTNRouter("b", tmp_path)
    events = []
    started = []
    monkeypatch.setattr(router, "record_event", events.append)
    monkeypatch.setattr(router, "_start_exchange_thread", lambda peer, *_args, **_kwargs: started.append(peer) or True)

    # One-way beacon from "c" (doesn't list "b" in heard) records heard peer only.
    router._handle_discovery_message(
        {"type": "beacon", "node": "c", "exchange_port": 7, "store_digest": "e1:0", "store_empty": True, "heard": []},
        ("10.0.0.3", 45555),
        None,
    )
    assert "c" in router._adhoc_heard_peers
    assert "c" not in router.peers
    assert not started

    # Bidirectional beacon from "a" (< "b") is skipped by symmetry.
    router._handle_discovery_message(
        {"type": "beacon", "node": "a", "exchange_port": 7, "store_digest": "ea:1", "store_empty": False, "heard": ["b"]},
        ("10.0.0.1", 45555),
        None,
    )
    assert router.peers["a"] == "10.0.0.1"
    assert any(e["event"] == "beacon_exchange_skipped_symmetry" for e in events)
    assert not started

    # Bidirectional beacon from "c" (> "b") with empty store on both sides skips TCP.
    router._handle_discovery_message(
        {"type": "beacon", "node": "c", "exchange_port": 7, "store_digest": "ec:0", "store_empty": True, "heard": ["b"]},
        ("10.0.0.3", 45555),
        None,
    )
    assert router.peers["c"] == "10.0.0.3"
    assert any(e["event"] == "beacon_exchange_skipped_in_sync" for e in events)
    assert not started

    # Bidirectional non-empty beacon from "c" triggers one exchange.
    router._handle_discovery_message(
        {"type": "beacon", "node": "c", "exchange_port": 7, "store_digest": "ec:1", "store_empty": False, "heard": ["b"]},
        ("10.0.0.3", 45555),
        None,
    )
    assert started == ["c"]


def test_state_digest_skip_and_invalidation_lifecycle(tmp_path, monkeypatch):
    from meshpay.dtn.bundle import Bundle

    router = DTNRouter("a", tmp_path / "router_a")
    started = []
    monkeypatch.setattr(router, "_start_exchange_thread", lambda peer, *_args, **_kwargs: started.append(peer) or True)

    b1 = Bundle.create("a", "b", {"type": "test", "seq": 1})
    router.store.save(b1)
    assert router.store.add_version == 1

    # Discarding removes a bundle without bumping add_version.
    assert router.store.discard(b1.bundle_id)
    assert router.store.add_version == 1

    b2 = Bundle.create("a", "c", {"type": "test", "seq": 2})
    router.store.save(b2)
    assert router.store.add_version == 2

    # Mark synced with peer "c" at current digest + peer digest "ec:5".
    router._mark_peer_synced("c", router._local_state_digest(), "ec:5", peer_empty=False)
    assert router._is_peer_in_sync("c")

    # Repeated beacon with same digest skips both beacon exchange and push.
    router._handle_discovery_message(
        {"type": "beacon", "node": "c", "exchange_port": 7, "store_digest": "ec:5", "store_empty": False, "heard": ["a"]},
        ("10.0.0.3", 45555),
        None,
    )
    router._push_new_bundle_to_peers({"c": "10.0.0.3"})
    assert not started

    # Saving a new local bundle bumps add_version and re-enables sync.
    router.store.save(Bundle.create("a", "c", {"type": "test", "seq": 3}))
    assert not router._is_peer_in_sync("c")
    router._push_new_bundle_to_peers({"c": "10.0.0.3"})
    assert started == ["c"]

    # Re-mark synced, then receive peer beacon with new digest: invalidates & resets backoff.
    started.clear()
    router._mark_peer_synced("c", router._local_state_digest(), "ec:5", peer_empty=False)
    router._backoff[("c", "10.0.0.3", 7)] = 16.0
    router._handle_discovery_message(
        {"type": "beacon", "node": "c", "exchange_port": 7, "store_digest": "ec:6", "store_empty": False, "heard": ["a"]},
        ("10.0.0.3", 45555),
        None,
    )
    assert router._backoff[("c", "10.0.0.3", 7)] == 0.0
    assert started == ["c"]


def test_push_enforces_symmetry_on_relays_but_allows_direct_destination(tmp_path, monkeypatch):
    from meshpay.dtn.bundle import Bundle

    router = DTNRouter("z", tmp_path)
    seen = []
    clock = [1.0]
    monkeypatch.setattr("meshpay.dtn.router.time.monotonic", lambda: clock[0])
    monkeypatch.setattr(router, "_start_exchange_thread", lambda peer, *_args, **_kwargs: seen.append(peer) or True)

    # Relay bundle destined for "auth9": "a" < "z", so relay peer "a" is skipped by symmetry.
    router.store.save(Bundle.create("z", "auth9", {"type": "test", "seq": 1}))
    router._push_new_bundle_to_peers({"a": "10.0.0.1"})
    assert seen == []

    # Direct bundle destined for "a": pushed immediately despite "z" > "a".
    router.store.save(Bundle.create("z", "a", {"type": "test", "seq": 2}))
    clock[0] += 0.2
    router._push_new_bundle_to_peers({"a": "10.0.0.1"})
    assert seen == ["a"]


def test_prophet_router_disables_digest_skip(tmp_path):
    from meshpay.dtn.routing.prophet import ProphetRouter

    router = ProphetRouter("a", tmp_path)
    assert router._local_state_digest() is None
    router._record_peer_digest("b", "eb:0", empty=True)
    assert not router._is_peer_in_sync("b")


def test_loopback_spray_and_wait_exchange_converges_sync_digest(tmp_path):
    import socket
    from meshpay.dtn.bundle import Bundle
    from meshpay.dtn.routing.spray_and_wait import SprayAndWaitRouter

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port_b = s.getsockname()[1]

    ra = SprayAndWaitRouter("a", tmp_path / "a", exchange_port=0, max_backoff=1.0)
    rb = SprayAndWaitRouter("b", tmp_path / "b", exchange_port=port_b, max_backoff=1.0)
    srv = threading.Thread(target=rb.tcp_server, daemon=True)
    srv.start()

    try:
        # Wait until rb's TCP server is accepting connections.
        for _ in range(50):
            try:
                with socket.create_connection(("127.0.0.1", port_b), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.02)

        bundle = Bundle.create("a", "b", {"type": "test", "msg": "hello"})
        ra.store.save(bundle)
        ra.exchange_with_peer("b", "127.0.0.1", port_b, force=True)

        assert rb.store.has(bundle.bundle_id)
        assert not ra._is_peer_in_sync("b")

        # Simulate rb's next UDP beacon advertising its updated store digest,
        # followed by one confirming exchange with zero bundles moved.
        ra._record_peer_digest("b", rb._local_state_digest(), rb.store.is_empty())
        ra.exchange_with_peer("b", "127.0.0.1", port_b, force=True)
        assert ra._is_peer_in_sync("b")

        # A subsequent UDP beacon with the unchanged digest skips TCP.
        events = []
        ra.record_event = events.append
        ra._handle_discovery_message(
            {
                "type": "beacon",
                "node": "b",
                "exchange_port": port_b,
                "store_digest": rb._local_state_digest(),
                "store_empty": rb.store.is_empty(),
                "heard": ["a"],
            },
            ("127.0.0.1", 45555),
            None,
        )
        assert any(e["event"] == "beacon_exchange_skipped_in_sync" for e in events)

        # Saving a new bundle invalidates sync immediately.
        ra.store.save(Bundle.create("a", "b", {"type": "test", "msg": "world"}))
        assert not ra._is_peer_in_sync("b")
    finally:
        ra.running = False
        rb.running = False
        ra._drop_peer_session("b", "127.0.0.1", port_b)
        srv.join(timeout=2.0)


def test_failed_peer_backoff_survives_broadcast_beacon_and_clears_on_unicast_reply(tmp_path, monkeypatch):
    router = DTNRouter("a", tmp_path)
    started = []
    monkeypatch.setattr(router, "_start_exchange_thread", lambda peer, *_args, **_kwargs: started.append(peer) or True)

    # Mark peer "c" as recently unicast-verified, then fail an exchange attempt.
    router._adhoc_unicast_verified_at["c"] = time.time()
    router._backoff[("c", "10.0.0.3", 7)] = 2.0
    router._finish_exchange_attempt("c", "10.0.0.3", 7, success=False, deferred=False)
    assert ("c", "10.0.0.3", 7) in router._failed_peers
    assert router._backoff[("c", "10.0.0.3", 7)] == 4.0
    assert "c" not in router.peers

    # Broadcast digest change alone must NOT erase exponential failure backoff.
    router._reset_peer_backoff("c", "10.0.0.3", 7)
    assert router._backoff[("c", "10.0.0.3", 7)] == 4.0

    # A unicast "peer" reply proves unicast reachability and clears failure backoff.
    router._handle_discovery_message(
        {"type": "peer", "node": "c", "exchange_port": 7, "store_digest": "ec:7", "store_empty": False},
        ("10.0.0.3", 45555),
        None,
    )
    assert ("c", "10.0.0.3", 7) not in router._failed_peers
    assert router._backoff[("c", "10.0.0.3", 7)] == 0.0
    assert router.peers["c"] == "10.0.0.3"
    assert started == ["c"]


def test_beacon_requires_unicast_probe_before_adding_unverified_peer(tmp_path, monkeypatch):
    router = DTNRouter("a", tmp_path)
    sent_packets = []
    started = []

    class DummySock:
        def sendto(self, data, addr):
            sent_packets.append((json.loads(data.decode("utf-8")), addr))

    monkeypatch.setattr(router, "_start_exchange_thread", lambda peer, *_args, **_kwargs: started.append(peer) or True)
    sock = DummySock()

    # Bidirectional broadcast beacon from unverified peer "c" must send a unicast probe
    # instead of adding "c" to router.peers or launching TCP connect().
    router._handle_discovery_message(
        {"type": "beacon", "node": "c", "exchange_port": 7, "store_digest": "ec:1", "store_empty": False, "heard": ["a"]},
        ("10.0.0.3", 45555),
        sock,
    )
    assert "c" not in router.peers
    assert not started
    assert len(sent_packets) == 1
    assert sent_packets[0][0]["type"] == "discover"
    assert sent_packets[0][0]["unicast_probe"] is True
    assert sent_packets[0][1] == ("10.0.0.3", router.discovery_port)

    # Once unicast "peer" reply returns, "c" is verified and exchange starts.
    router._handle_discovery_message(
        {"type": "peer", "node": "c", "exchange_port": 7, "store_digest": "ec:1", "store_empty": False},
        ("10.0.0.3", 45555),
        sock,
    )
    assert router.peers["c"] == "10.0.0.3"
    assert started == ["c"]


def test_effective_link_txpower_distinguishes_radio_v1_and_v2():
    from meshpay.experiments.benchmark.scenarios import _effective_link_txpower

    sta = type("FakeNode", (), {"name": "sta1", "wintfs": {0: type("I", (), {"name": "sta1-wlan0", "txpower": 1})()}})()
    assert _effective_link_txpower(sta, "ax5", radio_model_version=1) == 7
    assert _effective_link_txpower(sta, "ax5", radio_model_version=2) == 20


def test_continuous_contact_drains_more_than_one_batch(tmp_path, monkeypatch):
    import socket
    from meshpay.dtn.bundle import Bundle
    from meshpay.dtn.routing.epidemic import EpidemicRouter

    monkeypatch.setenv("MESHPAY_DTN_CONTINUOUS_CONTACT", "1")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    a = EpidemicRouter("a", tmp_path / "a", max_bundles_per_exchange=2)
    b = EpidemicRouter("b", tmp_path / "b", exchange_port=port,
                       max_bundles_per_exchange=2)
    server = threading.Thread(target=b.tcp_server, daemon=True)
    server.start()
    try:
        for _ in range(50):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.02)
        bundles = [Bundle.create("a", "b", {"x": i}) for i in range(5)]
        reverse = [Bundle.create("b", "a", {"y": i}) for i in range(3)]
        for bundle in bundles:
            a.store.save(bundle)
        for bundle in reverse:
            b.store.save(bundle)
        events = []
        a.record_event = events.append
        a.exchange_with_peer("b", "127.0.0.1", port, force=True)
        assert all(b.store.has(bundle.bundle_id) for bundle in bundles)
        assert all(a.store.has(bundle.bundle_id) for bundle in reverse)
        rounds = [event for event in events if event["event"] == "exchange"]
        assert len(rounds) >= 3
        assert all(event["sent"] <= 2 for event in rounds)
        assert sum(event["sent"] for event in rounds) == 5
    finally:
        a.running = b.running = False
        a._drop_peer_session("b", "127.0.0.1", port)
        server.join(timeout=2.0)
