from __future__ import annotations
from meshpay.paths import ROOT

import json
import pytest

from meshpay.experiments.common.storage import cleanup_completed_run


def test_cleanup_requires_recomputation_and_only_deletes_registered_files(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "results.json").write_text('{"R":3,"Q_C":1}')
    (run / "verbose.log").write_text("debug\n")
    (run / "unrelated.log").write_text("preserve\n")
    with pytest.raises(ValueError, match="recomputation"):
        cleanup_completed_run(run, required=["results.json"], disposable=["verbose.log"],
                              verify=lambda: False, status="completed")
    assert (run / "verbose.log").exists()
    manifest = cleanup_completed_run(run, required=["results.json"],
                                     disposable=["verbose.log"], verify=lambda: True,
                                     status="completed")
    assert manifest["deleted"] == ["verbose.log"]
    assert (run / "unrelated.log").exists()
    assert json.loads((run / "storage_manifest.json").read_text())["retained"]["results.json"]


def test_cleanup_rejects_path_escape(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "results.json").write_text("{}")
    with pytest.raises(ValueError, match="relative"):
        cleanup_completed_run(run, required=["results.json"], disposable=["../outside"],
                              verify=lambda: True, status="completed")
