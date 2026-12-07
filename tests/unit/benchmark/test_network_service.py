from meshpay.analysis.network_service import arrival, simulate_payment


def test_arrival_exact_start_and_causality():
    events=[(0,2,"u","r"),(1,2,"r","a"),(2,3,"r","a")]
    assert arrival(events,[0,1,2],"u",0,10)=={"u":0,"r":2,"a":3}


def test_roundtrip_requires_forward_completion():
    events=[(0,1,"u","a"),(.5,.8,"a","u"),(1,2,"a","u")]
    starts=[e[0] for e in events]
    p={"created_at":0,"collector":"u"}
    assert simulate_payment(events,starts,p,{"a":1},3,0)==2
    assert simulate_payment(events,starts,p,{"a":1},1.5,0) is None
