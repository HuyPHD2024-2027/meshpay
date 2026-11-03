from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import shutil
import sys

import pytest

from attacks.lifecycle import AttackLifecycle
from attacks.controller import BenchmarkAttack
from dtn.observations import normalize_router_event
from examples import meshpay_benchmark as benchmark
from meshpay.benchmark import payment_config, scenarios, collectors
from meshpay.benchmark.log_io import load_jsonl, read_jsonl_strict
from meshpay.benchmark.preflight import compare_preflights, review_preflight
from meshpay.benchmark.payment_metrics import collect_payment_metrics
from meshpay.benchmark.run_artifacts import reserve_run, write_new_json
from scripts.run_meshpay_preflight import replay_command
from scripts import run_meshpay_preflight as runner


FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("module,key,methods", [
    (scenarios, "scenarios", False), (collectors, "collectors", False),
])
def test_extracted_definitions_match_pre_refactor_ast(module, key, methods):
    """Compare against frozen pre-extraction definitions, ignoring source lines."""
    expected = json.loads((FIXTURES / "refactor_reference.json").read_text())[key]
    tree = ast.parse(Path(module.__file__).read_text())
    nodes = next(n for n in tree.body if isinstance(n, ast.ClassDef)).body if methods else tree.body
    # Gate 3 extends station_params with an opt-in static redundant topology.
    intentional = {"station_params"} if key == "scenarios" else set()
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


def test_measured_preflight_counts_and_limits(measured_run):
    result = review_preflight(measured_run)
    assert result["preflight_status"] == "PASS", result["findings"]
    assert result["scientific_eligibility"] == "INVALID"
    assert result["observations"]["payments_confirmed"] == 4
    assert result["observations"]["payments_accepted"] == 2
    assert result["observations"]["epoch_thresholds"] == {"0": 666667}
    assert result["observations"]["network_rx_bytes"] == 1919860
    assert result["observations"]["approval_returns"] == 14


def test_complete_metrics_match_pre_refactor_on_measured_fixture(measured_run):
    report = json.loads((measured_run / "benchmark.json").read_text())
    actual = collect_payment_metrics(measured_run, report["timing"]["started_at"], report["timing"]["ended_at"])
    actual.pop("paths")
    digest = hashlib.sha256(json.dumps(actual, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    expected = json.loads((FIXTURES / "refactor_reference.json").read_text())["payment_metrics_sha256_without_paths"]
    assert digest == expected


def test_equivalence_normalizes_ids_paths_and_wall_clock(measured_run, tmp_path):
    baseline = FIXTURES / "benign_preflight"
    log = measured_run / "payment.log"
    events = [json.loads(line) for line in log.read_text().splitlines()]
    for event in events:
        event["time"] += 1000
        if "order_id" in event:
            event["order_id"] = "new-" + event["order_id"]
    log.write_text("".join(json.dumps(e) + "\n" for e in events))
    path = measured_run / "benchmark_config.json"
    config = json.loads(path.read_text())
    config.update(log_dir=str(tmp_path), clean=False)
    path.write_text(json.dumps(config))
    assert all(compare_preflights(baseline, measured_run).values())


def test_equivalence_rejects_changed_logical_workload(measured_run):
    path = measured_run / "payment.log"
    events = [json.loads(line) for line in path.read_text().splitlines()]
    next(e for e in events if e["event"] == "payment_created")["amount"] = 999
    path.write_text("".join(json.dumps(e) + "\n" for e in events))
    assert not compare_preflights(FIXTURES / "benign_preflight", measured_run)["matched_logical_workload"]


@pytest.mark.parametrize("fault,expected", [
    ("duplicate_signer", "FAIL"), ("missing_return", "FAIL"),
    ("wrong_counts", "FAIL"), ("missing_log", "INVALID"), ("bad_json", "INVALID"),
])
def test_preflight_cannot_pass_missing_or_inconsistent_evidence(measured_run, fault, expected):
    log = measured_run / "payment.log"
    events = [json.loads(line) for line in log.read_text().splitlines()]
    if fault == "duplicate_signer":
        event = next(e for e in events if e["event"] == "confirmation_created")
        event["signers"][1] = event["signers"][0]
    elif fault == "missing_return":
        events = [e for e in events if not (e["event"] == "payment_payload_delivered"
                  and e.get("payload_type") == "signed_transfer_order")]
    elif fault == "wrong_counts":
        p = measured_run / "benchmark.json"
        report = json.loads(p.read_text())
        report["payment_metrics"]["summary"]["payments_confirmed"] = 5
        p.write_text(json.dumps(report))
    elif fault == "missing_log":
        (measured_run / "network_raw.jsonl").unlink()
    elif fault == "bad_json":
        log.write_text("corrupt\n")
    if fault in {"duplicate_signer", "missing_return"}:
        log.write_text("".join(json.dumps(e) + "\n" for e in events))
    result = review_preflight(measured_run)
    assert result["preflight_status"] == expected
    assert result["scientific_eligibility"] == "INVALID"
    assert result["findings"]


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
                                                       "propagation_exp": 3.2}.get(key)), key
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


def test_runner_captures_child_output(tmp_path):
    code, failure = runner.run_child([sys.executable, "-c", "print('child completed')"], tmp_path, timeout=10)
    assert code == 0 and failure is None
    assert (tmp_path / "console.log").read_text().strip() == "child completed"


def test_runner_surfaces_worker_traceback_in_status_reason(tmp_path):
    log = tmp_path / "console.log"
    log.write_text("startup\nTraceback (most recent call last):\nNameError: missing threading\n")
    assert "NameError: missing threading" in runner.failure_reason(1, None, log)
    assert runner.failure_reason(0, None, log) is None
    assert runner.failure_reason(None, "launch failed", log) == "launch failed"


def test_runner_interrupts_only_its_child_group_on_timeout(monkeypatch, tmp_path):
    signals = []

    class Child:
        pid = 12345
        calls = 0

        def wait(self, timeout):
            self.calls += 1
            if self.calls == 1:
                raise runner.subprocess.TimeoutExpired(["worker"], timeout)
            return 130

    monkeypatch.setattr(runner.subprocess, "Popen", lambda *args, **kwargs: Child())
    monkeypatch.setattr(runner.os, "killpg", lambda pid, sig: signals.append((pid, sig)))
    code, failure = runner.run_child(["worker"], tmp_path, timeout=1)
    assert code == 130 and "TimeoutExpired" in failure
    assert signals == [(12345, runner.signal.SIGINT)]
