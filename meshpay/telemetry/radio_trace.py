"""Opt-in TCP stream ranges for radio attribution; no payload retention.

Exchange IDs use the initiating summary's ordinal on a canonical TCP tuple.
The analyzer binds this tuple to a captured SYN/ISN; reused tuples are excluded.
"""
from __future__ import annotations

import atexit
import gzip
import json
import os
from pathlib import Path
import threading
import time
from uuid import uuid4


_ACTIVE = set()
_ACTIVE_LOCK = threading.Lock()


def close_all():
    with _ACTIVE_LOCK:
        sessions = list(_ACTIVE)
    for session in sessions:
        session.close()


atexit.register(close_all)


class RadioSession:
    def __init__(self, conn, node: str, initiator: bool, directory: Path):
        local, peer = conn.getsockname(), conn.getpeername()
        self.local, self.peer = list(local[:2]), list(peer[:2])
        self.connection = sorted([self.local, self.peer], key=lambda x: (x[0], x[1]))
        self.connection_id = json.dumps(self.connection, separators=(',', ':'))
        self.session_id = uuid4().hex
        self.initiator = initiator
        self.ordinal = 0
        self.exchange_id = None
        self.offset = {'send': 0, 'receive': 0}
        self.lock = threading.RLock()
        directory.mkdir(parents=True, exist_ok=True)
        self.stream = gzip.open(directory / f'{node}-{self.session_id}.jsonl.gz', 'xt', encoding='utf-8')
        self.emit('session_open', local=self.local, peer=self.peer, initiator=initiator)
        with _ACTIVE_LOCK:
            _ACTIVE.add(self)

    def emit(self, event: str, **fields):
        with self.lock:
            if self.stream.closed:
                return  # the session_close record is the explicit observation cutoff
            row = dict(schema_version=2, event=event, monotonic_ns=time.monotonic_ns(),
                       connection_id=self.connection_id, session_id=self.session_id, **fields)
            self.stream.write(json.dumps(row, separators=(',', ':'), allow_nan=False)+'\n')

    def message(self, direction: str, msg: dict, size: int):
        with self.lock:
            if self.stream.closed:
                return
            if msg.get('type') == 'summary' and ((direction == 'send') == self.initiator):
                self.ordinal += 1
                self.exchange_id = f'{self.connection_id}#{self.ordinal}'
            begin = self.offset[direction]
            self.offset[direction] += size
            self.emit('message', exchange_id=self.exchange_id, direction=direction,
                      local=self.local, peer=self.peer, message_type=msg.get('type'),
                      begin=begin, end=begin+size)
            if msg.get('type') == 'exchange_ack':
                self.emit('exchange_complete', exchange_id=self.exchange_id, direction=direction)

    def close(self):
        with self.lock:
            if not self.stream.closed:
                self.emit('session_close', send_bytes=self.offset['send'], receive_bytes=self.offset['receive'])
                self.stream.close()
                with _ACTIVE_LOCK:
                    _ACTIVE.discard(self)


class ObservedFile:
    def __init__(self, stream, session: RadioSession):
        self.stream, self.radio_session = stream, session

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def close(self):
        try:
            self.stream.close()
        finally:
            self.radio_session.close()


def makefiles(conn, node: str, *, initiator: bool):
    directory = os.environ.get('MESHPAY_RADIO_SIDECAR_DIR')
    reader = writer = None
    try:
        if not directory:
            reader = conn.makefile('r')
            writer = conn.makefile('w')
            return reader, writer
        reader = conn.makefile('r', encoding='utf-8', newline='\n')
        writer = conn.makefile('w', encoding='utf-8', newline='\n')
        session = RadioSession(conn, node, initiator, Path(directory))
        return ObservedFile(reader, session), ObservedFile(writer, session)
    except BaseException:
        for resource in (writer, reader):
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    pass
        raise
