from meshpay.analysis.service_calibration import calibrate


def test_worker_and_slot_deferrals_are_accounted_for():
    positions={f"n{i}":[i,0,0] for i in range(24)}
    samples=[dict(time=t,positions=positions) for t in (0,1,2)]
    events=[dict(time=.5,node="n0",peer="n1",event="phase1_attempt_admitted")]
    for reason in ("max_parallel_exchanges_reached","max_scheduled_workers_reached","unknown"):
        events.append(dict(time=.6,node="n0",peer="n1",event="exchange_deferred",reason=reason))
    r=calibrate(samples,events,0,2)
    assert r["bins"]["0"]["offered"]==3
    assert r["bins"]["0"]["admitted"]==1
    assert sum(r["matched_refusals"].values())==2
    assert sum(r["refusal_reasons"].values())==3
