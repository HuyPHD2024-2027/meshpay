import pytest
from meshpay.analysis.contact_performance import summarize


def case():
    return dict(status="observed", baseline_comparable=True, run_id="mobile2",
        connect_samples=[dict(duration_ms=40,success=True),
                         dict(duration_ms=120,success=True),
                         dict(duration_ms=1000,success=False)],
        connect_all_ms=dict(n=3),connect_success_ms=dict(n=2,mean=80,p95=116),
        successful_attempt_ms=dict(n=4,mean=200,p50=190,p95=240),
        failed_attempt_ms=dict(n=2))


def test_deadline_denominator_includes_failures():
    result=summarize([case()], [50,120,2000])
    assert [r["success_by_deadline_fraction"] for r in result["setup_deadlines"]] == [1/3,2/3,2/3]
    assert result["cases"][0]["exchange_success_fraction"] == 4/6
    assert result["cases"][0]["successful_attempt_mean_ms"] == 200


def test_reject_incomplete_samples():
    row=case()
    row["connect_samples"].pop()
    with pytest.raises(ValueError,match="inconsistent"):
        summarize([row])


def test_reject_unvalidated_case():
    row=case()
    row["baseline_comparable"]=False
    with pytest.raises(ValueError,match="baseline-comparable"):
        summarize([row])
