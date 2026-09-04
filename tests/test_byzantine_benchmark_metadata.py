import json
import sys

from examples import meshpay_benchmark as benchmark


def test_benchmark_writes_resolved_byzantine_metadata_before_emulation(tmp_path, monkeypatch):
    byzantine_config = tmp_path / "actors.json"
    byzantine_config.write_text(json.dumps({
        "users": {
            "selection": {"names": ["sta2"]},
            "profile": {"behavior": "replay"},
        },
        "authorities": {
            "selection": {"names": ["auth1"]},
            "profile": {"behavior": "silent"},
        },
    }), encoding="utf-8")
    log_dir = tmp_path / "run"
    monkeypatch.setattr(sys, "argv", [
        "meshpay_benchmark.py",
        "--routing", "epidemic",
        "--clients", "2",
        "--authorities", "4",
        "--duration", "10",
        "--accounts-per-station", "2",
        "--log-dir", str(log_dir),
        "--seed", "21",
        "--byzantine-config", str(byzantine_config),
    ])
    config = benchmark.build_config(benchmark.parse_args())
    benchmark.prepare_log_dir(config)
    metadata = benchmark.resolve_byzantine_metadata(config)
    benchmark.write_metadata(config, metadata)

    benchmark_config = json.loads((log_dir / "benchmark_config.json").read_text())
    dedicated = json.loads((log_dir / "byzantine_metadata.json").read_text())
    assert benchmark_config["byzantine"] == dedicated
    assert dedicated["users"]["byzantine"] == ["sta2"]
    assert dedicated["authorities"]["byzantine"] == ["auth1"]
    assert dedicated["authorities"]["byzantine_weight_fraction"] == 0.25
    assert dedicated["authorities"]["epoch"] == 0
    assert dedicated["authorities"]["committee_digest"]


def test_node_factory_uses_byzantine_classes_only_for_resolved_names(tmp_path, monkeypatch):
    class FakeNet:
        def __init__(self):
            self.calls = []

        def addStation(self, name, **kwargs):
            self.calls.append((name, kwargs))
            return type("FakeStation", (), {"name": name})()

    monkeypatch.setattr(sys, "argv", [
        "meshpay_benchmark.py", "--routing", "epidemic", "--clients", "2",
        "--authorities", "2", "--duration", "10", "--accounts-per-station", "1",
        "--log-dir", str(tmp_path / "run"),
    ])
    config = benchmark.build_config(benchmark.parse_args())
    metadata = {
        "users": {"byzantine": ["sta2"], "profile": {"behavior": "replay"}, "actors": {"sta2": {"seed": 2}}},
        "authorities": {"byzantine": ["auth2"], "profile": {"behavior": "silent"}, "actors": {"auth2": {"seed": 3}}},
    }
    net = FakeNet()
    benchmark.create_meshpay_nodes(net, config, metadata)
    classes = {name: options["cls"].__name__ for name, options in net.calls}
    assert classes == {
        "sta1": "Client",
        "sta2": "ByzantineClient",
        "auth1": "Authority",
        "auth2": "ByzantineAuthority",
    }
