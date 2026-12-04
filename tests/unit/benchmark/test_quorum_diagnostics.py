from meshpay.experiments.benchmark.quorum_diagnostics import quorum_diagnostics


def test_quorum_pipeline_and_epoch_isolation():
    weights = {f"a{i}": 125000 for i in range(8)}
    snapshots = {str(i): {"weights": weights, "total_weight_units": 1000000} for i in range(2)}
    ids = ["order", "sign", "return", "validate", "create", "certificate", "done", "mixed"]
    created = {oid: {"epoch": 0, "sender_host": "sta1", "recipient_host": "sta2"} for oid in ids}
    events = []
    def add(oid, kind, i, epoch=0, **extra):
        events.append({"order_id": oid, "event": kind, "epoch": epoch,
                       "authority": f"a{i}", **extra})
    for oid in ids[1:5]:
        for i in range(6):
            add(oid, "payment_payload_delivered", i, payload_type="transfer_order",
                node=f"a{i}", is_authority=True)
            if oid == "sign":
                continue
            add(oid, "authority_signed_transfer", i, weight_units=125000)
            if oid == "return":
                continue
            add(oid, "payment_payload_delivered", i, payload_type="signed_transfer_order", node="sta1")
            if oid == "validate":
                continue
            add(oid, "collector_vote_decision", i, node="sta1", accepted=True, weight_units=125000)
            add(oid, "collector_vote_decision", i, node="sta1", accepted=True, weight_units=125000)
    for i in range(6):
        add("mixed", "authority_signed_transfer", i, epoch=i // 3, weight_units=125000)
    report = quorum_diagnostics(events, created, {"certificate": {}, "done": {}},
                                {"done": {}}, snapshots)
    expected = ["order_delivery_shortfall", "authority_signing_shortfall", "vote_delivery_shortfall",
                "vote_validation_shortfall", "quorum_collected_no_confirmation",
                "certificate_delivery_not_observed", "accepted", "order_delivery_shortfall"]
    assert [report["orders"][oid]["failure_reason"] for oid in ids] == expected
    assert report["orders"]["create"]["epochs"]["0"]["collected_weight_units"] == 750000
    assert sum(report["summary"].values()) == len(ids)


def test_missing_historical_instrumentation_is_not_zero_reachability():
    report = quorum_diagnostics([], {"x": {"sender_host": "sta1"}}, {}, {}, {})
    assert report["summary"] == {"insufficient_instrumentation": 1}
