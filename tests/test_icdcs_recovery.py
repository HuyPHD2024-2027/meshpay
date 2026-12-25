import json
import pytest
from meshpay.experiments.mobility import icdcs_recovery as recovery
from meshpay.experiments.mobility.icdcs_three import archive,resume_archive


def paths(root):
    dest=root/"active"/"pilot"/"30-reference-rapid"
    dest.mkdir(parents=True)
    spec={"seed":30}
    (dest/"manifest.json").write_text(json.dumps(spec))
    return dest,root/"cell.tar.gz",spec


def test_preserve_interrupted_and_partial(tmp_path):
    dest,target,spec=paths(tmp_path)
    target.with_suffix(".partial").write_bytes(b"partial")
    assert not recovery.recover(dest,target,spec,tmp_path)
    assert not dest.exists()
    assert len(list((tmp_path/"interrupted/pilot").glob("*/manifest.json")))==1
    assert next(tmp_path.glob("*.partial.*")).read_bytes()==b"partial"


def test_recover_after_archive_rename(tmp_path):
    dest,target,spec=paths(tmp_path)
    (dest/"completed.json").write_text("{}")
    info=archive(dest,target)
    assert recovery.recover(dest,target,spec,tmp_path)
    assert resume_archive(dest,target)==info
    (dest/"completed.json").write_text("changed")
    with pytest.raises(recovery.StopCampaign):
        resume_archive(dest,target)


def test_refuse_mismatch_or_invalid(tmp_path):
    dest,target,spec=paths(tmp_path)
    with pytest.raises(recovery.StopCampaign):
        recovery.recover(dest,target,{},tmp_path)
    (dest/"invalid.txt").touch()
    with pytest.raises(recovery.StopCampaign):
        recovery.recover(dest,target,spec,tmp_path)
    assert dest.exists()


def test_retry_limit(tmp_path):
    dest,target,spec=paths(tmp_path)
    for _ in range(4):
        assert not recovery.recover(dest,target,spec,tmp_path)
        dest.mkdir()
    with pytest.raises(recovery.StopCampaign):
        recovery.recover(dest,target,spec,tmp_path)


def test_memory_wait_and_ac(tmp_path,monkeypatch):
    power=tmp_path/"online"
    power.write_text("1")
    monkeypatch.setattr(recovery,"AC",power)
    values=iter([10,20,recovery.MIN_AVAILABLE_KIB])
    waits=[]
    monkeypatch.setattr(recovery,"available_kib",lambda:next(values))
    monkeypatch.setattr(recovery.time,"sleep",waits.append)
    recovery.wait_ready()
    assert waits==[60,60]
    power.write_text("0")
    with pytest.raises(recovery.StopCampaign):
        recovery.wait_ready()
