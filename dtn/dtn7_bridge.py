"""Experimental BPv7/DTN7 adapter for MeshPay's local Unix-socket API.

The real dtnd process owns discovery, forwarding, storage and TCPCLv4.
The HTTP and WebSocket API calls below are local to the node namespace.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import socketserver
import subprocess
import threading
import time
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, Request

UPSTREAM_REVISION = "dc26e2adcb506227d3c205bb25aa1a003d6688fd"
ROUTES = {"dtn7-epidemic": "epidemic", "dtn7-spray-and-wait": "sprayandwait"}
ENDPOINT = "incoming"


def node_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", value):
        raise ValueError("invalid DTN node name")
    return value


def eid(node):
    return f"dtn://{node_name(node)}/{ENDPOINT}"


def payload_bytes(value):
    if isinstance(value, str):
        return base64.b64decode(value, validate=True)
    if isinstance(value, list):
        return bytes(value)
    raise ValueError("unsupported DTN7 JSON byte representation")


def decode_delivery(message, local_node):
    """Retain the original MeshPay identity; BPv7 ID is additional metadata."""
    data = json.loads(message)
    bundle = json.loads(payload_bytes(data["data"]))
    if data["src"].rstrip("/") != f'dtn://{node_name(bundle["src"])}':
        raise ValueError("BPv7 source and envelope source disagree")
    if data["dst"] != eid(local_node) or bundle["dst"] != local_node:
        raise ValueError("delivery destination mismatch")
    if not isinstance(bundle["payload"], dict):
        raise ValueError("payload is not an object")
    created = float(bundle["created_at"])
    if not math.isfinite(created):
        raise ValueError("invalid creation time")
    return {
        "type": "delivered_bundle", "time": time.time(),
        "node": local_node, "bundle_id": bundle["bundle_id"],
        "bpv7_id": data["bid"], "src": bundle["src"], "dst": bundle["dst"],
        "hops": [], "hop_trace_available": False,
        "size_bytes": int(bundle["size_bytes"]),
        "latency_ms": max(0.0, (time.time() - created) * 1000),
        "payload": bundle["payload"],
    }


class Bridge:
    def __init__(self, node, port, delivery_socket):
        self.node = node_name(node)
        self.port = port
        self.delivery_socket = str(delivery_socket)
        self.http = build_opener(ProxyHandler({}))
        self.injections = {}
        self.delivered = set()
        self.lock = threading.Lock()

    def request(self, path, body=None, timeout=3):
        req = Request(f"http://127.0.0.1:{self.port}{path}", data=body)
        with self.http.open(req, timeout=timeout) as response:
            return response.read()

    def inject(self, bundle):
        if bundle["src"] != self.node:
            raise ValueError("injection source mismatch")
        bid = bundle["bundle_id"]
        body = json.dumps(bundle, separators=(",", ":"), sort_keys=True).encode()
        digest = hashlib.sha256(body).hexdigest()
        with self.lock:
            if bid in self.injections:
                previous, result = self.injections[bid]
                if previous != digest:
                    raise ValueError("bundle identity reused with different content")
                return dict(result)
            remaining = float(bundle["created_at"]) + float(bundle["ttl"]) - time.time()
            if not math.isfinite(remaining) or remaining <= 0:
                return {"type": "inject_ack", "bundle_id": bid, "stored": False,
                        "error": "bundle expired before submission"}
            path = "/send?" + urlencode({"dst": eid(bundle["dst"]),
                                        "lifetime": f"{max(1, int(remaining * 1000))}ms"})
            result = {"type": "inject_ack", "bundle_id": bid, "stored": False,
                      "ack_semantics": "dtnd_api_acceptance_not_retention"}
            try:
                reply = self.request(path, body).decode()
                if not reply.startswith("Sent ADU in bundle "):
                    raise RuntimeError(f"unexpected DTN7 reply: {reply!r}")
                result.update(stored=True, dtnd_reply=reply)
            except Exception as exc:
                # A timeout may happen after acceptance. Never silently resubmit.
                result["error"] = f"DTN7 submission failed or indeterminate: {exc}"
            self.injections[bid] = (digest, result)
            return dict(result)

    def control(self, request):
        kind = request.get("type")
        if kind == "inject":
            return self.inject(request["bundle"])
        if kind == "inject_batch":
            results = [self.inject(b) for b in request.get("bundles", [])]
            if any(not r["stored"] for r in results):
                return {"type": "error", "error": "one or more DTN7 submissions failed",
                        "results": results}
            return {"type": "inject_batch_ack", "stored": len(results),
                    "received": len(results), "bundle_ids": [r["bundle_id"] for r in results]}
        return {"type": "error", "error": "unsupported control operation on DTN7 backend"}

    def deliver(self, message):
        event = decode_delivery(message, self.node)
        bid = event["bundle_id"]
        if bid in self.delivered:
            return
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(3)
            conn.connect(self.delivery_socket)
            conn.sendall((json.dumps(event, separators=(",", ":")) + "\n").encode())
        self.delivered.add(bid)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        for line in self.rfile:
            try:
                result = self.server.bridge.control(json.loads(line))
            except Exception as exc:
                result = {"type": "error", "error": str(exc)}
            self.wfile.write((json.dumps(result, separators=(",", ":")) + "\n").encode())
            self.wfile.flush()


class ControlServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def daemon_command(binary, node, workdir, route, interval, port):
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("discovery interval must be positive")
    return [binary, "-n", node_name(node), "-W", str(workdir), "-D", "mem",
            "-r", ROUTES[route], "-C", "tcp", "-e", ENDPOINT,
            "--ipv4", "-i", f"{int(interval * 1000)}ms", "-w", str(port)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", required=True)
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--control-socket", required=True, type=Path)
    parser.add_argument("--delivery-socket", required=True, type=Path)
    parser.add_argument("--routing", required=True, choices=ROUTES)
    parser.add_argument("--discovery-interval", type=float, default=2)
    parser.add_argument("--web-port", type=int, default=3000)
    parser.add_argument("--dtnd", default=os.environ.get("MESHPAY_DTND", "dtnd"))
    args = parser.parse_args()
    import websocket  # optional dependency; required only by this backend
    binary = shutil.which(args.dtnd)
    if binary is None:
        parser.error("dtnd is not installed; see docs/experiments/dtn7-radio-baseline.md")
    args.store.mkdir(parents=True, exist_ok=True)
    args.control_socket.parent.mkdir(parents=True, exist_ok=True)
    if args.control_socket.exists():
        parser.error("refusing to overwrite an existing control socket")
    manifest = {"expected_upstream_revision": UPSTREAM_REVISION,
                "binary": binary, "sha256": hashlib.sha256(Path(binary).read_bytes()).hexdigest(),
                "routing": args.routing, "storage": "mem_unbounded",
                "convergence_layer": "tcp", "discovery": "dtn7_ipv4"}
    cmd = daemon_command(binary, args.node, args.store, args.routing,
                         args.discovery_interval, args.web_port)
    manifest["argv"] = cmd
    (args.store / "dtn7_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    bridge = Bridge(args.node, args.web_port, args.delivery_socket)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    child = subprocess.Popen(cmd)
    server = ws = thread = None
    owns_socket = False
    try:
        deadline = time.monotonic() + 30
        while not stop.is_set():
            if child.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("dtnd failed to become ready")
            try:
                actual = bridge.request("/status/nodeid", timeout=1).decode().strip()
                if actual.rstrip("/") == f"dtn://{args.node}":
                    break
            except OSError:
                pass
            stop.wait(0.2)
        if stop.is_set():
            return
        ws = websocket.create_connection(f"ws://127.0.0.1:{args.web_port}/ws",
                                         timeout=5, http_no_proxy=["127.0.0.1"])
        ws.send("/json")
        if ws.recv() != "200 tx mode: JSON":
            raise RuntimeError("DTN7 did not select JSON mode")
        ws.send("/subscribe " + ENDPOINT)
        while True:
            msg = ws.recv()
            if msg == "200 subscribed":
                break
            if isinstance(msg, bytes):
                bridge.deliver(msg)
            else:
                raise RuntimeError(f"DTN7 subscribe failed: {msg!r}")
        # Publish the control socket only once the real daemon and receiver are ready.
        server = ControlServer(str(args.control_socket), Handler)
        owns_socket = True
        server.bridge = bridge
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        ws.settimeout(0.5)
        while not stop.is_set():
            if child.poll() is not None:
                raise RuntimeError("dtnd exited unexpectedly")
            try:
                msg = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            if not msg:
                raise RuntimeError("DTN7 WebSocket disconnected")
            if isinstance(msg, bytes):
                bridge.deliver(msg)
        print("DTN7 bridge stopped", flush=True)
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if ws is not None:
            ws.close()
        if owns_socket:
            args.control_socket.unlink(missing_ok=True)
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    main()
