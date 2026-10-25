"""Bounded, independent disk channels. No target launch/result or classification.

DetailedRecord payloads must already satisfy T2's redaction contract. Build logs
accept bounded known secrets and redact them length-preservingly, across chunks.
Unknown unlabelled secrets cannot be inferred. Original bytes are never included
in exceptions/receipts. Files/receipts are incremental, not power-loss durable;
write-ahead `unconfirmed` survives an interrupted worker. T5 owns EOF/lifecycle.
"""
import hashlib
import json
import os
from pathlib import Path
import struct

MIB = 1024 * 1024
MAX_COUNT = (1 << 64) - 1
CHUNK = 32768
HEADER = struct.Struct('!QQQI32s')


def _number(value):
    if type(value) is not int or value < 0 or value > MAX_COUNT:
        raise OverflowError('counter_out_of_range')
    return value


def _add(a, b):
    return _number(a + _number(b))


def _json(value):
    return json.dumps(value, separators=(',', ':'), ensure_ascii=True).encode()


def _receipt(path, value):
    data = _json(value)
    # Atomic replacement briefly keeps both files. The complete pair is <=64KiB.
    if len(data) > 32768:
        raise ValueError('receipt_capacity')
    tmp = path.with_suffix('.tmp')
    with tmp.open('wb', buffering=0) as f:
        remaining = memoryview(data)
        while remaining:
            written = f.write(remaining)
            if type(written) is not int or not 0 < written <= len(remaining):
                raise OSError('receipt_short_write')
            remaining = remaining[written:]
    os.replace(tmp, path)


def _pwrite(fd, data, offset):
    view = memoryview(data)
    while view:
        n = os.pwrite(fd, view, offset)
        if n <= 0:
            raise OSError('short_write')
        offset += n
        view = view[n:]


def _ring_write(fd, data, at, capacity):
    first = min(len(data), capacity-at)
    _pwrite(fd, data[:first], at)
    if first < len(data):
        _pwrite(fd, data[first:], 0)


def _ring_read(fd, size, at, capacity):
    first = min(size, capacity-at)
    return os.pread(fd, first, at) + (os.pread(fd, size-first, 0) if first < size else b'')


class DetailedTraceSink:
    """Single-writer, disk ring of complete framed sanitized records.

    Framing counts against 1+15 MiB physical file limits. Payload and input byte
    counters are separate. A tiny receipt is replaced twice per record, without
    fsync; no whole-tail rewrite or deferred memory tail. Never reopen a receipt
    for writing: each request needs its own directory.
    """
    def __init__(self, directory, *, head_bytes=MIB, tail_bytes=15*MIB):
        if not 64 <= head_bytes <= MIB or not 64 <= tail_bytes <= 15*MIB:
            raise ValueError('trace_capacity')
        self.directory = Path(directory)
        self.head_capacity, self.tail_capacity = head_bytes, tail_bytes
        self.state = dict(input_bytes=0, sanitized_bytes=0, retained_bytes=0,
                          retained_input_bytes=0, records=0, retained_records=0,
                          dropped_bytes=0, dropped_input_bytes=0, dropped_records=0,
                          source_gap_records=0, last_sequence=0, head_used=0,
                          source_sequence=None,source_input_bytes=None,source_missing_input_bytes=None,
                          tail_start=0, tail_write=0, tail_used=0, tail_records=0,
                          stream_closed=False, trace_truncated=False,
                          context_complete=False, unconfirmed=False, failure=None)
        self.initialized = False
        self.finished = False

    def _initialize(self):
        if self.initialized:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        # Exclusive creation prevents accidentally overwriting prior evidence.
        for name in ['trace.head.bin', 'trace.tail.bin']:
            with (self.directory/name).open('xb'):
                pass
        self.initialized = True
        self._save()

    def _save(self):
        s = self.state
        s['dropped_bytes'] = s['sanitized_bytes']-s['retained_bytes']
        s['dropped_input_bytes'] = s['input_bytes']-s['retained_input_bytes']
        s['dropped_records'] = s['records']-s['retained_records']
        s['trace_truncated'] = bool(s['dropped_records'] or s['source_gap_records'] or s['unconfirmed'] or s['source_missing_input_bytes'])
        _receipt(self.directory/'trace-summary.json', dict(s, head_capacity=self.head_capacity,
                                                        tail_capacity=self.tail_capacity))

    def write(self, record):
        if self.finished or self.state['failure'] or self.state['unconfirmed']:
            raise ValueError('trace_sink_failed')
        seq, incoming, sanitized, payload = record.source_sequence, record.input_bytes, record.sanitized_bytes, record.payload
        for value in [seq, incoming, sanitized]:
            _number(value)
        if not isinstance(payload, bytes) or len(payload) > 65536 or sanitized != len(payload):
            raise ValueError('invalid_detailed_record')
        if seq <= self.state['last_sequence']:
            raise ValueError('nonmonotonic_source_sequence')
        # Validate all resulting counters before changing disk/state.
        _add(self.state['input_bytes'],incoming)
        _add(self.state['sanitized_bytes'],sanitized)
        self._initialize()
        s = self.state
        s['unconfirmed'] = True
        self._save()
        try:
            packet = HEADER.pack(seq,incoming,sanitized,len(payload),hashlib.sha256(payload).digest())+payload
            if not s['tail_records'] and s['head_used']+len(packet) <= self.head_capacity:
                fd=os.open(self.directory/'trace.head.bin',os.O_WRONLY)
                try:
                    _pwrite(fd,packet,s['head_used'])
                finally:
                    os.close(fd)
                s['head_used']+=len(packet)
            elif len(packet) <= self.tail_capacity:
                fd=os.open(self.directory/'trace.tail.bin',os.O_RDWR)
                try:
                    while s['tail_used']+len(packet)>self.tail_capacity:
                        header=_ring_read(fd,HEADER.size,s['tail_start'],self.tail_capacity)
                        _,oldin,oldout,size,_=HEADER.unpack(header)
                        consumed=HEADER.size+size
                        s['tail_start']=(s['tail_start']+consumed)%self.tail_capacity
                        s['tail_used']-=consumed
                        s['tail_records']-=1
                        s['retained_bytes']-=oldout
                        s['retained_input_bytes']-=oldin
                        s['retained_records']-=1
                    _ring_write(fd,packet,s['tail_write'],self.tail_capacity)
                finally:
                    os.close(fd)
                s['tail_write']=(s['tail_write']+len(packet))%self.tail_capacity
                s['tail_used']+=len(packet)
                s['tail_records']+=1
            else:
                packet=None
            s['source_gap_records']+=seq-s['last_sequence']-1
            s['last_sequence']=seq
            s['input_bytes']+=incoming
            s['sanitized_bytes']+=sanitized
            s['records']+=1
            if packet is not None:
                s['retained_bytes']+=sanitized
                s['retained_input_bytes']+=incoming
                s['retained_records']+=1
            s['unconfirmed']=False
            self._save()
        except BaseException:
            s['unconfirmed']=True
            s['failure']='write_failed'
            try:
                self._save()
            except OSError:
                pass
            raise

    def finish(self, *, stream_closed,source_sequence=None,source_input_bytes=None):
        if source_sequence is not None:
            _number(source_sequence)
            if source_sequence<self.state['last_sequence']:
                raise ValueError('source_sequence_conflict')
            self.state['source_sequence']=source_sequence
            self.state['source_gap_records']=source_sequence-self.state['records']
        if source_input_bytes is not None:
            _number(source_input_bytes)
            if source_input_bytes<self.state['input_bytes']:
                raise ValueError('source_byte_conflict')
            self.state['source_input_bytes']=source_input_bytes
            self.state['source_missing_input_bytes']=source_input_bytes-self.state['input_bytes']
        self._initialize()
        self.state['stream_closed']=bool(stream_closed)
        self.finished=True
        self._save()
        return dict(self.state)


