from __future__ import annotations

import sys

import pytest

from examples import meshpay_benchmark as benchmark
from scripts import run_meshpay_benchmark_matrix as matrix


def test_legacy_single_run_defaults(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["benchmark", "--routing", "spray-and-wait"])
    config = benchmark.build_config(benchmark.parse_args())
    assert (config.area_width, config.area_height) == (200.0, 200.0)
    assert (config.min_velocity, config.max_velocity, config.mobility_start) == (0.5, 2.0, 1.0)


def test_compact_grid_25_requires_declared_count_and_area(monkeypatch):
    args = ["benchmark", "--routing", "spray-and-wait", "--medium", "adhoc",
            "--clients", "21", "--authorities", "4", "--node-range", "30",
            "--area-width", "120", "--area-height", "120", "--no-mobility",
            "--static-topology", "compact_grid_25"]
    monkeypatch.setattr(sys, "argv", args)
    config = benchmark.build_config(benchmark.parse_args())
    assert (config.clients + config.authorities, config.node_range) == (25, 30)
    for changed in (["--clients", "20"], ["--area-width", "119"], ["--medium", "mesh"]):
        candidate = list(args)
        candidate[candidate.index(changed[0]) + 1] = changed[1]
        monkeypatch.setattr(sys, "argv", candidate)
        with pytest.raises(ValueError, match="compact_grid_25"):
            benchmark.build_config(benchmark.parse_args())


def test_propagation_exponent_is_explicit_and_validated(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["benchmark", "--routing", "spray-and-wait",
                                     "--propagation-exp", "4.0"])
    assert benchmark.build_config(benchmark.parse_args()).propagation_exp == 4.0
    for value in ("nan", "1.9", "6.1"):
        monkeypatch.setattr(sys, "argv", ["benchmark", "--routing", "spray-and-wait",
                                         "--propagation-exp", value])
        with pytest.raises(ValueError, match="propagation-exp"):
            benchmark.build_config(benchmark.parse_args())


@pytest.mark.parametrize("static", [False, True])
def test_matrix_applies_declared_mobility_parameters(monkeypatch, tmp_path, static):
    arguments = [
        "matrix", "--clients", "2", "--authorities", "4", "--ranges", "300",
        "--routing", "spray-and-wait", "--speeds", "8:12",
        "--area-width", "180", "--area-height", "160", "--mobility-start", "3",
        "--duration", "20", "--payment-rate", "0.2",
    ]
    if static:
        arguments.append("--no-mobility")
    monkeypatch.setattr(sys, "argv", arguments)
    spec = matrix.build_specs(matrix.parse_args())[0]
    command = matrix.command_for(spec, tmp_path / "run", use_sudo=False)
    monkeypatch.setattr(sys, "argv", command[1:])
    config = benchmark.build_config(benchmark.parse_args())
    for field, expected in {
        "area_width": spec.area_width, "area_height": spec.area_height,
        "min_velocity": spec.speed.min_velocity, "max_velocity": spec.speed.max_velocity,
        "mobility_start": spec.mobility_start, "no_mobility": static,
        "seed": spec.seed, "run_fingerprint": spec.fingerprint,
    }.items():
        assert getattr(config, field) == expected, field


@pytest.mark.parametrize("flag,value", [
    ("--area-width", "0"), ("--area-height", "-1"),
    ("--min-velocity", "0"), ("--max-velocity", "0.1"),
    ("--mobility-start", "-1"), ("--area-width", "nan"),
    ("--max-velocity", "inf"),
])
def test_invalid_geometry_and_mobility_fail_before_startup(monkeypatch, flag, value):
    monkeypatch.setattr(sys, "argv", ["benchmark", "--routing", "epidemic", flag, value])
    with pytest.raises(ValueError):
        benchmark.build_config(benchmark.parse_args())


def test_resolved_parameters_reach_station_and_mobility_setup(monkeypatch):
    monkeypatch.setattr(sys, "argv", [
        "benchmark", "--routing", "spray-and-wait", "--area-width", "180",
        "--area-height", "160", "--min-velocity", "8", "--max-velocity", "12",
        "--mobility-start", "3", "--seed", "29",
    ])
    config = benchmark.build_config(benchmark.parse_args())
    params = benchmark.station_params(1, "10.0.0.1/24", config)
    assert (params["max_x"], params["max_y"], params["min_v"], params["max_v"]) == (180, 160, 8, 12)

    class NetworkRecorder:
        def setMobilityModel(self, **kwargs):
            self.mobility = kwargs

    net = NetworkRecorder()
    benchmark.configure_mobility(net, config)
    assert net.mobility == {
        "time": 3, "model": "RandomDirection", "max_x": 180, "max_y": 160, "seed": 29,
    }
