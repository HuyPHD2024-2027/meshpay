from meshpay.analysis.quorum_reachability import roundtrips


def slot(t,a,b):
    return (t,t+1,{a:{b},b:{a}})


def test_return_requires_later_slot():
    slots=[slot(0,"u","a"),slot(1,"u","a")]
    reached,returned=roundtrips(slots,"u",0,1,["a"])
    assert "a" in reached
    assert returned=={}
    _,returned=roundtrips(slots,"u",0,2,["a"])
    assert returned=={"a":2}


def test_temporal_multihop():
    slots=[slot(0,"u","r"),slot(1,"r","a"),
           slot(2,"r","a"),slot(3,"u","r")]
    _,returned=roundtrips(slots,"u",0,4,["a"])
    assert returned=={"a":4}


def test_wrong_edge_order():
    slots=[slot(0,"r","a"),slot(1,"u","r")]
    reached,returned=roundtrips(slots,"u",0,2,["a"])
    assert "a" not in reached
    assert returned=={}
