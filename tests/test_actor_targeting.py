from __future__ import annotations

import json

import pytest

from attacks.actor_targeting import actor_catalog, select_actor_targets
from meshpay.benchmark.network_metrics import collect_network_metrics
from meshpay.benchmark.payment_metrics import collect_payment_metrics
from scripts.run_meshpay_benchmark_matrix import build_specs, parse_args


METADATA = {
    "users": {"byzantine": ["sta2"]},
    "authorities": {"byzantine": ["auth1"]},
}


def test_target_selection_is_deterministic_and_class_constrained():
    catalog = actor_catalog(["sta1", "sta2", "sta3"], ["auth1", "auth2"], METADATA)
    first = select_actor_targets(
        catalog, composition="mixed", role="both", target_count=2, seed=21
    )
    second = select_actor_targets(
        catalog, composition="mixed", role="both", target_count=2, seed=21
    )
    assert first == second
    assert first["realized_composition"] == {"honest": 1, "byzantine": 1}
    assert {row["actor_class"] for row in first["target_records"]} == {"honest", "byzantine"}


def test_impossible_byzantine_only_selection_fails():
    catalog = actor_catalog(["sta1"], ["auth1"], {"users": {}, "authorities": {}})
    with pytest.raises(ValueError, match="no byzantine"):
        select_actor_targets(
            catalog, composition="byzantine", role="user", target_count="all", seed=1
        )


def test_mixed_targeting_reallocates_imbalanced_pools():
    metadata = {
        "users": {"byzantine": []},
        "authorities": {"byzantine": ["auth1", "auth2"]},
    }
    authorities = [f"auth{i}" for i in range(1, 9)]
    catalog = actor_catalog([], authorities, metadata)
    res = select_actor_targets(
        catalog, composition="mixed", role="authority", target_count="all", seed=21
    )
    assert res["realized_composition"] == {"honest": 6, "byzantine": 2}
    assert res["selected_target_count"] == 8


def test_matrix_fingerprint_changes_with_target_composition(tmp_path, monkeypatch):
    config = tmp_path / "actors.json"
    config.write_text(json.dumps({"users": {"selection": {"names": ["sta2"]}}}))

    def specs(composition):
        monkeypatch.setattr(
            "sys.argv",
            [
                "runner", "--clients", "2", "--authorities", "2", "--ranges", "1000",
                "--payment-rate", "1", "--duration", "10", "--routing", "epidemic",
                "--seed", "21", "--byzantine-config", str(config),
                "--attack", "packetloss", "--duration", "300", "--attack-target-count", "1",
                "--target-composition", composition,
            ],
        )
        return build_specs(parse_args())[0]

    assert specs("honest").fingerprint != specs("mixed").fingerprint


def test_metrics_keep_actor_class_and_malicious_payload_bytes_separate(tmp_path):
    (tmp_path / "network_raw.jsonl").write_text(
        "\n".join([
            json.dumps({"time": 1, "relative_time_s": 0, "node": "sta1", "rx_bytes": 0, "tx_bytes": 0}),
            json.dumps({"time": 2, "relative_time_s": 1, "node": "sta1", "rx_bytes": 10, "tx_bytes": 20}),
            json.dumps({"time": 1, "relative_time_s": 0, "node": "sta2", "rx_bytes": 0, "tx_bytes": 0}),
            json.dumps({"time": 2, "relative_time_s": 1, "node": "sta2", "rx_bytes": 30, "tx_bytes": 40}),
        ]) + "\n"
    )
    network = collect_network_metrics(
        tmp_path, 1, 2,
        actor_catalog=actor_catalog(["sta1", "sta2"], [], METADATA),
    )
    assert network["traffic_by_actor_class"]["byzantine"]["tx_bytes"] == 40
    assert network["traffic_by_actor_class"]["honest"]["tx_bytes"] == 20

    (tmp_path / "payment.log").write_text("\n".join([
        json.dumps({"event": "payment_created", "time": 1, "order_id": "o"}),
        json.dumps({"event": "payload_injected", "time": 1, "payload_size_bytes": 50, "is_byzantine_payload": True}),
    ]) + "\n")
    payment = collect_payment_metrics(tmp_path, 1, 2)
    assert payment["summary"]["malicious_tx_bytes"] == 50
