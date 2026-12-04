"""Legacy network samplers extracted unchanged from the benchmark entry point."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from meshpay.cli.meshpay_cli import MeshPayRuntime

class NetworkStatsCollector(threading.Thread):
    def __init__(self, runtime: MeshPayRuntime, nodes, interval: float = 5.0):
        super().__init__(name="NetworkStatsCollector")
        self.runtime = runtime
        self.nodes = nodes
        self.interval = interval
        self.stop_event = threading.Event()
        self.daemon = True

    def _parse_dev_line(self, raw_output: str, iface: str) -> dict[str, int] | None:
        for line in raw_output.splitlines():
            if iface not in line:
                continue
            if ":" not in line:
                continue
            try:
                parts = line.split(":", 1)[1].split()
                if len(parts) >= 12:
                    return {
                        "rx_bytes": int(parts[0]),
                        "rx_packets": int(parts[1]),
                        "rx_errs": int(parts[2]),
                        "rx_drop": int(parts[3]),
                        "tx_bytes": int(parts[8]),
                        "tx_packets": int(parts[9]),
                        "tx_errs": int(parts[10]),
                        "tx_drop": int(parts[11]),
                    }
            except (ValueError, IndexError):
                pass
        return None

    def run(self) -> None:
        from meshpay.network.mininet import safe_node_cmd

        # First collection immediately
        timestamp = time.time()
        for node in self.nodes:
            iface = node.params.get("wlan", [f"{node.name}-wlan0"])[0]
            try:
                res = safe_node_cmd(node, f"cat /proc/net/dev | grep {iface}")
                stats = self._parse_dev_line(res, iface)
                if stats:
                    self.runtime.record_event(
                        {
                            "event": "network_stats",
                            "node": node.name,
                            "time": timestamp,
                            **stats,
                        }
                    )
            except Exception:
                pass

        # Subsequent collections every interval
        while not self.stop_event.wait(self.interval):
            timestamp = time.time()
            for node in self.nodes:
                iface = node.params.get("wlan", [f"{node.name}-wlan0"])[0]
                try:
                    res = safe_node_cmd(node, f"cat /proc/net/dev | grep {iface}")
                    stats = self._parse_dev_line(res, iface)
                    if stats:
                        self.runtime.record_event(
                            {
                                "event": "network_stats",
                                "node": node.name,
                                "time": timestamp,
                                **stats,
                            }
                        )
                except Exception:
                    pass

    def stop(self) -> None:
        self.stop_event.set()
        from meshpay.network.mininet import safe_node_cmd
        timestamp = time.time()
        for node in self.nodes:
            iface = node.params.get("wlan", [f"{node.name}-wlan0"])[0]
            try:
                res = safe_node_cmd(node, f"cat /proc/net/dev | grep {iface}")
                stats = self._parse_dev_line(res, iface)
                if stats:
                    self.runtime.record_event(
                        {
                            "event": "network_stats",
                            "node": node.name,
                            "time": timestamp,
                            **stats,
                        }
                    )
            except Exception:
                pass
        self.join(timeout=2.0)

class RawNetworkStatsCollector(threading.Thread):
    def __init__(self, log_dir: Path | str, nodes, interval: float = 1.0, benchmark_started_at: float = 0.0):
        super().__init__(name="RawNetworkStatsCollector")
        self.log_dir = Path(log_dir)
        self.nodes = nodes
        self.interval = interval
        self.benchmark_started_at = benchmark_started_at
        self.stop_event = threading.Event()
        self.daemon = True
        self.output_file = self.log_dir / "network_raw.jsonl"

    def _collect_once(self) -> None:
        from meshpay.network.mininet import safe_node_cmd
        timestamp = time.time()
        relative_timestamp = timestamp - self.benchmark_started_at
        
        records = []
        for node in self.nodes:
            iface = node.params.get("wlan", [f"{node.name}-wlan0"])[0]
            try:
                cmd = f"cat /sys/class/net/{iface}/statistics/rx_bytes " \
                      f"/sys/class/net/{iface}/statistics/tx_bytes " \
                      f"/sys/class/net/{iface}/statistics/rx_packets " \
                      f"/sys/class/net/{iface}/statistics/tx_packets " \
                      f"/sys/class/net/{iface}/statistics/rx_dropped " \
                      f"/sys/class/net/{iface}/statistics/tx_dropped " \
                      f"/sys/class/net/{iface}/statistics/rx_errors " \
                      f"/sys/class/net/{iface}/statistics/tx_errors"
                res = safe_node_cmd(node, cmd)
                lines = res.strip().splitlines()
                if len(lines) == 8:
                    records.append({
                        "node": node.name,
                        "iface": iface,
                        "time": timestamp,
                        "relative_time_s": relative_timestamp,
                        "rx_bytes": int(lines[0]),
                        "tx_bytes": int(lines[1]),
                        "rx_packets": int(lines[2]),
                        "tx_packets": int(lines[3]),
                        "rx_dropped": int(lines[4]),
                        "tx_dropped": int(lines[5]),
                        "rx_errors": int(lines[6]),
                        "tx_errors": int(lines[7]),
                    })
            except Exception:
                pass
        
        if records:
            try:
                with self.output_file.open("a", encoding="utf-8") as f:
                    for record in records:
                        f.write(json.dumps(record) + "\n")
            except Exception:
                pass

    def run(self) -> None:
        self._collect_once()
        while not self.stop_event.wait(self.interval):
            self._collect_once()

    def stop(self) -> None:
        self.stop_event.set()
        try:
            self._collect_once()
        except Exception:
            pass
        self.join(timeout=2.0)


class PositionCollector(threading.Thread):
    """Sample emulator coordinates without running commands in node namespaces."""
    def __init__(self, path, nodes, interval=1.0):
        super().__init__(name="PositionCollector", daemon=True)
        self.path = Path(path)
        self.nodes = list(nodes)
        self.interval = interval
        self.stop_event = threading.Event()

    def run(self):
        import math
        with self.path.open("w", encoding="utf-8", buffering=1) as stream:
            while not self.stop_event.is_set():
                positions = {}
                for node in self.nodes:
                    try:
                        raw = node.position
                        if isinstance(raw, str):
                            raw = raw.split(",")
                        pos = [float(v) for v in raw][:3]
                        if len(pos) == 3 and all(math.isfinite(v) for v in pos):
                            positions[node.name] = pos
                    except (AttributeError, TypeError, ValueError):
                        continue
                stream.write(json.dumps({"time": time.time(), "positions": positions}) + "\n")
                self.stop_event.wait(self.interval)

    def stop(self):
        self.stop_event.set()
        if self.ident is not None:
            self.join()
