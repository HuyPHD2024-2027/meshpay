from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil
import sys

import pytest

from dtn import config as dtn_config
from dtn.router import DTNRouter
from examples import meshpay_benchmark as benchmark
from meshpay.benchmark.normalized_config import resolve_legacy_transport
from meshpay.benchmark.preflight import review_preflight


@pytest.mark.parametrize("medium,values,expected", [
    ("mesh", (5, 15, 5), (10, 30, 10)), ("adhoc", (5, 15, 5), (5, 15, 5)),
    ("mesh", (20, 60, 25), (20, 60, 25)), ("adhoc", (20, 60, 25), (20, 60, 25)),
])
def test_canonical_timeout_resolution_matches_router(tmp_path, medium, values, expected):
    router = DTNRouter("a", tmp_path, discovery_mode=medium, connect_timeout=values[0],
                       socket_timeout=values[1], max_backoff=values[2])
    assert dtn_config.effective_timeouts(medium, *values) == expected
    assert (router.connect_timeout, router.socket_timeout, router.max_backoff) == expected


def test_payment_transport_defaults_are_explicit_not_standalone_ttl(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["benchmark", "--routing", "spray-and-wait", "--medium", "mesh"])
    resolved = resolve_legacy_transport(benchmark.build_config(benchmark.parse_args()))
    assert resolved.payment_bundle_ttl_s == 900
    assert dtn_config.DEFAULT_BUNDLE_TTL == 120
    assert resolved.spray_initial_copies == 32
    assert resolved.buffer_capacity_bundles is None
    assert resolved.buffer_policy == "legacy_unbounded_in_memory"
    with pytest.raises(ValueError):
        replace(resolved, buffer_policy="bounded").validate()


def test_manifest_provenance_is_recognized_and_tampering_rejected(tmp_path):
    run = tmp_path / "run"
    shutil.copytree(Path(__file__).parent / "fixtures/benign_preflight", run)
    requested = json.loads((run / "benchmark_config.json").read_text())
    (run / "requested_config.json").write_text(json.dumps(requested))
    canonical = json.dumps(requested, sort_keys=True, separators=(",", ":"), allow_nan=False)
    manifest = {"configuration_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
                "source_hashes": {"source.py": "a" * 64}, "python": "3.12", "platform": "Linux",
                "versions": {"mininet-wifi": "2.7"}}
    path = run / "manifest.json"
    path.write_text(json.dumps(manifest))
    result = review_preflight(run)
    assert result["preflight_status"] == "PASS"
    assert result["checks"]["launch_manifest_consistency"]
    assert not any(note.startswith("No launch-time manifest") for note in result["limitations"])
    manifest["configuration_sha256"] = "0" * 64
    path.write_text(json.dumps(manifest))
    assert review_preflight(run)["preflight_status"] == "FAIL"
