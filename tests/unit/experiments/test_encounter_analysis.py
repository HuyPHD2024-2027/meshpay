import math
import json
from argparse import Namespace
from pathlib import Path

from meshpay.experiments.mobility.encounter_analysis import (
    finite_rectangle_rate, km_cdf, pair_records, relative_speed_mean,
)
from meshpay.experiments.mobility.encounter_campaign import resolved_config, validate_speed
from meshpay.experiments.mobility.meshpay_trace_comparison import relative_displacement_speed
from meshpay.experiments.mobility.meshpay_replication import build_command
import pytest


def trace(times, positions):
    return [{"elapsed_s": t, "positions": dict(zip(("a", "b", "c"), row))}
            for t, row in zip(times, positions)]


def test_crossings_initial_inside_and_censoring():
    samples = trace([0, 1, 2, 3], [
        [(0, 0), (1, 0), (10, 0)],
        [(0, 0), (4, 0), (10, 0)],
        [(0, 0), (1, 0), (10, 0)],
        [(0, 0), (4, 0), (10, 0)],
    ])
    rows = pair_records(samples, ["a", "b", "c"], 2)
    ab = next(r for r in rows if r["pair"] == "a-b")
    ac = next(r for r in rows if r["pair"] == "a-c")
    assert ab["initial_inside"] and ab["crossings"] == 1
    assert ab["complete_contact_durations"] == 1
    assert ac["first_wait_censored"] and ac["wait_horizon_s"] == 3
    assert km_cdf(rows, [1, 3])[0]["eligible_pairs"] == 2


def test_missing_samples_and_unequal_horizons():
    short = trace([0, 1, 2], [[(0, 0), (4, 0), (10, 0)],
                              [(0, 0), None, (10, 0)],
                              [(0, 0), (1, 0), (10, 0)]])
    long = trace([0, 1, 4], [[(0, 0), (4, 0), (10, 0)],
                             [(0, 0), (1, 0), (10, 0)],
                             [(0, 0), (4, 0), (10, 0)]])
    a = pair_records(short, ["a", "b", "c"], 2)[0]
    b = pair_records(long, ["a", "b", "c"], 2)[0]
    assert a["missing_samples"] == 1 and a["crossings"] == 0
    assert b["first_wait_s"] == 1 and b["wait_horizon_s"] == 4
    assert math.isclose(km_cdf([a, b], [1])[0]["empirical_cdf"], 1)


def test_wall_clock_speed_rejects_mismatch_and_missing_positions():
    samples = [{"monotonic_s": float(t), "positions": {"sta1": [float(t), 0]}}
               for t in range(10)]
    assert validate_speed(samples, ["sta1"], 0.5, 2, 9, 1)["sta1"]["median_mps"] == 1
    with pytest.raises(ValueError, match="speed"):
        validate_speed(samples, ["sta1"], 2, 3, 9, 1)
    samples[3]["positions"]["sta1"] = None
    with pytest.raises(ValueError, match="position steps"):
        validate_speed(samples, ["sta1"], 0.5, 2, 9, 1)


def test_resolved_run_config_is_json_serializable():
    args = Namespace(output_root=Path("results/encounter_rate_rd_smoke"),
                     seeds=[20], duration_s=30)
    config = resolved_config(args, 20, ["sta1", "auth1"])
    assert json.loads(json.dumps(config))["output_root"] == str(args.output_root)
    assert config["seed"] == 20
    assert config["mininet_velocity_factor"] == 5


def test_events_and_censoring_tied_at_final_sample():
    rows = [dict(initial_inside=False, missing_samples=0, first_wait_s=900,
                 wait_horizon_s=900),
            dict(initial_inside=False, missing_samples=0, first_wait_s=None,
                 wait_horizon_s=900)]
    assert km_cdf(rows, [900])[0]["empirical_cdf"] == 0.5


def test_timestamp_jitter_uses_configured_sample_grid():
    rows = trace([0.0001, 0.9998, 2.0002], [
        [(0, 0), (4, 0), (10, 0)],
        [(0, 0), (1, 0), (10, 0)],
        [(0, 0), (4, 0), (10, 0)],
    ])
    record = pair_records(rows, ["a", "b", "c"], 2, sample_interval_s=1)[0]
    assert record["first_wait_s"] == 1
    assert record["wait_horizon_s"] == 2


def test_time_weighting_reduces_relative_speed_for_distance_based_flights():
    uniform = relative_speed_mean(0.5, 2, steps=48)
    weighted = relative_speed_mean(0.5, 2, steps=48, time_weighted=True)
    assert 1.68 < uniform < 1.70
    assert 1.47 < weighted < 1.49


def test_finite_rectangle_flux_and_outside_conditioning():
    rate, inside, factor = finite_rectangle_rate(200, 160, 30, 1.477614)
    assert math.isclose(inside, 0.0760965512, abs_tol=1e-8)
    assert math.isclose(factor, 0.7940932924, abs_tol=1e-8)
    assert math.isclose(rate, 0.0023812621, abs_tol=1e-8)
    with pytest.raises(ValueError, match="radius"):
        finite_rectangle_rate(200, 160, 161, 1.0)


def test_meshpay_trace_relative_speed_uses_monotonic_samples():
    raw = [
        {"monotonic_ns": 10_000_000_000,
         "positions": {"sta1": [0, 0, 0], "auth1": [3, 0, 0]}},
        {"monotonic_ns": 11_000_000_000,
         "positions": {"sta1": [1, 0, 0], "auth1": [3, 0, 0]}},
    ]
    total, count = relative_displacement_speed(raw, ["sta1", "auth1"])
    assert (total, count) == (1, 1)


def test_replication_replaces_only_seed_and_output_directory():
    manifest = {"command": ["python3", "benchmark.py", "--seed", "20",
                            "--payment-rate", "2", "--log-dir", "old"]}
    command = build_command(manifest, 25, Path("new/mobile2_seed25"))
    assert command == ["python3", "benchmark.py", "--seed", "25",
                       "--payment-rate", "2", "--log-dir", "new/mobile2_seed25"]
