from pathlib import Path
import json
import tarfile
import pytest
from meshpay.experiments.benchmark.result_archive import archive, completed_campaign


def test_archive_verified_and_removes_only_selected(tmp_path):
    run=tmp_path/"run"
    run.mkdir()
    (run/"benchmark.json").write_text('{"result":1}')
    (run/"traces").mkdir()
    (run/"traces/raw.gz").write_bytes(b"raw")
    sibling=tmp_path/"other"
    sibling.mkdir()
    result=archive(run,remove=True)
    assert not run.exists() and sibling.exists()
    with tarfile.open(result) as tar:
        assert tar.extractfile("run/traces/raw.gz").read()==b"raw"


def test_existing_archive_preserves_source(tmp_path):
    run=tmp_path/"run"
    run.mkdir()
    (run/"report").write_text("data")
    result=archive(run)
    with pytest.raises(FileExistsError):
        archive(run,remove=True)
    assert run.exists() and result.exists()


def test_symlink_rejected(tmp_path):
    run=tmp_path/"run"
    run.mkdir()
    (run/"link").symlink_to(tmp_path)
    with pytest.raises(ValueError):
        archive(run,remove=True)
    assert run.exists()


def test_only_verified_campaign(tmp_path):
    (tmp_path/"analysis").mkdir()
    (tmp_path/"static2").mkdir()
    (tmp_path/"static2/phase1_status.json").write_text('{"exit_code":0}')
    report=tmp_path/"analysis/phase1_report.json"
    report.write_text(json.dumps([dict(run_id="static2",status="observed",baseline_comparable=True)]))
    assert completed_campaign(tmp_path)
    (tmp_path/"mobile2").mkdir()
    assert not completed_campaign(tmp_path)


def test_summary_and_shrink(tmp_path):
    from meshpay.experiments.benchmark.result_archive import summary_archive, shrink_archive
    run=tmp_path/"run"
    run.mkdir()
    (run/"benchmark.json").write_text('{"result":1}')
    (run/"radio_v2.jsonl.gz").write_bytes(b"raw")
    full=archive(run)
    reduced=shrink_archive(full)
    assert full.exists()
    with tarfile.open(reduced) as tar:
        assert tar.getnames()==["run/benchmark.json"]
    full.unlink()
    final=summary_archive(run,remove=True)
    assert not run.exists()
    with tarfile.open(final) as tar:
        assert tar.getnames()==["run/benchmark.json"]
