import json
import socket
import threading
import time

import pytest

from meshpay.dtn.bundle import Bundle
from meshpay.dtn.routing.epidemic import EpidemicRouter
from meshpay.experiments.mobility.direct_probe import analyze, make_probe, summarize


def exchange(client, server):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(3)
        port = listener.getsockname()[1]
        def accept():
            server._handle_incoming_exchange(*listener.accept())
        worker = threading.Thread(target=accept, daemon=True)
        worker.start()
        client.exchange_with_peer(server.node, "127.0.0.1", port, force=True)
        client._drop_peer_session(server.node, "127.0.0.1", port)
        worker.join(timeout=4)
        assert not worker.is_alive()


@pytest.mark.parametrize("size", [459, 48000])
def test_probe_stays_direct_and_misses_remain_in_denominator(tmp_path, size, monkeypatch):
    monkeypatch.setenv("MESHPAY_RADIO_SIDECAR_DIR", str(tmp_path/"radio"))
    start = time.monotonic_ns()-6*10**9
    names = ["sta1", "auth1", "auth2"]
    routers = [EpidemicRouter(n, tmp_path/n, trace_file=tmp_path/"traces"/f"router-{n}.jsonl.gz")
               for n in names]
    source, target, relay = routers
    probe = make_probe(source.node, target.node, size, 1)
    ordinary = Bundle.create(source.node, target.node, {"test":True})
    assert "direct_only" not in ordinary.to_dict()
    assert probe.size_bytes == size
    assert source._remember_control_bundle(Bundle.from_dict(probe.to_dict()))
    assert source._remember_control_bundle(ordinary)
    exchange(source, relay)
    assert relay.store.has(ordinary.bundle_id)
    assert not relay.store.has(probe.bundle_id)
    exchange(target, source)
    assert probe.bundle_id in target.store._delivered_ids
    miss = make_probe(source.node, relay.node, size, 2)
    assert source._remember_control_bundle(miss)
    for router in routers:
        router.trace.writer.emit({"event":"trace_ended"})
        router.trace.writer.close()

    # Supply a fixed synthetic position grid for the follow-up check.
    (tmp_path/"benchmark_config.json").write_text(json.dumps(dict(seed=20,clients=1,authorities=2)))
    (tmp_path/"probes.jsonl").write_text("".join(json.dumps(dict(bundle_id=b.bundle_id,
        src=b.src, dst=b.dst, size=size))+"\n" for b in (probe, miss)))
    positions = {n:[i*40,0,0] for i,n in enumerate(names)}
    (tmp_path/"phase1_positions.jsonl").write_text("".join(json.dumps(dict(
        monotonic_ns=start+i*10**9, positions=positions))+"\n" for i in range(75)))
    trials = analyze(tmp_path)
    assert trials[0]["delivery_s"] is not None
    assert trials[0]["first_batch_bytes"] > 0
    assert trials[0]["first_session_round"] == 1
    assert trials[1]["delivery_s"] is None
    assert summarize(trials)[-1]["fraction"] == .5
