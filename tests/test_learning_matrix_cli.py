from __future__ import annotations

import json
import subprocess
import sys

from examples import meshpay_benchmark


def run_matrix(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/run_meshpay_benchmark_matrix.py", "--no-sudo", *args],
        check=True,
        text=True,
        capture_output=True,
    )


def test_learning_router_cli_forwards_resolved_settings(tmp_path):
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({
        "routing": ["local-q"],
        "learning": {"learning_mode": "online", "learning_byte_fraction": 0.25},
        "clients": [4],
        "authorities": [4],
        "ranges": [25],
        "speeds": ["1:1"],
        "payment_rate": [1],
        "seed": [20],
    }), encoding="utf-8")

    completed = run_matrix("--profile", str(profile), "--save-model-dir", "models/out")

    assert "--routing local-q" in completed.stdout
    assert "--learning-mode online" in completed.stdout
    assert "--learning-byte-fraction 0.25" in completed.stdout
    assert "--save-model-dir models/out" in completed.stdout


def test_explicit_cli_overrides_profile_defaults(tmp_path):
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"routing": ["local-q"], "learning_mode": "online"}), encoding="utf-8")

    completed = run_matrix(
        "--profile", str(profile), "--routing", "ca-fel", "--learning-mode", "frozen",
    )

    assert "--routing ca-fel" in completed.stdout
    assert "--learning-mode frozen" in completed.stdout


def test_classical_router_records_model_operations_as_not_applicable(monkeypatch):
    monkeypatch.setattr(sys, "argv", [
        "meshpay_benchmark.py", "--routing", "epidemic", "--learning-mode", "online",
        "--load-model-dir", "models/in",
    ])

    config = meshpay_benchmark.build_config(meshpay_benchmark.parse_args())

    assert config.requested_learning_mode == "online"
    assert config.learning_mode == "not_applicable"
    assert config.load_model_dir is None
    assert config.save_model_dir is None
