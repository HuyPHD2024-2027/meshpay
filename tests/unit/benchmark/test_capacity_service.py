from meshpay.analysis.capacity_service import simulate


def test_response_requires_later_exchange():
    p=[{"order_id":"p","collector":"u","created_at":0}]
    attempts=[(0,1,"u","a",True),(1,1,"u","a",True)]
    result,counts=simulate(p,{"a":1},attempts,3,1,1,32,0)
    assert result=={"p":2}
    assert counts["new_replicas"]==2


def test_shared_slot_and_batch_limit():
    p=[{"order_id":k,"collector":"u","created_at":0} for k in ("p","q")]
    attempts=[(0,1,"u","a",True),(0,1,"u","b",True),
              (1,1,"u","a",True),(2,1,"u","a",True)]
    result,counts=simulate(p,{"a":1},attempts,4,1,1,1,0)
    assert counts["capacity_refused"]==1
    assert result=={"p":2,"q":3}


def test_failed_attempt_occupies_slot():
    p=[{"order_id":"p","collector":"u","created_at":0}]
    attempts=[(0,2,"u","a",False),(1,1,"u","a",True)]
    result,counts=simulate(p,{"a":1},attempts,4,1,1,32,0)
    assert result=={}
    assert counts["capacity_refused"]==1
    assert counts["completed"]==1
