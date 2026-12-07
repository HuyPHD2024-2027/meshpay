from meshpay.analysis.payment_delivery import summarize


def test_parallel_weighted_quorum_and_censoring():
    def event(name,t,order="x",**kw):
        return dict(event=name,time=t,epoch=0,order_id=order,
                    matches_created_order=True,**kw)
    events=[event("payment_created",0,node="payer"),
            event("payment_created",1,order="y",node="payer")]
    for a,t,w in (("a",3,5),("b",5,3)):
        events.extend([event("transfer_order_delivered_to_authority",1,node=a),
                       event("authority_signed_transfer",2,node=a,authority=a),
                       event("signed_transfer_order_delivered_to_collector",t,
                            node="payer",collector="payer",authority=a,
                            authority_weight_units=w,signature_valid=True,
                            payer_signature_valid=True,accepted_by_collector=True)])
    events.append(event("confirmation_created",5.1,node="payer"))
    report,payments,legs=summarize(events,0,10,{"a":5,"b":3,"c":2},7)
    assert report["created"]==2
    assert report["confirmed"]==report["reconstructed_quorums"]==1
    assert payments[0]["quorum_s"]==5
    assert payments[1]["quorum_s"] is None
    assert report["confirmed_tps"]==0.1
    assert report["deadlines"][2]["quorum_fraction"]==0.5
    assert report["deadlines"][2]["confirmation_fraction"]==0
    assert len(legs)==6
