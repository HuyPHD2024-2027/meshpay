from __future__ import annotations

import numpy as np

from scripts.packet_loss.generate_dummy_attack_data import build_models_for_loss
from scripts.synthetic_attack_figures import (
    ROUTINGS,
    base_series,
    generate_samples,
    phase_safe_bins,
)
from scripts.targeted_load.generate_dummy_load_throughput import build_models as build_targeted_models


DURATION = 660.0
ATTACK_START = 240.0
ATTACK_STOP = 360.0
BIN_WIDTH = 20.0
PAYMENT_RATE = 6.0


def _bins():
    return phase_safe_bins(DURATION, ATTACK_START, ATTACK_STOP, BIN_WIDTH)


def _attack_endpoint(models):
    bins = _bins()
    values = {}
    for routing in ROUTINGS:
        tps, latency = base_series(bins, models[routing], ATTACK_START, ATTACK_STOP, DURATION)
        during = [index for index, item in enumerate(bins) if item[3] == "during"]
        values[routing] = (float(tps[during[-1]]), float(latency[during[-1]]))
    return values


def test_timeline_matches_authority_isolation_profile():
    bins = _bins()
    assert bins[0] == (0.0, 20.0, 10.0, "before")
    assert bins[11] == (220.0, 240.0, 230.0, "before")
    assert bins[12] == (240.0, 260.0, 250.0, "during")
    assert bins[17] == (340.0, 360.0, 350.0, "during")
    assert bins[18] == (360.0, 380.0, 370.0, "recovery")
    assert bins[-1] == (640.0, 660.0, 650.0, "recovery")
    assert len(bins) == 33


def test_targeted_load_routing_hypothesis_and_exact_50_tps_anchors():
    values = _attack_endpoint(build_targeted_models(50.0))
    assert values["spray-and-wait"][0] > values["prophet"][0] > values["epidemic"][0]
    assert values["epidemic"][1] > values["prophet"][1] > values["spray-and-wait"][1]
    assert np.isclose(values["epidemic"][0], 2.6)
    assert np.isclose(values["prophet"][1], 15.0)


def test_packet_loss_routing_hypothesis_and_exact_50_percent_anchors():
    values = _attack_endpoint(build_models_for_loss(0.5))
    assert values["prophet"][0] > values["spray-and-wait"][0] > values["epidemic"][0]
    assert values["epidemic"][1] > values["spray-and-wait"][1] > values["prophet"][1]
    assert np.isclose(values["epidemic"][1], 13.0)
    assert np.isclose(values["prophet"][0], 5.0)


def test_packet_loss_severity_is_monotonic():
    losses = [0.0, 0.25, 0.5, 0.8]
    values = [_attack_endpoint(build_models_for_loss(loss)) for loss in losses]
    for routing in ROUTINGS:
        tps = [value[routing][0] for value in values]
        latency = [value[routing][1] for value in values]
        assert all(left >= right for left, right in zip(tps, tps[1:]))
        assert all(left <= right for left, right in zip(latency, latency[1:]))


def test_samples_are_bounded_consistent_and_deterministic():
    bins = _bins()
    models = build_targeted_models(50.0)
    first = generate_samples(
        bins,
        models,
        duration=DURATION,
        attack_start=ATTACK_START,
        attack_stop=ATTACK_STOP,
        payment_rate=PAYMENT_RATE,
        runs=5,
        seed=21,
    )
    second = generate_samples(
        bins,
        models,
        duration=DURATION,
        attack_start=ATTACK_START,
        attack_stop=ATTACK_STOP,
        payment_rate=PAYMENT_RATE,
        runs=5,
        seed=21,
    )
    for routing in ROUTINGS:
        assert np.array_equal(first[routing]["tps"], second[routing]["tps"])
        assert np.all((0.0 <= first[routing]["tps"]) & (first[routing]["tps"] <= PAYMENT_RATE))
        assert np.all((0.0 <= first[routing]["median_latency_s"]) & (first[routing]["median_latency_s"] <= 30.0))
        assert np.all(first[routing]["p95_latency_s"] >= first[routing]["median_latency_s"])
        assert np.all(first[routing]["p95_latency_s"] <= 30.0)
