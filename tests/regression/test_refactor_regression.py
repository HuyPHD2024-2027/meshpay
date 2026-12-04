from __future__ import annotations
from meshpay.paths import ROOT

import ast
import hashlib
import json
from pathlib import Path
import shutil
import sys

import pytest

from meshpay.attacks.lifecycle import AttackLifecycle
from meshpay.attacks.controller import BenchmarkAttack
from meshpay.telemetry.observations import normalize_router_event
from examples import meshpay_benchmark as benchmark
from meshpay.experiments.benchmark import payment_config, scenarios, collectors
from meshpay.experiments.benchmark.log_io import load_jsonl, read_jsonl_strict
from meshpay.experiments.benchmark.payment_metrics import collect_payment_metrics
from meshpay.experiments.benchmark.run_artifacts import failure_reason, replay_command, reserve_run, write_new_json


FIXTURES = ROOT / "tests/fixtures"


@pytest.mark.parametrize("module,key,methods", [
    (scenarios, "scenarios", False), (collectors, "collectors", False),
])
def test_extracted_definitions_match_pre_refactor_ast(module, key, methods):
    """Compare against frozen pre-extraction definitions, ignoring source lines."""
    expected = json.loads((FIXTURES / "refactor_reference.json").read_text())[key]
    tree = ast.parse(Path(module.__file__).read_text())
    # The package migration moved this helper without altering its behavior.
    # Normalize only the verified import relocation, not arbitrary AST changes.
    if key == "collectors":
        for node in ast.walk(tree):
            if (isinstance(node, ast.ImportFrom) and node.level == 0
                    and node.module == "meshpay.network.mininet"
                    and [(alias.name, alias.asname) for alias in node.names]
                    == [("safe_node_cmd", None)]):
                node.module = "meshpay.mininet_cmd"
    nodes = next(n for n in tree.body if isinstance(n, ast.ClassDef)).body if methods else tree.body
    # Gate 3 extends station_params; Wi-Fi 6 opt-in extends station_params + add_wireless_links.
    intentional = {"station_params", "add_wireless_links"} if key == "scenarios" else set()
    actual = {node.name: hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()
              for node in nodes if isinstance(node, (ast.FunctionDef, ast.ClassDef))
              and node.name in expected and node.name not in intentional}
    expected = {name: digest for name, digest in expected.items() if name not in intentional}
    assert actual == expected


def test_legacy_imports_and_attack_lifecycle_are_preserved():
    assert benchmark.MeshPayBenchmarkConfig is payment_config.MeshPayBenchmarkConfig
    assert benchmark.station_params is scenarios.station_params
    assert benchmark.RawNetworkStatsCollector is collectors.RawNetworkStatsCollector
    assert issubclass(BenchmarkAttack, AttackLifecycle)


@pytest.mark.parametrize("seed", [20, 21, 29])
def test_scenario_roles_and_placement_are_unchanged(monkeypatch, tmp_path, seed):
    monkeypatch.setattr(sys, "argv", ["benchmark", "--routing", "spray-and-wait", "--clients", "2",
                                    "--authorities", "4", "--accounts-per-station", "2", "--no-mobility",
                                    "--seed", str(seed), "--log-dir", str(tmp_path)])
    config = benchmark.build_config(benchmark.parse_args())
    calls = []

    class FakeNet:
        def addStation(self, name, **kwargs):
            calls.append((name, kwargs))
            return type("Node", (), {"name": name})()

    clients, authorities = scenarios.create_meshpay_nodes(FakeNet(), config, {
        "users": {"byzantine": []}, "authorities": {"byzantine": []},
    })
    assert [n.name for n in clients] == ["sta1", "sta2"]
    assert [n.name for n in authorities] == ["auth1", "auth2", "auth3", "auth4"]
    assert [c[1]["position"] for c in calls] == [f"{10 + 30*i:.2f},10.00,0" for i in range(6)]
    assert [c[1]["ip"] for c in calls] == [f"10.0.0.{i}/24" for i in range(1, 7)]
    assert {c[1]["cls"].__name__ for c in calls[:2]} == {"Client"}
    assert {c[1]["cls"].__name__ for c in calls[2:]} == {"Authority"}
    assert calls[2][1]["initial_balances"] == {
        "sta1": 10000, "sta1/u00001": 10000, "sta1/u00002": 10000,
        "sta2": 10000, "sta2/u00001": 10000, "sta2/u00002": 10000,
    }


