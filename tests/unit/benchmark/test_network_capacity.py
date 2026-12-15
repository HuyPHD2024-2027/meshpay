from meshpay.analysis.network_capacity import occupancy, summarize


def test_occupancy_clipping():
    r=occupancy([(-1,2),(1,4),(4,7)],0,5,2)
    assert r["slot_seconds"]==6
    assert r["peak"]==2
    assert r["utilization"]==0.6
    assert r["saturated_fraction"]==0.2


def test_capacity_deduplicates_and_excludes_injection():
    def e(name,t,**kw):
        return dict(node="u",event=name,time=t,**kw)
    events=[
        e("received",-1,bundle_id="old",src="a",dst="u",size_bytes=10),
        e("phase1_attempt_admitted",-0.5,attempt_id="x"),
        e("received",1,bundle_id="old",src="a",dst="u",size_bytes=10),
        e("received",1,bundle_id="local",src="u",dst="a",size_bytes=10),
        e("received",2,bundle_id="new",src="a",dst="u",size_bytes=20,hops=["a","u"]),
        e("received",2.5,bundle_id="new",src="a",dst="u",size_bytes=20),
        e("phase1_attempt_finished",3,attempt_id="x",admitted=True,success=True),
        e("phase1_inbound_admitted",4,socket_id=1),
    ]
    r=summarize(events,0,5,4,8)
    assert r["counts"]["distinct_nonlocal_admissions"]==1
    assert r["counts"]["distinct_destination_admissions"]==1
    assert r["distinct_nonlocal_admissions_per_s"]==0.2
    assert r["outbound"]["slot_seconds"]==3
    assert r["inbound"]["slot_seconds"]==1
    assert r["counts"]["in_open_at_end"]==1
