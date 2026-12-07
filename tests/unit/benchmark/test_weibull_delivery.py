import math

import pytest

from meshpay.analysis.weibull_delivery import fit_weibull, weibull_cdf, compare


def test_exponential_special_case():
    assert weibull_cdf(10,1,20)==pytest.approx(1-math.exp(-.5))
    assert weibull_cdf(0, .5, 20)==0


def test_profile_likelihood_with_censoring():
    times=[1.,3.,5.,12.,None,None]
    model=fit_weibull(times,deadline=20.)
    k,eta=model["shape"],model["scale_s"]
    x=[1.,3.,5.,12.,20.,20.]
    assert sum((t/eta)**k for t in x)==pytest.approx(4)
    assert 4/k+sum(math.log(t) for t in times if t is not None)-sum(t**k*math.log(t) for t in x)*4/sum(t**k for t in x)==pytest.approx(0,abs=1e-8)
    assert model["censored"]==2


def test_invalid_samples():
    for times in ([None,None],[0.,1.],[-1.,2.]):
        with pytest.raises(ValueError):
            fit_weibull(times)


def test_comparison_preserves_denominator():
    times=[1.,10.,None,None]
    result=compare(times,times,fit_weibull(times),.1)
    assert result["curve"][-1]["observed"]==.5
    assert result["metrics"]["empirical"]["max_sampled_error_pp"]==0
