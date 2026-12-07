import math

import pytest

from meshpay.analysis.simple_performance import fit_service, score_service, fit_exponential, model_cdf, cdf


def test_affine_service():
    rows=[(100,0.2),(200,0.3),(300,0.4)]
    fit=fit_service(rows)
    assert fit["t0_s"]==pytest.approx(.1)
    assert fit["effective_bytes_per_s"]==pytest.approx(1000)
    assert score_service(rows,fit)["mae_s"]==pytest.approx(0)


def test_nonnegative_service_fit():
    fit=fit_service([(100,2),(200,1)])
    assert fit["beta_s_per_byte"]==0
    assert fit["effective_bytes_per_s"] is None


def test_censored_exponential():
    times=[3.,5.,None,None]
    rate=fit_exponential(times,shift=1.,deadline=10.)
    assert rate==pytest.approx(2/24)
    assert model_cdf(rate,1.,1.)==0
    assert model_cdf(rate,10.,1.)==pytest.approx(1-math.exp(-rate*9))
    assert cdf(times,5.)==.5
    with pytest.raises(ValueError):
        fit_exponential(times,shift=4.,deadline=10.)
