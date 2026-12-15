"""Original average-backoff HE-SU radio-service formula.

This predicts service for a specified transmission/aggregation plan. It does
not include carrier-sense freezing, inter-message gaps or host scheduling.
"""
from __future__ import annotations

import math
from meshpay.models.radio.model import Phy, _streams


def attempt_us(psdu_bytes: int, *, cw: int = 15, ndbps: int = 1170,
               response_us: float = 48.0, phy: Phy | None = None,
               backoff_slots: float | None = None) -> float:
    """DIFS + E[B] slot + PHY/symbols + response, in microseconds.

    backoff_slots is an optional realized-draw diagnostic, not a fitted input.
    """
    if type(psdu_bytes) is not int or psdu_bytes < 0:
        raise ValueError('PSDU bytes must be a nonnegative integer')
    if type(cw) is not int or cw < 0 or type(ndbps) is not int or ndbps < 1:
        raise ValueError('invalid contention window or Ndbps')
    if not math.isfinite(response_us) or response_us < 0:
        raise ValueError('response time must be finite and nonnegative')
    p = phy or Phy(ndbps=ndbps)
    if type(p.ndbps) is not int or p.ndbps<1 or any(not math.isfinite(x) or x<=0 for x in (p.difs_us,p.slot_us,p.preamble_us,p.symbol_us)):
        raise ValueError('invalid PHY timing')
    backoff = cw / 2 if backoff_slots is None else backoff_slots
    if not math.isfinite(backoff) or not 0 <= backoff <= cw:
        raise ValueError('backoff must be within the contention window')
    return p.difs_us + backoff*p.slot_us + p.rf_us(psdu_bytes) + response_us


def predict(spec: dict) -> dict:
    """Predict from predeclared PSDU frames or an explicit message/ACK policy.

    frames: [{psdu_bytes, count=1, cw=15, response_us=48}]. For example, four
    frames 502,502,2908,158 bytes reproduce the slide's 1214 us reference.
    """
    if spec.get('schema_version') != 2:
        raise ValueError('prediction input requires schema_version=2')
    phy = Phy(**spec.get('phy', {}))
    results = []
    for exchange in spec['exchanges']:
        if 'frames' in exchange:
            plan = exchange['frames']
        else:
            flows, _ = _streams(dict(spec, exchanges=[exchange]))
            plan = [dict(psdu_bytes=f['psdu'], cw=f['cw_min']) for f in flows]
        if not plan:
            raise ValueError('an exchange needs at least one transmission')
        total, count = 0.0, 0
        for frame in plan:
            multiplicity = frame.get('count', 1)
            if type(multiplicity) is not int or multiplicity < 1:
                raise ValueError('frame count must be a positive integer')
            total += multiplicity*attempt_us(frame['psdu_bytes'], cw=frame.get('cw', 15),
                phy=phy, response_us=frame.get('response_us', phy.response_us))
            count += multiplicity
        results.append(dict(name=exchange['name'], mean_completed_service_us=total,
                            modeled_transmissions=count, mean_span_us=None,
                            mac_drop_probability=None, stable=None))
    return dict(schema_version=2, model='mean-backoff-he-su-reference', converged=True,
        exchanges=results, assumptions=[
            'Specified frame/aggregate sequence; no extra unlisted transmissions or retries.',
            'E[B]=CW/2; random emulator backoff agrees in the mean, not on every exchange.',
            'Service includes DIFS/backoff and modeled response; it is not pure RF duration.',
            'No prediction of elapsed span, drops or queue stability from this reference alone.'])
