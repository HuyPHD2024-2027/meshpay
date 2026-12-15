"""Transport lifecycle tests without Mininet or wireless simulation."""
import io
import socket
import threading
import time

import pytest

from meshpay.dtn.router import DTNRouter
from meshpay.dtn.transport import TCPExchangeMixin
from meshpay.telemetry.radio_trace import makefiles


def test_cleanup_releases_real_socket_makefile_references():
    conn, peer = socket.socketpair()
    reader, writer = conn.makefile("r"), conn.makefile("w")
    try:
        TCPExchangeMixin._close_exchange_resources(conn, reader, writer)
        assert reader.closed and writer.closed
        assert conn.fileno() == -1
        peer.settimeout(1)
        assert peer.recv(1) == b""
    finally:
        conn.close()
        peer.close()


def test_cleanup_continues_after_wrapper_close_failure():
    class BrokenWriter:
        def close(self):
            raise OSError("injected close failure")

    conn, peer = socket.socketpair()
    reader = conn.makefile("r")
    try:
        TCPExchangeMixin._close_exchange_resources(conn, reader, BrokenWriter())
        assert reader.closed
        assert conn.fileno() == -1
    finally:
        conn.close()
        peer.close()


@pytest.mark.parametrize("observed", [False, True])
def test_makefiles_closes_partial_setup(monkeypatch, observed):
    if observed:
        monkeypatch.setenv("MESHPAY_RADIO_SIDECAR_DIR", "unused")
    else:
        monkeypatch.delenv("MESHPAY_RADIO_SIDECAR_DIR", raising=False)
    reader = io.StringIO()

    class Connection:
        def makefile(self, mode, **kwargs):
            if mode == "r":
                return reader
            raise OSError("injected writer setup failure")

    with pytest.raises(OSError, match="writer setup failure"):
        makefiles(Connection(), "a", initiator=True)
    assert reader.closed


@pytest.mark.skipif(not hasattr(socket, "TCP_INFO"), reason="Linux TCP_INFO required")
def test_cached_terminal_tcp_session_is_replaced(tmp_path, monkeypatch):
    monkeypatch.delenv("MESHPAY_RADIO_SIDECAR_DIR", raising=False)
    router = DTNRouter("a", tmp_path)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(2)
        server.settimeout(2)
        port = server.getsockname()[1]
        first = router._peer_session("b", "127.0.0.1", port)
        peer, _ = server.accept()
        try:
            assert not router._cached_socket_closed(first[0])
            assert router._peer_session("b", "127.0.0.1", port) is first
            peer.shutdown(socket.SHUT_RDWR)
            peer.close()
            deadline = time.monotonic() + 2
            while not router._cached_socket_closed(first[0]) and time.monotonic() < deadline:
                time.sleep(0.01)
            assert router._cached_socket_closed(first[0])
            second = router._peer_session("b", "127.0.0.1", port)
            with server.accept()[0]:
                assert second is not first
                assert first[0].fileno() == -1
                assert first[1].closed and first[2].closed
                assert not router._cached_socket_closed(second[0])
        finally:
            peer.close()
            router._drop_peer_session("b", "127.0.0.1", port)


def test_failed_worker_launch_releases_slot(tmp_path, monkeypatch):
    router = DTNRouter("a", tmp_path)
    router._incoming_exchange_slots = threading.BoundedSemaphore(1)
    conn, peer = socket.socketpair()

    class Listener:
        closed = False
        accepted = False

        def setsockopt(self, *args): pass
        def bind(self, *args): pass
        def listen(self, *args): pass
        def settimeout(self, *args): pass

        def accept(self):
            if self.accepted:
                raise OSError("end test")
            self.accepted = True
            return conn, ("127.0.0.1", 1234)

        def close(self):
            self.closed = True

    listener = Listener()

    def fail_start(self):
        raise RuntimeError("injected worker start failure")

    monkeypatch.setattr("meshpay.dtn.transport.socket.socket", lambda *a, **k: listener)
    monkeypatch.setattr(threading.Thread, "start", fail_start)
    try:
        router.tcp_server()
        assert conn.fileno() == -1 and listener.closed
        assert router._incoming_exchange_slots.acquire(blocking=False)
        assert not router._incoming_exchange_slots.acquire(blocking=False)
        router._incoming_exchange_slots.release()
    finally:
        conn.close()
        peer.close()
