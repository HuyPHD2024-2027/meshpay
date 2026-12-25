import math
import time
from test_quorum_policy import _approval_bundle, _req_bundle
from meshpay.dtn.routing.rapid_deadline import RapidDeadlineRouter,gain
from meshpay.dtn.store import BundleStore
from meshpay.experiments.mobility.icdcs_three import cells,make,archive,checksum


def test_atomic_byte_merge(tmp_path):
    a,b = _req_bundle("a"),_req_bundle("b",sender="sta2")
    v=_approval_bundle("a","auth1")
    store=BundleStore(tmp_path,node="sta1",max_bytes=a.size_bytes+v.size_bytes,quorum_policy="full")
    assert store.save(a) and store.save(b) and store.save(v)
    assert store.has(a.bundle_id) and store.has(v.bundle_id) and not store.has(b.bundle_id)
    assert not store.save(_approval_bundle("a","auth2"))
    assert store.has(v.bundle_id) and store.peak_payload==store.max_bytes


def test_rapid(tmp_path):
    r=RapidDeadlineRouter("sta3",tmp_path,max_store_bytes=131072)
    b=_req_bundle("g")
    b.dst="group:authorities"
    now=time.time()
    r.rates["sta4","auth1"]=.1
    r.rates["sta4","auth2"]=.1
    expected=2*gain(b.created_at+b.ttl-now,0,.1)/b.size_bytes
    assert math.isclose(r.utility(b,"sta4",now),expected)
    r.receipts[b.bundle_id,"auth1"]=now+90
    assert math.isclose(r.utility(b,"sta4",now),expected/2)
    assert r.select_bundles_for_peer(set(),"auth2",[b])==[b]
    assert not r.select_bundles_for_peer({b.bundle_id},"auth2",[b])
    assert not r._bounded_bundles([b],r.max_bytes_per_exchange)
    assert r.summary_metadata()["receipts"]
    assert gain(10,.2,.1)<gain(10,0,.1)


def test_matrix(tmp_path):
    for suite in ("pilot","baseline"):
        cases=list(cells(suite))
        assert len(set(cases))==len(cases)==30
        for c in cases:
            dest,spec=make(tmp_path,suite,c,"test")
            assert not dest.exists() and spec["store"]==0 and spec["byte_cap"]>0
            assert spec["routing"] in spec["command"]
            assert spec["environment"]["MESHPAY_REQUEST_EXPIRY"]=="1"
    assert not list(tmp_path.iterdir())


def test_archive(tmp_path):
    root=tmp_path/"cell"
    root.mkdir()
    (root/"manifest.json").write_text("{}")
    result=archive(root,tmp_path/"out.tar.gz")
    assert result["files"]["manifest.json"]==checksum(root/"manifest.json")
    assert result["sha256"]==checksum(tmp_path/"out.tar.gz")
