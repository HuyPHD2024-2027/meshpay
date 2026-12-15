"""Unsaturated finite-retry mean-field model; units: bytes, seconds, dBm.

A numerical approximation, not an unconditional bound. Contention neighborhoods
are directed. Hidden-terminal duty overlaps and visible tied slots enter SINR
quadrature; supplied PER curves keep PHY assumptions explicit.
"""
from __future__ import annotations

from dataclasses import dataclass
import itertools
import math
import random


@dataclass(frozen=True)
class Phy:
    ndbps: int = 1170
    symbol_us: float = 13.6
    preamble_us: float = 52.0
    difs_us: float = 34.0
    slot_us: float = 9.0
    response_us: float = 48.0
    failure_timeout_us: float = 75.0
    noise_dbm: float = -91.0
    cca_dbm: float = -82.0

    def rf_us(self, psdu: int) -> float:
        return self.preamble_us + self.symbol_us * math.ceil((22 + 8 * psdu) / self.ndbps)


def _per(sinr: float, curve: list[list[float]]) -> float:
    if sinr <= curve[0][0]:
        return curve[0][1]
    for (x, y), (xx, yy) in zip(curve, curve[1:]):
        if sinr <= xx:
            return y + (yy-y)*(sinr-x)/(xx-x)
    return curve[-1][1]


def _streams(spec: dict) -> tuple[list[dict], list[list[int]]]:
    """Expand message bytes under explicit segmentation/aggregation/ACK policy."""
    policy = spec['aggregation']
    mss, overhead, limit, ack_every = (policy[k] for k in
        ('mss_bytes', 'segment_overhead_bytes', 'max_frames', 'tcp_ack_every'))
    if any(type(x) is not int or x < 1 for x in (mss, overhead, limit, ack_every)):
        raise ValueError('segmentation, aggregation and ACK settings must be positive integers')
    alignment=policy.get('mpdu_alignment_bytes',4)
    if alignment not in (1,4):raise ValueError('MPDU alignment must be explicitly 1 or 4 bytes')
    flows, exchanges = [], []
    for exchange in spec['exchanges']:
        delay=float(exchange.get('processing_delay_us',0))
        if not math.isfinite(delay) or delay<0:
            raise ValueError('processing delay must be finite and nonnegative')
        rate = float(exchange['arrival_rate'])
        if not math.isfinite(rate) or rate < 0:
            raise ValueError('arrival rate must be finite and nonnegative')
        indices = []
        for message in exchange['messages']:
            size = message['bytes']
            if type(size) is not int or size < 1:
                raise ValueError('message bytes must be positive integers')
            segments = [alignment*math.ceil((min(mss, size-i) + overhead)/alignment) for i in range(0, size, mss)]
            data = [sum(segments[i:i+limit]) for i in range(0, len(segments), limit)]
            # ACKs can be delayed/coalesced, but may not be omitted implicitly.
            acks = [alignment*math.ceil(overhead/alignment)] * math.ceil(len(segments)/ack_every)
            for reverse, sizes in ((False, data), (True, acks)):
                for psdu in sizes:
                    src, dst = message['src'], message['dst']
                    if reverse:
                        src, dst = dst, src
                    ac = message.get('ac', {'cw_min': 15, 'cw_max': 1023, 'attempts': 7})
                    if any(type(ac[k]) is not int or ac[k] < 1 for k in ('cw_min','cw_max','attempts')) or ac['cw_max'] < ac['cw_min']:
                        raise ValueError('invalid access category/retry budget')
                    indices.append(len(flows))
                    flows.append(dict(src=src, dst=dst, psdu=psdu, rate=rate, **ac))
        exchanges.append(indices)
    return flows, exchanges