def test_wireless_setup_preserves_radio_parameters_and_call_order(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["benchmark", "--routing", "spray-and-wait", "--medium", "mesh", "--no-mobility"])
    config = benchmark.build_config(benchmark.parse_args())
    calls = []

    class Net:
        def __init__(self, **kwargs):
            calls.append(("new", kwargs))

        def setPropagationModel(self, **kwargs):
            calls.append(("propagation", kwargs))

        def configureNodes(self):
            calls.append(("configure", {}))

        def build(self):
            calls.append(("build", {}))

    monkeypatch.setattr(scenarios, "Mininet_wifi", Net)
    monkeypatch.setattr(scenarios, "create_meshpay_nodes", lambda *args: (["client"], ["authority"]))
    monkeypatch.setattr(scenarios, "add_wireless_links", lambda net, nodes, medium: calls.append(("links", (nodes, medium))))
    monkeypatch.setattr(scenarios, "configure_mobility", lambda *args: calls.append(("mobility", {})))
    net, clients, authorities = scenarios.create_wireless_network(config, {})
    assert clients == ["client"] and authorities == ["authority"]
    assert [name for name, _ in calls] == ["new", "propagation", "configure", "links", "mobility", "build"]
    assert calls[0][1] == {"link": scenarios.wmediumd, "wmediumd_mode": scenarios.interference}
    assert calls[1][1] == {"model": "logNormalShadowing", "exp": 3.2, "variance": 2.0}
    assert calls[3][1] == (["client", "authority"], "mesh")


def test_transport_observation_preserves_input_and_existing_fields():
    event = {"event": "exchange_failed", "peer": "b", "time": 9, "node": "original"}
    normalized = normalize_router_event(event, "a", 12)
    assert normalized == event and normalized is not event
    assert normalize_router_event({"event": "received"}, "a", 12) == {
        "event": "received", "node": "a", "time": 12,
    }


def test_legacy_reader_preserves_leniency_and_strict_reader_rejects_corruption(tmp_path):
    missing = tmp_path / "missing"
    assert load_jsonl(missing) == []
    with pytest.raises(FileNotFoundError):
        read_jsonl_strict(missing)
    log = tmp_path / "events.jsonl"
    log.write_text('{"event":"created","time":1}\ncorrupt\n\n')
    assert load_jsonl(log) == [{"event": "created", "time": 1}]
    with pytest.raises(ValueError, match=":2:"):
        read_jsonl_strict(log, events=True)
    log.write_text('{"event":"created","time":"nan"}\n')
    with pytest.raises(ValueError, match="finite"):
        read_jsonl_strict(log, events=True)


@pytest.fixture
def measured_run(tmp_path):
    target = tmp_path / "run"
    shutil.copytree(FIXTURES / "benign_preflight", target)
    return target


def test_complete_metrics_match_pre_refactor_on_measured_fixture(measured_run):
    report = json.loads((measured_run / "benchmark.json").read_text())
    actual = collect_payment_metrics(measured_run, report["timing"]["started_at"], report["timing"]["ended_at"])
    actual.pop("paths")
    digest = hashlib.sha256(json.dumps(actual, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    expected = json.loads((FIXTURES / "refactor_reference.json").read_text())["payment_metrics_sha256_without_paths"]
    assert digest == expected


def test_replay_preserves_resolved_config_except_new_output(monkeypatch, tmp_path):
    config = json.loads((FIXTURES / "benign_preflight/benchmark_config.json").read_text())
    command = replay_command(config, tmp_path / "fresh")
    monkeypatch.setattr(sys, "argv", command[1:])
    actual = benchmark.build_config(benchmark.parse_args()).to_dict()
    for key in actual:
        if key not in {"clean", "log_dir"}:
            assert actual[key] == config.get(key, {"relay_policy": "honest", "relay_probability": 0.0,
                                                       "relay_delay_s": 0.0, "relay_targets": None,
                                                       "static_topology": "line",
                                                       "propagation_exp": 3.2,
                                                       "max_bundles_per_exchange": 64,
                                                       "max_bytes_per_exchange": 1048576,
                                                       "max_store_bundles": 0,
                                                       "max_store_bytes": 0,
                                                       "mobility_profile": "uniform",
                                                       "wifi_mode": "g",
                                                       "channel": 5,
                                                       "bw_mhz": 20,
                                                       "radio_model_version": 1,
                                                       "radio_aggregate_limit": 16}.get(key)), key
    assert actual["clean"] is False
    assert actual["log_dir"] == str(tmp_path / "fresh")


def test_run_reservation_is_immutable_and_copies_config(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    output = tmp_path / "run"
    config = {"seed": 20, "nested": {"value": 1}}
    manifest = reserve_run(output, config, root=source, baseline_id="baseline", command=["python"])
    config["nested"]["value"] = 7
    assert json.loads((output / "requested_config.json").read_text())["nested"]["value"] == 1
    assert manifest["scientific_validation"] == "NOT_IMPLEMENTED"
    before = (output / "manifest.json").read_bytes()
    with pytest.raises(FileExistsError):
        reserve_run(output, config, root=source, baseline_id="different", command=[])
    with pytest.raises(FileExistsError):
        write_new_json(output / "manifest.json", {})
    assert (output / "manifest.json").read_bytes() == before


def test_runner_surfaces_worker_traceback_in_status_reason(tmp_path):
    log = tmp_path / "console.log"
    log.write_text("startup\nTraceback (most recent call last):\nNameError: missing threading\n")
    assert "NameError: missing threading" in failure_reason(1, None, log)
    assert failure_reason(0, None, log) is None
    assert failure_reason(None, "launch failed", log) == "launch failed"
