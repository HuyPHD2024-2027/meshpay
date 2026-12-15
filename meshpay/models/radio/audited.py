"""Audited emulator arithmetic and saturated DCF references, microseconds.

Bianchi (2000), equations 7-9: https://doi.org/10.1109/49.840210
Ideal identical saturated stations, no hidden terminals, no channel errors.
HE durations substituted for the original PHY. These are throughput/service
references, never application-latency bounds.
"""
from __future__ import annotations
import math
from meshpay.models.radio.phy import bianchi_collision_prob,he_su_ndbps

REVISION='ax5-audit-r3'

def psdu_member(mac_bytes):
    if type(mac_bytes) is not int or mac_bytes<0: raise ValueError('invalid MAC length')
    return 4+4*math.ceil((mac_bytes+4)/4)  # delimiter + MPDU including FCS/padding

def payload_psdu(payload,mss=1448):
    """Explicit IPv4/TCP timestamps, LLC, QoS three-address MAC; cleartext.

    TCP32 + IP20 + LLC8 + QoS26 = 86 bytes before FCS/delimiter/padding.
    Segmentation and aggregation are assumptions, not inferred measurements.
    """
    if type(payload) is not int or payload<0: raise ValueError('invalid payload')
    return sum(psdu_member(min(mss,payload-i)+86) for i in range(0,max(1,payload),mss))

def ppdu_us(psdu,mcs=7):
    if type(psdu) is not int or psdu<0: raise ValueError('invalid PSDU')
    return 44+13.6*math.ceil((16+8*psdu+6)/he_su_ndbps(20,mcs))+8

def attempt(psdu,stage=0,*,success=True,mcs=7,cw_min=15,cw_max=1023):
    if stage<0: raise ValueError('negative retry stage')
    cw=min((cw_min+1)*2**stage-1,cw_max)
    data=ppdu_us(psdu,mcs)
    return dict(cw=cw,data_rf_us=data,response_rf_us=32 if success else 0,
        rf_us=data+(32 if success else 0),response_or_timeout_us=48 if success else 75,
        mean_service_us=34+cw/2*9+data+(48 if success else 75))

def saturated(n,psdu,*,mcs=7,cw_min=15,cw_max=1023,attempts=7):
    if type(n) is not int or n<1 or attempts<1: raise ValueError('positive station/attempt counts required')
    tau,p=bianchi_collision_prob(n,cw_min,cw_max) if n>1 else (2/(cw_min+2),0.)
    idle=(1-tau)**n
    success=n*tau*(1-tau)**(n-1)
    collision=1-idle-success
    # Collision slot includes RF + silent failed-response timeout + DIFS;
    # success includes RF + SIFS/BA + DIFS. No backoff counted twice.
    ts=ppdu_us(psdu,mcs)+48+34
    tc=ppdu_us(psdu,mcs)+75+34
    slot=idle*9+success*ts+collision*tc
    finite_success=1-p**attempts
    weights=[(1-p)*p**k/finite_success for k in range(attempts)]
    conditional=sum(w*sum(attempt(psdu,j,success=j==k,mcs=mcs,cw_min=cw_min,cw_max=cw_max)['mean_service_us'] for j in range(k+1)) for k,w in enumerate(weights))
    return dict(active_stations=n,tau=tau,conditional_collision_probability=p,
        idle_probability=idle,success_probability=success,collision_slot_probability=collision,
        idle_slot_us=9,success_slot_us=ts,collision_slot_us=tc,mean_slot_us=slot,
        network_us_per_success=slot/success,tagged_station_us_per_success=n*slot/success,
        finite_retry_attempts=attempts,finite_drop_probability=p**attempts,
        finite_conditional_mean_service_us=conditional,
        finite_retry_note='uses original infinite-retry fixed point p; finite-attempt correction reported separately')
