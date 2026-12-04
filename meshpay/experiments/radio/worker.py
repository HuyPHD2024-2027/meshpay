#!/usr/bin/env python3
"""Bounded open-loop TCP exchange worker for radio preflights."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import queue
import random
import socket
import sys
import threading
import time

from meshpay.paths import ROOT
from meshpay.telemetry.radio_trace import makefiles


def send(writer,msg):
    line=json.dumps(msg,separators=(',',':'))+'\n'
    writer.write(line)
    writer.radio_session.message('send',msg,len(line.encode()))
    writer.flush()


def receive(reader):
    line=reader.readline()
    if not line: raise EOFError('peer closed')
    msg=json.loads(line)
    reader.radio_session.message('receive',msg,len(line.encode()))
    return msg


def serve_connection(conn):
    conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
    reader,writer=makefiles(conn,'receiver',initiator=False)
    try:
        while True:
            request=receive(reader)
            if request['type']!='summary':raise ValueError('expected summary')
            send(writer,{'type':'summary','data':'x'*256})
            send(writer,{'type':'bundle_batch','data':'x'*2048})
            receive(reader)
            send(writer,{'type':'exchange_ack'})
    except (EOFError,ConnectionError,TimeoutError,OSError):
        pass
    finally:
        writer.close();reader.close();conn.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role',choices=['server','client'])
    parser.add_argument('--host',default='10.0.0.1')
    parser.add_argument('--port',type=int,default=9851)
    parser.add_argument('--duration',type=float,default=10)
    parser.add_argument('--rate',type=float,default=10)
    parser.add_argument('--mode',choices=['poisson','backlog'],default='poisson')
    parser.add_argument('--start-at',type=float,default=0.)
    parser.add_argument('--seed',type=int,default=101)
    parser.add_argument('--name',default='sender')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.role=='server':
        listener=socket.socket();listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        listener.bind(('0.0.0.0',args.port));listener.listen()
        args.output.write_text('ready\n')
        while True:
            conn,_=listener.accept();conn.settimeout(10)
            threading.Thread(target=serve_connection,args=(conn,),daemon=True).start()
    rng=random.Random(args.seed)
    arrivals=queue.Queue()
    stats={'offered':0,'completed':0,'failed':0,'queue_remaining':0}
    def produce():
        start=time.monotonic();due=start
        while due<start+args.duration:
            due+=rng.expovariate(args.rate)
            if due>=start+args.duration:break
            if args.mode!='backlog':time.sleep(max(0,due-time.monotonic()))
            arrivals.put(due);stats['offered']+=1
        arrivals.put(None)
    deadline=max(time.monotonic(),args.start_at)+args.duration+15
    connect_begin=time.monotonic_ns()
    conn=socket.create_connection((args.host,args.port),timeout=10)
    conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1);conn.settimeout(10)
    connect_end=time.monotonic_ns()
    stats['connect_duration_us']=(connect_end-connect_begin)/1000
    reader,writer=makefiles(conn,args.name,initiator=True)
    writer.radio_session.emit('connect_timing',begin_ns=connect_begin,end_ns=connect_end)
    time.sleep(max(0,args.start_at-time.monotonic()))
    producer=threading.Thread(target=produce);producer.start()
    try:
        while time.monotonic()<deadline:
            arrival=arrivals.get()
            if arrival is None:break
            try:
                send(writer,{'type':'summary','data':'x'*256})
                receive(reader);receive(reader)
                send(writer,{'type':'bundle_batch','data':'x'*64})
                receive(reader);stats['completed']+=1
            except (OSError,ValueError,EOFError):
                stats['failed']+=1;break
    finally:
        producer.join();stats['queue_remaining']=max(0,stats['offered']-stats['completed']-stats['failed'])
        writer.close();reader.close();conn.close()
        args.output.write_text(json.dumps(stats,indent=2)+'\n')


if __name__=='__main__':main()
