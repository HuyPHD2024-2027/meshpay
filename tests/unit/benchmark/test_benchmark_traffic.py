from __future__ import annotations
from experiments.paths import ROOT

import sys
import threading
from types import SimpleNamespace

import pytest

from examples import meshpay_benchmark as benchmark


@pytest.fixture
def traffic_environment(monkeypatch, tmp_path):
    """Exercise the real scheduler/executor without Mininet, radio or waiting."""
    monkeypatch.setattr(sys, "argv", [
        "benchmark", "--routing", "spray-and-wait", "--clients", "2",
        "--authorities", "4", "--accounts-per-station", "2",
        "--payment-rate", "1", "--duration", "1", "--max-submit-workers", "1",
        "--log-dir", str(tmp_path),
    ])
    config = benchmark.build_config(benchmark.parse_args())
    collectors = []

    class Sampler:
        def __init__(self, **kwargs):
            self.started = False
            self.stopped = False
            collectors.append(self)

        def start(self):
            self.started = True

        def stop(self):
            self.stopped = True

    class Runtime:
        authorities = [SimpleNamespace(name=f"auth{i}") for i in range(1, 5)]

        def __init__(self):
            self.payments = []
            self.events = []

        def configure_byzantine_phase_schedule(self, **kwargs):
            self.schedule = kwargs

        def pay_account(self, **kwargs):
            self.payments.append(kwargs)

        def record_event(self, event):
            self.events.append(event)

    clients = [SimpleNamespace(name=f"sta{i}", _lock=threading.RLock(),
                               can_pay_from=lambda *args: True) for i in range(1, 3)]
    monkeypatch.setattr(benchmark, "RawNetworkStatsCollector", Sampler)
    # One immediate submission reaches the target before any pacing wait.
    def unexpected_sleep(seconds):
        raise AssertionError("single-submission fixture must not need pacing")
    monkeypatch.setattr(benchmark, "time", SimpleNamespace(time=lambda: 100.0, sleep=unexpected_sleep))
    return config, clients, Runtime(), collectors


def test_real_traffic_scheduler_submits_and_preserves_sampler_for_drain(traffic_environment):
    config, clients, runtime, samplers = traffic_environment
    started, ended, sampler = benchmark.run_payment_traffic(runtime, clients, config)
    assert started == ended == 100.0
    assert len(runtime.payments) == 1
    payment = runtime.payments[0]
    assert payment["sender_account"] != payment["recipient_account"]
    assert payment["amount"] == 1 and payment["byzantine_phase"] == "always"
    assert runtime.events[-1]["event"] == "payment_submission_finished"
    assert runtime.events[-1]["submitted"] == 1
    assert sampler is samplers[0] and sampler.started and not sampler.stopped
    sampler.stop()


def test_sampler_stops_when_attack_startup_raises(traffic_environment):
    config, clients, runtime, samplers = traffic_environment

    class BrokenAttack:
        def start(self, started_at):
            raise RuntimeError("attack startup failed")

    with pytest.raises(RuntimeError, match="attack startup failed"):
        benchmark.run_payment_traffic(runtime, clients, config, BrokenAttack())
    assert samplers[0].started and samplers[0].stopped
    assert not runtime.payments


def test_sampler_stops_when_executor_startup_raises(monkeypatch, traffic_environment):
    config, clients, runtime, samplers = traffic_environment

    def broken_executor(**kwargs):
        raise RuntimeError("executor startup failed")

    monkeypatch.setattr(benchmark, "ThreadPoolExecutor", broken_executor)
    with pytest.raises(RuntimeError, match="executor startup failed"):
        benchmark.run_payment_traffic(runtime, clients, config)
    assert samplers[0].started and samplers[0].stopped
    assert not runtime.payments


def test_sampler_stops_when_submission_summary_cannot_be_recorded(traffic_environment):
    config, clients, runtime, samplers = traffic_environment

    def broken_record(event):
        raise RuntimeError("summary write failed")

    runtime.record_event = broken_record
    with pytest.raises(RuntimeError, match="summary write failed"):
        benchmark.run_payment_traffic(runtime, clients, config)
    assert len(runtime.payments) == 1
    assert samplers[0].started and samplers[0].stopped