def predict(spec: dict) -> dict:
    if spec.get('schema_version') != 2:
        raise ValueError('prediction input requires schema_version=2')
    phy = Phy(**spec.get('phy', {}))
    if type(phy.ndbps) is not int:
        raise ValueError('ndbps must be a positive integer')
    if phy.ndbps < 1 or any(not math.isfinite(x) or x <= 0 for x in
        (phy.symbol_us, phy.preamble_us, phy.slot_us, phy.difs_us, phy.response_us, phy.failure_timeout_us)):
        raise ValueError('invalid PHY timing')
    curve = spec['per_curve']
    if len(curve)<2 or any(not math.isfinite(x) or not math.isfinite(p) or not 0<=p<=1 for x,p in curve) or any(b[0]<=a[0] for a,b in zip(curve,curve[1:])):
        raise ValueError('PER curve requires sorted finite SINR knots and probabilities')
    powers = spec['powers_dbm']
    flows, exchanges = _streams(spec)
    if not flows:
        raise ValueError('at least one exchange message required')
    for f in flows:
        if f['src']==f['dst'] or not math.isfinite(powers[f['src']][f['dst']]):
            raise ValueError('invalid link')
    nodes={f[k] for f in flows for k in ('src','dst')}
    if any(not math.isfinite(powers[a][b]) for a in nodes for b in nodes if a!=b):
        raise ValueError('link powers must be finite')
    n = len(flows)
    rf = [phy.rf_us(f['psdu']) for f in flows]
    p, tau, q, wait = [0.0]*n, [0.0]*n, [0.0]*n, [0.0]*n
    # Queue occupancy is coupled per transmitter, not per message instance.
    owners = sorted({f['src'] for f in flows})
    rng = random.Random(2179)  # fixed integration quadrature, not a validation seed
    draws = [[rng.random() for _ in owners] for _ in range(1024)]
    converged = False
    for iteration in range(1000):
        previous = p + tau + q
        service, new_tau = [], []
        for i, f in enumerate(flows):
            stages = [p[i]**r for r in range(f['attempts'])]
            backoffs = [min((f['cw_min']+1)*2**r-1, f['cw_max'])/2 for r in range(f['attempts'])]
            duration = sum(w*(phy.difs_us+b*phy.slot_us+rf[i]+(1-p[i])*phy.response_us+p[i]*phy.failure_timeout_us) for w,b in zip(stages,backoffs))
            service.append(duration)
            new_tau.append(sum(stages)/sum(w*(b+1) for w,b in zip(stages,backoffs)))
        occupancy = {s:min(1.,sum(flows[i]['rate']*(service[i]+wait[i])/1e6 for i in range(n) if flows[i]['src']==s)) for s in owners}
        activity = {}
        for s in owners:
            ids = [i for i in range(n) if flows[i]['src']==s]
            offered = sum(flows[i]['rate'] for i in ids)
            weights = [flows[i]['rate']/offered if offered else 1/len(ids) for i in ids]
            attempt = sum(weights[k]*new_tau[i] for k,i in enumerate(ids))*occupancy[s]
            duration = sum(weights[k]*(rf[i]+phy.response_us) for k,i in enumerate(ids))
            activity[s]=(min(.999999, attempt), duration,
                min(.999999, sum(flows[i]['rate']*sum(p[i]**r for r in range(flows[i]['attempts']))*rf[i]/1e6 for i in ids)))
        for i, f in enumerate(flows):
            src, dst=f['src'], f['dst']
            interferers = [s for s in owners if s!=src]
            chances = [activity[s][0] if powers[s][src]>=phy.cca_dbm else
                min(1.,activity[s][2]*(1+(rf[i]/max(activity[s][1],1.)))) for s in interferers]
            # Enumerate small neighborhoods exactly; use fixed numerical
            # quadrature for larger neighborhoods to bound computational cost.
            outcomes = itertools.product((0,1), repeat=len(interferers)) if len(interferers)<=10 else (
                [int(row[k]<chance) for k,chance in enumerate(chances)] for row in draws)
            fail = 0.
            for mask in outcomes:
                weight = math.prod(chance if on else 1-chance for on,chance in zip(mask,chances)) if len(interferers)<=10 else 1/len(draws)
                interference = sum(10**((powers[s][dst]-phy.noise_dbm)/10) for s,on in zip(interferers,mask) if on and s!=dst)
                sinr = -1e6 if any(on and s==dst for s,on in zip(interferers,mask)) else powers[src][dst]-phy.noise_dbm-10*math.log10(1+interference)
                fail += weight*_per(sinr,curve)
            busy = 1-math.prod(1-activity[s][0] for s in interferers if powers[s][src]>=phy.cca_dbm)
            mean_busy = max((activity[s][1] for s in interferers if powers[s][src]>=phy.cca_dbm),default=0)
            slots = sum(p[i]**r*min((f['cw_min']+1)*2**r-1,f['cw_max'])/2 for r in range(f['attempts']))
            wait[i] = slots*busy/max(1e-6,1-busy)*(mean_busy+phy.difs_us)
            p[i] = .5*p[i]+.5*fail
            q[i] = occupancy[src]
            tau[i] = .5*tau[i]+.5*activity[src][0]
        if max(abs(x-y) for x,y in zip(previous,p+tau+q))<1e-8:
            converged=True
            break
    links=[]
    for i,f in enumerate(flows):
        drop=p[i]**f['attempts']
        # Conditional on success, terminal stage r has truncated geometric mass.
        mass=[(1-p[i])*p[i]**r for r in range(f['attempts'])]
        norm=sum(mass)
        costs=[phy.difs_us+min((f['cw_min']+1)*2**r-1,f['cw_max'])/2*phy.slot_us+rf[i]+phy.failure_timeout_us for r in range(f['attempts'])]
        conditional=sum(w*(sum(costs[:r+1])+phy.response_us-phy.failure_timeout_us) for r,w in enumerate(mass))/norm if norm else None
        isolated=_per(powers[f['src']][f['dst']]-phy.noise_dbm,curve)
        collision=max(0.,min(1.,(p[i]-isolated)/max(1e-12,1-isolated)))
        links.append(dict(**f,attempt_probability=tau[i],failure_probability=p[i],
            collision_probability=collision,isolated_error_probability=isolated,queue_occupancy=q[i],
            retry_stage_occupancy=[p[i]**r/sum(p[i]**k for k in range(f['attempts'])) for r in range(f['attempts'])],
            drop_probability=drop,mean_completed_service_us=conditional,channel_wait_us=wait[i],rf_us=rf[i]))
    results=[]
    for exchange, ids in zip(spec['exchanges'],exchanges):
        completed = all(links[i]['mean_completed_service_us'] is not None for i in ids)
        service = sum(links[i]['mean_completed_service_us'] for i in ids) if completed else None
        saturated=any(q[i]>=.999999 for i in ids)
        # M/G/1 exponential-service approximation for queue waiting, explicitly
        # separate from modeled service and external processing delays.
        queue=sum(q[i]*(service/len(ids))/max(1e-9,1-q[i]) for i in ids[1:]) if completed and not saturated else None
        results.append(dict(name=exchange['name'],mean_completed_service_us=service,
            mac_drop_probability=1-math.prod(1-links[i]['drop_probability'] for i in ids),
            mean_span_us=(service-phy.difs_us-flows[ids[0]]['cw_min']/2*phy.slot_us+sum(wait[i] for i in ids[1:])+queue+exchange.get('processing_delay_us',0)) if queue is not None else None,
            stable=not saturated, modeled_transmissions=len(ids)))
    return dict(schema_version=2,model='unsaturated-neighborhood-mean-field-v2',converged=converged,
        iterations=iteration+1,exchanges=results,links=links,
        assumptions=['Independent attempt/duty mean-field approximation; supplied SINR/PER curve.',
            'Collision probability is excess failure conditional on isolated PHY success; capture can avoid failure.',
            'Frame expansion follows explicit segmentation, aggregation and delayed-ACK policy.',
            'MAC drop probability assumes no TCP recovery; application exchange drop requires a TCP recovery model.',
            'Queue span uses an M/G/1 exponential-service approximation; processing delay supplied separately.',
            'Saturated Bianchi is a reference limit, not a latency upper bound.'])
