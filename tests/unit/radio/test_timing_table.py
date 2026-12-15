import pytest

from meshpay.analysis.radio.timing_table import summarize


HEADER = dict(event="header", schema_version=2, revision="ax5-audit-r3",
              ndbps=1170, preamble_ns=44000, pe_ns=8000,
              response_ns=48000, failure_timeout_ns=75000)
DRAIN = dict(event="shutdown_drain", pending=False)


def attempt(*, success=True, cw=15, backoff=7, stage=0, start=1000000):
    response=48000 if success else 75000
    return dict(event="attempt", frame_id=1, aggregate_id=1, stage=stage,
                start_ns=start, he_su=True, frequency_mhz=5180, psdu_bytes=504,
                cw=cw, backoff_slots=backoff, success=success, rf_ns=106400,
                response_ns=response, service_ns=34000+9000*backoff+106400+response,
                rf_end_ns=start+106400, completion_ns=start+106400+response,
                response_rf_ns=32000 if success else 0)


def test_one_aggregate_counted_once():
    a=attempt()
    result=summarize([HEADER,a,dict(a,frame_id=2),DRAIN])
    row=result["overall"]
    assert row["attempts"]==1
    assert result["duplicate_member_rows"]==1
    assert row["phy_formula_us"]==row["phy_trace_us"]==106.4
    assert row["mac_formula_us"]==pytest.approx(255.9)
    assert row["mac_trace_us"]==pytest.approx(251.4)
    assert row["max_realized_mac_error_ns"]==0


def test_retry_uses_recorded_window_and_failure_timeout():
    a=attempt(success=False,cw=15,backoff=3)
    b=attempt(cw=31,backoff=15,stage=1,start=2000000)
    report=summarize([HEADER,a,b,DRAIN])
    assert report["overall"]["attempts"]==2
    assert report["overall"]["max_realized_mac_error_ns"]==0
    assert report["groups"][0]["mac_formula_us"]==pytest.approx(282.9)
    assert report["groups"][1]["mac_formula_us"]==pytest.approx(327.9)


def test_reject_incomplete_trace_and_conflicting_aggregate_members():
    a=attempt()
    with pytest.raises(ValueError,match="drained"):
        summarize([HEADER,a])
    with pytest.raises(ValueError,match="disagree"):
        summarize([HEADER,a,dict(a,frame_id=2,cw=31),DRAIN])


def test_expose_timing_mismatch_instead_of_silently_discarding():
    a=attempt()
    a["service_ns"]+=1000
    assert summarize([HEADER,a,DRAIN])["overall"]["max_realized_mac_error_ns"]==1000
