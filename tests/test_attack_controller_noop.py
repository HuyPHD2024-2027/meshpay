from __future__ import annotations

import json
import time
from types import SimpleNamespace

from attacks.controller import BenchmarkAttack


class RecordingRuntime:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def record_event(self, event: dict) -> None:
        self.events.append(dict(event))


def test_zero_loss_controller_emits_phase_markers_without_iptables(tmp_path, monkeypatch):
    runtime = RecordingRuntime()
    node = SimpleNamespace(name="auth1")

    def fail_if_called(*args, **kwargs):
        raise AssertionError("zero-loss control must not install iptables rules")

    monkeypatch.setattr("attacks.controller.apply_packet_loss", fail_if_called)
    attack = BenchmarkAttack(
        runtime=runtime,
        all_nodes=[node],
        client_nodes=[],
        log_dir=tmp_path,
        attack_type="packetloss",
        loss_probability=0.0,
        tpre=0.0,
        tatk=0.0,
        tpost=0.0,
        target_count=1,
        load_rate=0.0,
        seed=21,
        target_plan={
            "primary": {
                "targets": ["auth1"],
                "target_records": [
                    {"name": "auth1", "role": "authority", "actor_class": "honest"}
                ],
                "target_composition": "honest",
                "target_role": "authority",
                "requested_composition": {"honest": 1, "byzantine": 0},
                "realized_composition": {"honest": 1, "byzantine": 0},
            }
        },
    )

    attack.start(time.time())
    attack.wait(timeout=1.0)
    attack.cleanup()

    names = [event["event"] for event in runtime.events]
    assert "attack_started" in names
    assert "attack_noop" in names
    assert "attack_stopped" in names
    assert attack.metadata()["packet_loss_installation"]["noop"] is True
    metadata = json.loads((tmp_path / "attack_metadata.json").read_text())
    assert metadata["packet_loss_installation"]["installed_rules"] == 0

