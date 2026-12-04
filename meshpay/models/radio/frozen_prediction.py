"""Predeclared isolated TCP packetization hypothesis; never fitted to traces."""
import json
from meshpay.models.radio.audited import payload_psdu

def specification():
    messages=[{'type':'summary','data':'x'*256},{'type':'summary','data':'x'*256},
              {'type':'bundle_batch','data':'x'*2048},{'type':'bundle_batch','data':'x'*64},
              {'type':'exchange_ack'}]
    sizes=[len((json.dumps(m,separators=(',',':'))+'\n').encode()) for m in messages]
    # One aggregate per application message, one standalone TCP ACK per segment.
    acks=sum((n+1447)//1448 for n in sizes)
    frames=[dict(psdu_bytes=payload_psdu(n)) for n in sizes]+[dict(psdu_bytes=payload_psdu(0),count=acks)]
    return dict(schema_version=2,model='mean-backoff',calibration_seeds=[],
        scope='independent isolated-exchange hypothesis; no contention/hidden/load prediction',
        assumptions=['MSS 1448; 32-byte TCP header; IPv4; three-address QoS MAC; no encryption',
            'one aggregate per message, no inter-message aggregation; no MAC retries',
            'one standalone TCP ACK per segment; no piggyback or delayed ACK',
            'these are frozen assumptions, not observations; errors may be large'],
        exchanges=[dict(name='preflight-isolated',frames=frames)],message_bytes=sizes)
