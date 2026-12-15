"""Shared start, wait and restoration lifecycle for existing benchmark meshpay.attacks.

The subclass owns installation, targeting and policy decisions. This extraction
preserves the legacy timer and cleanup order, including interruptible waits.
"""

from __future__ import annotations

import threading
import time


class AttackLifecycle:
    def start(self, started_at: float) -> None:
        if self.attack_type == "none" or self._thread is not None:
            return

        self.write_metadata()
        self.runtime.record_event(
            {
                "event": "attack_configured",
                **self.metadata(),
                "traffic_started_at": started_at,
            }
        )

        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def cleanup(self) -> None:
        with self._cleanup_lock:
            self._stop.set()

            if self._load_injector is not None:
                self._load_injector.stop()
                self._load_injector = None

            if self._packet_loss_active:
                self._cleanup_packet_loss_rules()

            if self.attack_type == "relay" and self._relay_active:
                self._set_relay_active(False)

            if self.attack_type == "authority-isolation" and self._isolation_selection is not None and self._isolation_cleanup is None:
                self._cleanup_isolation()

        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

        if self.attack_type != "none":
            self.runtime.record_event(
                {
                    "event": "attack_cleanup",
                    **self.metadata(),
                }
            )
            self.write_metadata()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _sleep(self, duration: float) -> bool:
        deadline = time.time() + max(duration, 0.0)

        while not self._stop.is_set() and time.time() < deadline:
            remaining = max(deadline - time.time(), 0.0)
            time.sleep(min(remaining, 0.25))

        return not self._stop.is_set()