def read_trace(directory):
    """Explicit recovery; unconfirmed mutation makes the ring unavailable.

    This convenience reader returns bounded retained bytes in memory. Consumers
    that need streaming should walk the same framed files rather than raw-join.
    """
    directory=Path(directory)
    s=json.loads((directory/'trace-summary.json').read_bytes())
    records=[]
    if s['unconfirmed']:
        return dict(summary=s,records=records)
    for name,start,used,cap in [('trace.head.bin',0,s['head_used'],s['head_capacity']),
                               ('trace.tail.bin',s['tail_start'],s['tail_used'],s['tail_capacity'])]:
        fd=os.open(directory/name,os.O_RDONLY)
        try:
            while used:
                data=_ring_read(fd,HEADER.size,start,cap)
                seq,incoming,sanitized,size,digest=HEADER.unpack(data)
                if size>65536 or HEADER.size+size>used:
                    raise ValueError('trace_corrupt')
                payload=_ring_read(fd,size,(start+HEADER.size)%cap,cap)
                if hashlib.sha256(payload).digest()!=digest:
                    raise ValueError('trace_corrupt')
                records.append(dict(sequence=seq,input_bytes=incoming,sanitized_bytes=sanitized,payload=payload))
                consumed=HEADER.size+size
                used-=consumed
                start=(start+consumed)%cap
        finally:
            os.close(fd)
    return dict(summary=s,records=records)


# The official raw log belongs to its CLI. Do not load legacy log/compression
# code when only the independent detail channel is requested. Lazy aliases keep
# the established import and pickle API for other callers and spawn workers.
_LEGACY_NAMES = ('StatusWindow', 'StatusEvidence', '_Secrets', '_reverse', 'BuildLogSink', '_compress_worker', '_stop', '_log_worker', '_log_confirmation', 'BuildLogPump')

def __getattr__(name):
    if name not in _LEGACY_NAMES:
        raise AttributeError(name)
    from . import trace_log_channels
    value = getattr(trace_log_channels, name)
    globals()[name] = value
    return value

def __dir__():
    return sorted(set(globals()) | set(_LEGACY_NAMES))

__all__ = ['MIB','MAX_COUNT','CHUNK','HEADER','DetailedTraceSink','read_trace',
           'StatusWindow','StatusEvidence','BuildLogSink','BuildLogPump']
