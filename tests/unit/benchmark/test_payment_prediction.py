from meshpay.analysis.payment_prediction import calibrate, compare


def test_joint_vectors_and_deadline():
    payments=[dict(order_id="a",followup_s=60,confirmation_s=5.1),
              dict(order_id="b",followup_s=60,confirmation_s=None),
              dict(order_id="c",followup_s=10,confirmation_s=None)]
    legs=[dict(order_id=o,authority=a,valid_roundtrip_s=t)
          for o, times in (("a",(2,5,70)),("b",(2,None,None)))
          for a,t in zip(("x","y","z"),times)]
    model=calibrate(payments,legs,{"x":5,"y":3,"z":2})
    assert len(model["vectors"])==2
    assert model["vectors"][0]["z"] is None
    result=compare(model,payments,100)
    assert result["evaluation_payments"]==2
    assert result["predicted_confirmations"]==1
    assert result["observed_confirmations"]==1
    assert result["predicted_deadline_tps"]==0.01
    assert result["predicted_mean_confirmed_latency_s"]==5.1
    assert result["max_absolute_cdf_error_pp"]==0
