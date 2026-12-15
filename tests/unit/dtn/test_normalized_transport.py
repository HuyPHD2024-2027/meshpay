from __future__ import annotations
from meshpay.paths import ROOT

from dataclasses import replace
import sys

import pytest

from meshpay.dtn import config as dtn_config
from meshpay.dtn.router import DTNRouter
from meshpay.dtn.routing.spray_and_wait import DEFAULT_INITIAL_COPIES
from examples import meshpay_benchmark as benchmark
from meshpay.experiments.benchmark.normalized_config import resolve_legacy_transport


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
    assert dtn_config.DEFAULT_BUNDLE_TTL == 300.0
    assert resolved.spray_initial_copies == DEFAULT_INITIAL_COPIES
    assert resolved.buffer_capacity_bundles is None
    assert resolved.buffer_policy == "legacy_unbounded_in_memory"
    with pytest.raises(ValueError):
        replace(resolved, buffer_policy="bounded").validate()
