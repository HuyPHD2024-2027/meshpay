"""Exact TCP stream reconstruction. Ambiguity is an exclusion, never a guess."""
from __future__ import annotations

from collections import Counter, defaultdict
import bisect
import math
import gzip
import json
from pathlib import Path


def records(paths):
    for path in paths:
        path = Path(path)
        opener = gzip.open if path.suffix == '.gz' else open
        with opener(path, 'rt', encoding='utf-8') as stream:
            for n, line in enumerate(stream, 1):
                if not line.endswith('\n'):
                    raise ValueError(f'{path}:{n}: truncated record')
                row = json.loads(line)
                if row.get('schema_version') != 2:
                    raise ValueError(f'{path}:{n}: expected trace schema 2')
                yield row


def connection(tcp):
    endpoints = sorted([[tcp['src'], tcp['sport']], [tcp['dst'], tcp['dport']]], key=lambda x: (x[0], x[1]))
    return json.dumps(endpoints, separators=(',', ':'))


def direction(tcp):
    return (tcp['src'], tcp['sport'], tcp['dst'], tcp['dport'])


class PendingFramesAtShutdown(ValueError):
    """The native footer is complete but outstanding frames are unidentified."""


def reconstruct(attempts: list[dict], sidecars: list[dict], tolerance_ns: int = 0, *, include_attempts: bool = False) -> dict:
    headers = [x for x in attempts if x['event']=='header']
    if len(headers)!=1 or headers[0].get('clock')!='CLOCK_MONOTONIC':
        raise ValueError('one CLOCK_MONOTONIC trace header required')
    if not any(x['event']=='end' for x in attempts):
        raise ValueError('missing native trace end marker')
    if any(x['event']=='end' and x.get('pending') for x in attempts):
        raise PendingFramesAtShutdown('native trace ended with pending frames; extend drain')
    # SYN and SYN/ACK establish each direction independently, including ISN wrap.
    isns = defaultdict(set)
    frames, deliveries = defaultdict(list), {}
    for row in attempts:
        if row['event']=='delivery':
            if row['frame_id'] in deliveries:
                raise ValueError('duplicate delivery')
            deliveries[row['frame_id']] = row
        if row['event']!='attempt':
            continue
        for key in ('frame_id','aggregate_id','enqueue_ns','start_ns','rf_end_ns','completion_ns','service_ns','rf_ns','stage','backoff_slots'):
            if type(row.get(key)) is not int or row[key]<0:
                raise ValueError(f'invalid {key}')
        expected_rf=52000+13600*math.ceil((22+8*row['psdu_bytes'])/headers[0]['ndbps'])
        if row.get('he_su',True) and abs(row['rf_ns']-expected_rf)>tolerance_ns:
            raise ValueError('PHY duration reconstruction mismatch')
        response=row.get('response_ns',48000)
        expected = 34000 + row['backoff_slots']*9000 + row['rf_ns'] + response
        if abs(row['service_ns']-expected)>tolerance_ns or abs(row['rf_end_ns']-row['start_ns']-row['rf_ns'])>tolerance_ns or abs(row['completion_ns']-row['rf_end_ns']-response)>tolerance_ns:
            raise ValueError('scheduled attempt timing reconstruction mismatch')
        if row['start_ns']<row['enqueue_ns']:
            raise ValueError('attempt before enqueue')
        frames[row['frame_id']].append(row)
        tcp=row.get('tcp')
        if tcp and tcp['flags'] & 2:
            isns[direction(tcp)].add(tcp['seq'])
    ranges = defaultdict(list)
    expected_exchanges=set()
    complete=set()
    sessions=set()
    tuples=defaultdict(set)
    closed=set()
    for row in sidecars:
        if row['event']=='session_open':
            sessions.add(row['session_id'])
            tuples[(row['connection_id'],tuple(row['local']))].add(row['session_id'])
        if row['event']=='session_close': closed.add(row['session_id'])
        if row['event']=='exchange_complete' and row.get('direction')=='receive':
            complete.add(row['exchange_id'])
        if row['event']!='message' or row['direction']!='send' or not row.get('exchange_id'):
            continue
        expected_exchanges.add(row['exchange_id'])
        local, peer=row['local'],row['peer']
        key=(*local,*peer)
        if not 0<=row['begin']<row['end']:
            raise ValueError('invalid side-channel stream range')
        if row['end']>2**32:
            raise ValueError('TCP stream sequence wrap beyond one epoch requires extended sequence reconstruction')
        ranges[key].append((row['begin'],row['end'],row['exchange_id']))
    ack_history=defaultdict(list)
    for rr in frames.values():
        x=rr[0]; tcp=x.get('tcp')
        if tcp and tcp['flags']&16:
            ack_history[direction(tcp)].append((x['enqueue_ns'],tcp['ack']))
    for rows in ack_history.values(): rows.sort()
    covered_data=defaultdict(list)
    excluded=Counter()
    exchange_frames=defaultdict(set)
    frame_owner={}
    for fid, rows in frames.items():
        tcp=rows[0].get('tcp')
        if not tcp:
            excluded['unsupported_or_non_tcp_frame']+=1
            continue
        if tcp['flags'] & (2|1|4):
            excluded['tcp_connection_control']+=1
            continue
        key=direction(tcp)
        if len(isns[key])!=1:
            excluded['missing_or_reused_syn']+=1
            continue
        base=(next(iter(isns[key]))+1) % 2**32
        if tcp['payload_bytes']:
            begin=(tcp['seq']-base) % 2**32
            end=begin+tcp['payload_bytes']
            hits={(a,b,e) for a,b,e in ranges[key] if a<end and begin<b}
            owners={e for a,b,e in hits}
            # Require union coverage of every payload byte, including retransmits.
            covered=begin
            for a,b,_ in sorted(hits):
                if a>covered: break
                covered=max(covered,b)
            if covered<end or len(owners)!=1:
                excluded['shared_or_unmapped_data_frame']+=1
                for owner in owners: frame_owner.setdefault('ambiguous',set()).add(owner)
                continue
        else:
            # Standalone ACKs refer to bytes acknowledged on the reverse stream.
            reverse=(key[2],key[3],key[0],key[1])
            if len(isns[reverse])!=1:
                excluded['unmapped_ack']+=1
                continue
            ack=(tcp['ack']-next(iter(isns[reverse]))-1) % 2**32
            # A cumulative ACK spanning messages/exchanges is ambiguous. Use the
            # previous distinct ACK on this connection, not a time-window guess.
            owners=set()
            history=ack_history[key]
            index=bisect.bisect_left(history,(rows[0]['enqueue_ns'],-1))-1
            prev=(history[index][1]-next(iter(isns[reverse]))-1)%2**32 if index>=0 else 0
            if prev>ack:
                excluded['reordered_or_wrapped_ack']+=1
                continue
            owners={e for a,b,e in ranges[reverse] if (a<ack and prev<b) or (prev==ack and a<ack<=b)}
            if len(owners)!=1:
                excluded['shared_or_unmapped_ack']+=1
                for owner in owners: frame_owner.setdefault('ambiguous',set()).add(owner)
                continue
        if tcp['payload_bytes'] and tcp['flags']&16:
            reverse=(key[2],key[3],key[0],key[1])
            if len(isns[reverse])!=1:
                excluded['unmapped_piggyback_ack']+=1
                frame_owner.setdefault('ambiguous',set()).update(owners)
                continue
            ack=(tcp['ack']-next(iter(isns[reverse]))-1)%2**32
            history=ack_history[key]
            index=bisect.bisect_left(history,(rows[0]['enqueue_ns'],-1))-1
            prev=(history[index][1]-next(iter(isns[reverse]))-1)%2**32 if index>=0 else 0
            ack_owners={e for a,b,e in ranges[reverse] if a<ack and prev<b}
            if len(owners|ack_owners)>1:
                excluded['shared_piggyback_ack']+=1
                frame_owner.setdefault('ambiguous',set()).update(owners|ack_owners)
                continue
        if tcp['payload_bytes'] and deliveries.get(fid,{}).get('delivered',deliveries.get(fid,{}).get('success')):
            covered_data[(key,next(iter(owners)))].append((begin,end))
        owner=next(iter(owners))
        frame_owner[fid]=owner
        exchange_frames[owner].add(fid)
    # Shared aggregates have shared overhead and must be excluded as a whole.
    aggregates=defaultdict(set)
    for fid, rows in frames.items():
        for row in rows:
            aggregates[(row['aggregate_id'],row['stage'])].add(fid)
    ambiguous=frame_owner.get('ambiguous',set())
    for members in aggregates.values():
        owners={frame_owner.get(fid) for fid in members}
        if len(owners)>1:
            ambiguous.update(o for o in owners if o is not None)
    reused_connections={cid for (cid,_),ids in tuples.items() if len(ids)>1}
    missing_coverage=set()
    for key, messages in ranges.items():
        for begin,end,eid in messages:
            covered=begin
            for a,b in sorted(covered_data[(key,eid)]):
                if b<=covered: continue
                if a>covered: break
                covered=max(covered,b)
                if covered>=end: break
            if covered<end: missing_coverage.add(eid)
    output=[]
    for eid in sorted(expected_exchanges):
        ids=exchange_frames[eid]
        reason = 'missing_stream_coverage' if eid in missing_coverage else 'ambiguous_frames' if eid in ambiguous else 'incomplete_exchange' if eid not in complete else 'unmapped_exchange' if not ids else None
        if any(eid.startswith(cid+'#') for cid in reused_connections):
            reason='reused_connection_tuple'
        if reason is None and any(fid not in deliveries for fid in ids):
            reason='missing_delivery'
        if reason:
            excluded['exchange_'+reason]+=1
            continue
        rows=[r for fid in ids for r in frames[fid]]
        unique={}
        ready={}
        for fid in ids:
            previous=None
            for r in sorted(frames[fid],key=lambda x:x['stage']):
                ready[(fid,r['stage'])]=r['enqueue_ns'] if previous is None else previous['completion_ns']
                previous=r
                key=(r['aggregate_id'],r['stage'])
                if key not in unique or fid==r['aggregate_id']:
                    unique[key]=r

        last=max(deliveries[fid]['completion_ns'] for fid in ids)
        actual_times=[deliveries[fid]['actual_delivery_ns'] for fid in ids if deliveries[fid].get('actual_delivery_ns') is not None]
        if not actual_times or any(deliveries[fid]['completion_ns']==last and deliveries[fid].get('actual_delivery_ns') is None for fid in ids):
            excluded['exchange_final_scheduled_frame_not_delivered']+=1
            continue
        actual=max(actual_times)
        if actual<last:
            raise ValueError('delivery callback precedes scheduled completion')
        output.append(dict(exchange_id=eid,service_us=sum(r['service_ns'] for r in unique.values())/1000,
            span_us=(last-min(r['start_ns'] for r in rows))/1000,
            host_delay_us=(actual-last)/1000,rf_us=sum(r['rf_ns']+r.get('response_rf_ns',0) for r in unique.values())/1000,
            data_rf_us=sum(r['rf_ns'] for r in unique.values())/1000,
            waiting_us=sum(max(0,r['start_ns']-ready[(r['frame_id'],r['stage'])]-(34000+r['backoff_slots']*9000)) for r in unique.values())/1000,
            frames=len(ids),attempts=len(unique),mac_dropped_frames=sum(not deliveries[fid]['success'] for fid in ids)))
        if include_attempts:
            output[-1]['modeled_attempts'] = [dict(
                aggregate_id=r['aggregate_id'], stage=r['stage'], start_ns=r['start_ns'], completion_ns=r['completion_ns'],
                psdu_bytes=r['psdu_bytes'], cw=r['cw'],
                backoff_slots=r['backoff_slots'], response_us=r.get('response_ns',48000)/1000,
                success=r['success'], he_su=r.get('he_su',True), response_rf_us=r.get('response_rf_ns',0)/1000, service_us=r['service_ns']/1000,
                member_count=sum(1 for fid in ids if any(x['aggregate_id']==r['aggregate_id'] and x['stage']==r['stage'] for x in frames[fid])))
                for r in sorted(unique.values(), key=lambda x:x['start_ns'])]
            output[-1]['standalone_tcp_ack_frames'] = sum(frames[fid][0]['tcp']['payload_bytes']==0 for fid in ids)

    return dict(schema_version=2,exchanges=output,exclusions=dict(excluded),
        expected_exchanges=len(expected_exchanges),exact_exchanges=len(output),
        coverage=len(output)/len(expected_exchanges) if expected_exchanges else 0,
        unclosed_sessions=len(sessions-closed),
        mac_drop_probability=sum(not d['success'] for d in deliveries.values())/len(deliveries) if deliveries else None,
        tcp_mac_drop_probability=(sum(not deliveries[fid]['success'] for fid in deliveries if frames.get(fid) and frames[fid][0].get('tcp'))/sum(1 for fid in deliveries if frames.get(fid) and frames[fid][0].get('tcp'))) if any(frames.get(fid) and frames[fid][0].get('tcp') for fid in deliveries) else None,
        protocol_completed_exchanges=len(expected_exchanges & complete),
        incomplete_exchange_fraction=len(expected_exchanges-complete)/len(expected_exchanges) if expected_exchanges else None)
