from meshpay.analysis.contact_intervals import summarize


def position(t, near):
    positions = {"a": [0,0,0], "b": [5 if near else 50,0,0]}
    positions.update({f"other{i}": [1000+100*i,0,0] for i in range(22)})
    return dict(monotonic_ns=t*10**9, positions=positions)


def attempt(a,b,success=True,idx=1):
    return dict(event="phase1_attempt_finished", admitted=True, node="a",
        peer="b", attempt_id=idx, begin_ns=int(a*10**9), end_ns=int(b*10**9),
        success=success)


def test_complete_contact_and_after_departure():
    samples=[position(0,False),position(1,True),position(2,True),position(3,False)]
    report,rows,attempts=summarize(samples,[attempt(1.2,2.5),attempt(2.2,3.2,idx=2)])
    assert report["complete_contacts"]==1
    assert rows[0]["duration_s"]==2
    assert rows[0]["successful_attempts_within"]==1
    assert rows[0]["successful_attempts_after"]==1
    assert report["duration_bins"][1]["success_fraction"]==1
    assert len(attempts)==2


def test_censored_contact_not_in_duration_curve():
    report,rows,_=summarize([position(0,True),position(1,True)],[])
    assert rows[0]["left_censored"] and rows[0]["right_censored"]
    assert report["complete_contacts"]==0


def test_missing_samples_do_not_bridge_contact():
    report,rows,_=summarize([position(0,False),position(1,True),
        position(2,True),position(6,True),position(7,True),position(8,False)],[])
    assert len(rows)==2
    assert report["complete_contacts"]==0
