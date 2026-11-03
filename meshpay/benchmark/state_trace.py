"""Sample emulator node state; these are not proven wireless contacts."""

from __future__ import annotations

from pathlib import Path
import threading
import math
import time

from dtn.tracing import EventWriter, TraceContext


class NodeStateCollector(threading.Thread):
    def __init__(self, nodes, directory: Path, *, seed: int, scenario_id: str, roles: dict,
                 interval: float = 1.0, kernel_radio: bool = False):
        super().__init__(name="MeshPayNodeStateTrace", daemon=True)
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("node-state sampling interval must be positive")
        self.nodes, self.roles, self.interval = list(nodes), dict(roles), interval
        self.stop_event = threading.Event()
        self.failure = None
        self.radio = None
        self._next_radio_at = 0.0
        if kernel_radio:
            from meshpay.benchmark.radio_trace import KernelRadioObserver
            self.radio = KernelRadioObserver(Path(directory), seed=seed, scenario_id=scenario_id, roles=roles)
        self.writer = EventWriter(Path(directory) / "node_state.jsonl",
                                  TraceContext(scenario_id, seed, "sampler", "coordinator", "emulator_state"))

    def collect_once(self):
        collect_radio = self.radio is not None and time.monotonic() >= self._next_radio_at
        for node in self.nodes:
            position = getattr(node, "position", None)
            if isinstance(position, str):
                position = position.split(",")
            position = [float(v) for v in position] if position is not None else None
            interfaces = getattr(node, "wintfs", {})
            interfaces = interfaces.values() if isinstance(interfaces, dict) else interfaces
            observed = []
            for interface in interfaces:
                fields = {}
                for key in ("name", "range", "channel", "ssid", "txpower", "mode"):
                    value = getattr(interface, key, None)
                    fields[key] = value if isinstance(value, (str, int, float, bool, type(None))) else str(value)
                observed.append(fields)
                if collect_radio and fields["name"]:
                    self.radio.observe(node, fields["name"], stop_requested=self.stop_event.is_set)
            self.writer.emit({"event": "node_state_observed", "node": node.name,
                              "node_role": self.roles.get(node.name, "unknown"), "position": position,
                              "interfaces": observed, "measurement_basis": "mininet_python_state",
                              "physical_contact_proven": False})
        if collect_radio:
            self._next_radio_at = time.monotonic() + max(5, self.interval)

    def run(self):
        try:
            self.collect_once()
            while not self.stop_event.wait(self.interval):
                self.collect_once()
        except Exception as exc:
            self.failure = f"{type(exc).__name__}: {exc}"

    def stop(self):
        self.stop_event.set()
        if self.ident is not None:
            self.join(timeout=5)
        if self.is_alive():
            raise RuntimeError("node-state trace thread did not stop")
        if self.failure:
            if self.radio is not None:
                self.radio.close()
            self.writer.close()
            raise RuntimeError(f"node-state trace failed: {self.failure}")
        self.collect_once()
        self.writer.emit({"event": "state_trace_ended"})
        self.writer.close()
        if self.radio is not None:
            self.radio.close()
