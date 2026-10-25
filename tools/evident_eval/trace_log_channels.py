"""Legacy bounded build-log channel, loaded only when its public API is used."""
import codecs
from dataclasses import dataclass
import gzip
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import select
import socket
import struct
import time
from .trace_channels import MIB, MAX_COUNT, CHUNK, HEADER, _number, _add, _json, _receipt, _pwrite, _ring_write, _ring_read

@dataclass(frozen=True)
class StatusWindow:
    start: int
    end: int
    raw: bytes
    text: str
    decoded_range: tuple


class StatusEvidence:
    """Bounded original byte observer seam; never classifies a build.

    callback(window) returns (kind, absolute_start, absolute_end) evidence spans.
    Hashes/ranges/window hashes only are persisted, never raw text or arbitrary
    callback output. T5 must bind pinned classifier semantics, incremental UTF8,
    overlap, and required chunk size explicitly; this seam alone is not official
    compatibility. text is the original incremental UTF8 decode (replacement),
    with decoded_range covering its contributing bytes including a prior
    incomplete codepoint. raw is the exact overlapping original byte window.
    """
    KINDS={'marker','dependency','infra','artifact','status'}
    def __init__(self, callback=None, *, chunk_bytes=32768, overlap_bytes=512):
        if not 1<=chunk_bytes<=32768 or not 0<=overlap_bytes<=4096:
            raise ValueError('status_window_capacity')
        self.callback=callback
        self.chunk_bytes,self.overlap_bytes=chunk_bytes,overlap_bytes
        self.pending=bytearray()
        self.overlap=b''
        self.offset=0
        self.evidence=[]
        self.evidence_bytes=0
        self.gaps=set()
        self.closed=False
        self.decoder=codecs.getincrementaldecoder('utf-8')('replace')

    def feed(self,data,offset):
        if offset!=self.offset:
            self.gaps.add('input_gap')
            self.pending.clear()
            self.overlap=b''
            self.decoder.reset()
        self.offset=offset+len(data)
        for at in range(0,len(data),self.chunk_bytes):
            self.pending.extend(data[at:at+self.chunk_bytes])
            while len(self.pending)>=self.chunk_bytes:
                block=bytes(self.pending[:self.chunk_bytes])
                del self.pending[:self.chunk_bytes]
                end=offset+at+min(self.chunk_bytes,len(data)-at)-len(self.pending)
                self._observe(block,end)

    def _observe(self,block,end,final=False):
        raw=self.overlap+block
        start=end-len(raw)
        prior=len(self.decoder.getstate()[0])
        text=self.decoder.decode(block,final=final)
        remaining=len(self.decoder.getstate()[0])
        decoded_range=(end-len(block)-prior,end-remaining)
        if self.callback is not None and not self.gaps:
            try:
                window=StatusWindow(start,end,raw,text,decoded_range)
                for number,item in enumerate(self.callback(window)):
                    if number>=256:
                        raise ValueError()
                    kind,a,b=item
                    if kind not in self.KINDS or type(a) is not int or type(b) is not int or not start<=a<b<=end:
                        raise ValueError()
                    record=dict(kind=kind,range=[a,b],sha256=hashlib.sha256(raw[a-start:b-start]).hexdigest(),
                                window_range=[start,end],window_sha256=hashlib.sha256(raw).hexdigest())
                    encoded=_json(record)
                    if self.evidence_bytes+len(encoded)>24000:
                        raise ValueError()
                    self.evidence_bytes+=len(encoded)
                    self.evidence.append(record)
            except BaseException:
                self.gaps.add('callback_failed_or_overflow')
        self.overlap=raw[-self.overlap_bytes:] if self.overlap_bytes else b''

    def finish(self):
        if self.pending:
            self._observe(bytes(self.pending),self.offset,final=True)
            self.pending.clear()
        elif self.decoder.getstate()[0]:
            self._observe(b'',self.offset,final=True)
        self.closed=True

    def snapshot(self):
        return dict(capable=self.callback is not None,complete=bool(self.callback is not None and not self.gaps and self.closed),
                    gaps=sorted(self.gaps),evidence=list(self.evidence),stream_closed=self.closed)


class _Secrets:
    """One scan of original bytes, constant-length replacement (no expansion)."""
    def __init__(self,secrets):
        self.secrets=tuple(sorted(set(secrets),key=len,reverse=True))
        if len(self.secrets)>64 or any(not isinstance(x,bytes) or not 1<=len(x)<=4096 for x in self.secrets):
            raise ValueError('secret_capacity')
        self.carry=b''
        self.maxlen=max([len(x) for x in self.secrets],default=1)
        self.redacted=False

    def feed(self,data,final=False):
        if not self.secrets:
            return data
        raw=self.carry+data
        limit=len(raw) if final else max(0,len(raw)-self.maxlen+1)
        out=bytearray()
        at=0
        while at<limit:
            match=next((x for x in self.secrets if raw.startswith(x,at)),None)
            if match is None:
                out.append(raw[at]); at+=1
            else:
                out.extend(b'*'*len(match)); at+=len(match); self.redacted=True
        self.carry=raw[at:]
        return bytes(out)


def _reverse(fd,start,end):
    while end-start>1:
        count=min(65536,(end-start)//2)
        left=os.pread(fd,count,start)
        right=os.pread(fd,count,end-count)
        _pwrite(fd,right[::-1],start)
        _pwrite(fd,left[::-1],end-count)
        start+=count; end-=count


class BuildLogSink:
    """Single-writer original-format log, 224 MiB head + independent 32 MiB tail.

    finish() is required to publish an ordered tail and final hashes. Interrupted
    receipts leave unconfirmed/log_complete=false; active ring files are never
    supplied as contiguous official build.log. Writes fail closed for storage,
    but continue accounting. Use BuildLogPump to isolate slow/faulty filesystems.
    """
    def __init__(self,directory,*,limit_bytes=256*MIB,tail_bytes=32*MIB,known_secrets=(),status_observer=None):
        if not 2<=limit_bytes<=256*MIB or not 1<=tail_bytes<limit_bytes:
            raise ValueError('log_capacity')
        self.directory=Path(directory)
        self.directory.mkdir(parents=True,exist_ok=True)
        with (self.directory/'build.log').open('xb'):
            pass
        self.limit,self.tail_capacity=limit_bytes,tail_bytes
        self.head_capacity=limit_bytes-tail_bytes
        self.redactor=_Secrets(known_secrets)
        self.observer=status_observer or StatusEvidence()
        self.input_bytes=self.stream_bytes=self.sanitized_bytes=self.retained_bytes=0
        self.tail_write=0
        self.overflow=self.failed=self.finished=False
        self.gaps=[]
        self.stream_closed=False
        self._save(unconfirmed=False)

    def _summary(self,unconfirmed=False,fragments=None):
        return dict(input_bytes=self.input_bytes,sanitized_bytes=self.sanitized_bytes,
                    stream_bytes=self.stream_bytes,missing_input_bytes=self.stream_bytes-self.input_bytes,
                    retained_bytes=self.retained_bytes,dropped_bytes=self.sanitized_bytes-self.retained_bytes,
                    stream_closed=self.stream_closed,log_complete=bool(self.finished and self.stream_closed and not self.overflow and not self.failed and not self.gaps),
                    overflow=self.overflow,unconfirmed=unconfirmed,failure='write_failed' if self.failed else None,
                    content_redacted=self.redactor.redacted,gaps=list(self.gaps),
                    fragments=fragments or [],status_evidence=self.observer.snapshot())

    def _save(self,**kwargs):
        _receipt(self.directory/'build-log-summary.json',self._summary(**kwargs))

    def write(self,data,offset=None):
        if self.finished:
            raise ValueError('log_finished')
        if not isinstance(data,bytes):
            raise ValueError('log_bytes_required')
        if offset is None:
            offset=self.stream_bytes
        _number(offset)
        _add(offset,len(data))
        if offset<self.stream_bytes:
            raise ValueError('nonmonotonic_log_offset')
        if offset>self.stream_bytes:
            # Bounded gap list; fragment offsets no longer imply contiguous bytes.
            if len(self.gaps)<64:
                self.gaps.append([self.stream_bytes,offset])
            elif self.gaps[-1]!= 'additional_input_gaps':
                self.gaps[-1]='additional_input_gaps'
            self.failed=True
        self.observer.feed(data,offset)
        self.input_bytes=_add(self.input_bytes,len(data))
        self.stream_bytes=offset+len(data)
        for start in range(0,len(data),65536):
            self._store(self.redactor.feed(data[start:start+65536]))

    def _store(self,data):
        if not data:
            return
        if not self.failed and not self.overflow and self.retained_bytes+len(data)>self.limit:
            fill=self.limit-self.retained_bytes
            if fill:
                self._store(data[:fill])
                data=data[fill:]
        self.sanitized_bytes=_add(self.sanitized_bytes,len(data))
        if self.failed:
            return
        try:
            self._save(unconfirmed=True)
            if not self.overflow and self.sanitized_bytes<=self.limit:
                fd=os.open(self.directory/'build.log',os.O_WRONLY)
                try:
                    _pwrite(fd,data,self.retained_bytes)
                finally:
                    os.close(fd)
                self.retained_bytes+=len(data)
            else:
                if not self.overflow:
                    old=self.directory/'build.log'
                    fd=os.open(old,os.O_RDWR)
                    try:
                        tail=os.pread(fd,self.tail_capacity,self.head_capacity)
                        os.ftruncate(fd,self.head_capacity)
                    finally:
                        os.close(fd)
                    old.rename(self.directory/'build.head.log')
                    fd=os.open(self.directory/'build.tail.ring',os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600)
                    try:
                        _pwrite(fd,tail,0)
                    finally:
                        os.close(fd)
                    self.tail_write=len(tail)%self.tail_capacity
                    self.retained_bytes=self.head_capacity+len(tail)
                    self.overflow=True
                fd=os.open(self.directory/'build.tail.ring',os.O_RDWR)
                try:
                    if len(data)>=self.tail_capacity:
                        data=data[-self.tail_capacity:]
                        self.tail_write=0
                    _ring_write(fd,data,self.tail_write,self.tail_capacity)
                    self.tail_write=(self.tail_write+len(data))%self.tail_capacity
                    self.retained_bytes=min(self.limit,self.retained_bytes+len(data))
                finally:
                    os.close(fd)
            self._save(unconfirmed=False)
        except OSError:
            self.failed=True
            # Part of the current write may be on disk: retained count is a
            # confirmed lower bound and no hashes/ranges are published as trusted.
            try:
                self._save(unconfirmed=True)
            except OSError:
                pass

    def finish(self,*,stream_closed,source_bytes=None):
        if self.finished:
            return self._summary(unconfirmed=self.failed,fragments=self.fragments)
        if source_bytes is not None:
            _number(source_bytes)
            if source_bytes<self.stream_bytes:
                raise ValueError('source_byte_conflict')
            if source_bytes>self.stream_bytes:
                if len(self.gaps)<64:
                    self.gaps.append([self.stream_bytes,source_bytes])
                else:
                    self.gaps[-1]='additional_input_gaps'
                self.failed=True
                self.observer.gaps.add('input_gap')
                self.stream_bytes=source_bytes
        self._store(self.redactor.feed(b'',final=True))
        self.observer.finish()
        self.stream_closed=bool(stream_closed)
        self.fragments=[]
        try:
            self._save(unconfirmed=True)
            if self.overflow and not self.failed:
                fd=os.open(self.directory/'build.tail.ring',os.O_RDWR)
                try:
                    _reverse(fd,0,self.tail_write)
                    _reverse(fd,self.tail_write,self.tail_capacity)
                    _reverse(fd,0,self.tail_capacity)
                finally:
                    os.close(fd)
                (self.directory/'build.tail.ring').rename(self.directory/'build.tail.log')
            if not self.failed:
                specs=([('build.head.log',0,self.head_capacity),('build.tail.log',self.sanitized_bytes-self.tail_capacity,self.sanitized_bytes)]
                       if self.overflow else [('build.log',0,self.sanitized_bytes)])
                for name,start,end in specs:
                    digest=hashlib.sha256()
                    with (self.directory/name).open('rb') as f:
                        for block in iter(lambda:f.read(65536),b''):
                            digest.update(block)
                    self.fragments.append(dict(path=name,ranges=[[start,end]],sha256=digest.hexdigest(),bytes=end-start))
            self.finished=True
            self._save(unconfirmed=self.failed,fragments=self.fragments)
        except OSError:
            self.failed=True
            self.finished=True
        return self._summary(unconfirmed=self.failed,fragments=self.fragments)

    def compress(self,*,deadline,cancel=None):
        if not self.finished:
            raise ValueError('compression_before_finish')
        if time.monotonic()>=deadline:
            return dict(status='budget_exhausted',fragments=[])
        context=mp.get_context('spawn')
        receiver,sender=context.Pipe(duplex=False)
        process=context.Process(target=_compress_worker,args=(str(self.directory),self.fragments,sender),daemon=True)
        try:
            process.start()
        except (OSError,ValueError,TypeError,RuntimeError,AttributeError):
            sender.close(); receiver.close()
            return dict(status='failed',fragments=[])
        sender.close()
        result=dict(status='budget_exhausted',fragments=[])
        while time.monotonic()<deadline:
            if cancel is not None and cancel():
                result['status']='cancelled'; break
            if receiver.poll(.02):
                try:
                    result=receiver.recv()
                except EOFError:
                    result=dict(status='failed',fragments=[])
                break
            if not process.is_alive():
                result=dict(status='failed',fragments=[]); break
        _stop(process)
        receiver.close()
        return result


def _compress_worker(directory,fragments,channel):
    out=[]
    try:
        for fragment in fragments:
            name=fragment['path']
            tmp=Path(directory)/(name+'.gz.partial')
            digest=hashlib.sha256()
            with (Path(directory)/name).open('rb') as src, gzip.open(tmp,'wb') as dst:
                for block in iter(lambda:src.read(65536),b''):
                    digest.update(block)
                    dst.write(block)
            if digest.hexdigest()!=fragment['sha256']:
                tmp.unlink()
                raise ValueError('compression_source_changed')
            tmp.rename(Path(directory)/(name+'.gz'))
            out.append(dict(source=name,path=name+'.gz',uncompressed_sha256=fragment['sha256'],ranges=fragment['ranges']))
        channel.send(dict(status='complete',fragments=out))
    except BaseException:
        channel.send(dict(status='failed',fragments=out))
    finally:
        channel.close()


def _stop(process):
    if process.pid is None:
        return
    if process.is_alive():
        process.terminate()
    process.join(.15)
    if process.is_alive():
        process.kill(); process.join(.15)


def _log_worker(receiver,reply,sink):
    consumed = completed = 0
    try:
        while True:
            packet=receiver.recv(CHUNK+9)
            if len(packet)==9 and packet[:1]==b'E':
                source_bytes=struct.unpack('!Q',packet[1:])[0]
                summary=sink.finish(stream_closed=True,source_bytes=source_bytes)
                reply.send(dict(protocol='build-log-ack-v1',kind='final',
                                consumed_bytes=consumed,write_completed_bytes=completed,
                                source_bytes=source_bytes,summary=summary))
                return
            if packet[:1]!=b'D' or len(packet)<10:
                raise ValueError('invalid_log_packet')
            offset=struct.unpack('!Q',packet[1:9])[0]
            consumed=_add(consumed,len(packet)-9)
            sink.write(packet[9:],offset)
            completed=_add(completed,len(packet)-9)
    except BaseException:
        try:
            # A failure notice proves only these local IPC/write-return counts.
            # It is not a finish acknowledgement or evidence of saved body bytes.
            reply.send(dict(protocol='build-log-ack-v1',kind='failed',
                            consumed_bytes=consumed,write_completed_bytes=completed))
        except (BrokenPipeError,OSError):
            pass
    finally:
        receiver.close(); reply.close()


def _log_confirmation(message, total, offered):
    """Validate the typed worker envelope before clearing any terminal deficit.

    consumed = bytes received from IPC; completed = bytes for which write()
    returned, including deliberate storage drops. Neither proves persistence.
    Only a consistent final summary with ordered fragment hashes confirms the
    retained body count. A notice/invalid ACK leaves all offered bytes lacking a
    terminal ACK; unknown counts remain None, never an invented zero.
    """
    consumed = completed = summary = persisted = None
    confirmed = False
    failure = None
    if message is None:
        return consumed, completed, confirmed, summary, persisted, failure
    if (not isinstance(message,dict) or message.get('protocol')!='build-log-ack-v1'
            or message.get('kind') not in ('final','failed')):
        return consumed, completed, confirmed, summary, persisted, 'invalid_worker_ack'
    received, returned = message.get('consumed_bytes'), message.get('write_completed_bytes')
    if not (type(received) is int and type(returned) is int and 0<=returned<=received<=offered):
        return consumed, completed, confirmed, summary, persisted, 'invalid_worker_ack'
    consumed, completed = received, returned
    if message['kind']=='failed':
        return consumed, completed, confirmed, summary, persisted, 'worker_failed'
    candidate=message.get('summary')
    try:
        if (type(message.get('source_bytes')) is not int or message['source_bytes']!=total
                or consumed!=offered or completed!=consumed or not isinstance(candidate,dict)):
            raise ValueError()
        for key in ('input_bytes','stream_bytes','missing_input_bytes','sanitized_bytes',
                    'retained_bytes','dropped_bytes'):
            _number(candidate[key])
        if (candidate['input_bytes']!=consumed or candidate['stream_bytes']!=total
                or candidate['missing_input_bytes']!=total-consumed
                or candidate['retained_bytes']+candidate['dropped_bytes']!=candidate['sanitized_bytes']
                or candidate['stream_closed'] is not True
                or type(candidate['unconfirmed']) is not bool
                or type(candidate['log_complete']) is not bool
                or candidate['failure'] not in (None,'write_failed')):
            raise ValueError()
        if candidate['log_complete'] and (candidate['unconfirmed'] or candidate['failure']
                                          or total!=consumed or candidate['dropped_bytes']):
            raise ValueError()
        if not candidate['unconfirmed']:
            if candidate['failure'] is not None:
                raise ValueError()
            fragments=candidate['fragments']
            if not isinstance(fragments,list) or not 1<=len(fragments)<=2:
                raise ValueError()
            retained=0
            paths=set()
            for fragment in fragments:
                name=fragment['path']
                if name not in ('build.log','build.head.log','build.tail.log') or name in paths:
                    raise ValueError()
                paths.add(name)
                digest=fragment['sha256']
                if (not isinstance(digest,str) or len(digest)!=64
                        or any(char not in '0123456789abcdef' for char in digest)):
                    raise ValueError()
                ranges=fragment['ranges']
                if not isinstance(ranges,list) or len(ranges)!=1 or len(ranges[0])!=2:
                    raise ValueError()
                start,end=ranges[0]
                _number(start); _number(end); _number(fragment['bytes'])
                if not start<=end<=total or fragment['bytes']!=end-start:
                    raise ValueError()
                retained=_add(retained,fragment['bytes'])
            if retained!=candidate['retained_bytes']:
                raise ValueError()
            persisted=retained
        confirmed=True
        summary=candidate
    except (KeyError,TypeError,ValueError,OverflowError):
        failure='invalid_worker_ack'
    return consumed, completed, confirmed, summary, persisted, failure


class BuildLogPump:
    """Caller-owned FD drain; sink in a killable process, no feeder threads.

    drain does not close source_fd, even on deadline/cancel. T1/T5 must arrange
    continued draining during target cancellation and decide when read ownership
    ends. Parent input bytes are exact; accepted packets are only offered until
    a validated typed EOF acknowledgement. Failure notices do not clear this
    terminal deficit. Worker IPC consumption, successful write() returns, and
    retained body persistence are separate counters, with unknowns as None.
    No acknowledgement means unconfirmed, never an invented complete log or
    target exit code.
    """
    def __init__(self,sink,*,queue_packets=8):
        if not 1<=queue_packets<=64:
            raise ValueError('queue_capacity')
        self.context=mp.get_context('spawn')
        sender,receiver=socket.socketpair(socket.AF_UNIX,socket.SOCK_DGRAM)
        sender.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,queue_packets*(CHUNK+8))
        sender.setblocking(False)
        self.sender=sender
        self.queue_packets=queue_packets
        parent,child=self.context.Pipe(duplex=False)
        self.reply=parent
        self.process=self.context.Process(target=_log_worker,args=(receiver,child,sink),daemon=True)
        self.start_failed=False
        try:
            self.process.start()
        except (OSError,ValueError,TypeError,RuntimeError,AttributeError):
            self.start_failed=True
        receiver.close(); child.close()

    def drain(self,source_fd,*,deadline,cancel=None):
        total=offered=dropped=0
        closed=False
        failure='startup_failed' if self.start_failed else None
        try:
            while time.monotonic()<deadline and not (cancel is not None and cancel()):
                ready,_,_=select.select([source_fd],[],[],.02)
                if not ready:
                    continue
                data=os.read(source_fd,CHUNK)
                if not data:
                    closed=True; break
                start=total
                total=_add(total,len(data))
                try:
                    if failure:
                        raise BlockingIOError()
                    self.sender.send(b'D'+struct.pack('!Q',start)+data)
                    offered+=len(data)
                except (BlockingIOError,BrokenPipeError,ConnectionRefusedError,OSError):
                    dropped+=len(data)
            result=None
            if closed and not self.start_failed:
                end=min(deadline,time.monotonic()+.5)
                while time.monotonic()<end:
                    try:
                        self.sender.send(b'E'+struct.pack('!Q',total)); break
                    except (BlockingIOError,OSError):
                        time.sleep(.005)
                while time.monotonic()<end:
                    if self.reply.poll(.01):
                        try:
                            result=self.reply.recv()
                        except EOFError:
                            pass
                        break
            consumed,completed,confirmed,summary,persisted,worker_failure = _log_confirmation(result,total,offered)
            return dict(input_bytes=total,offered_bytes=offered,dropped_bytes=dropped,
                        stream_closed=closed,worker_confirmed=confirmed,
                        worker_consumed_bytes=consumed,worker_write_completed_bytes=completed,
                        unconfirmed_bytes=0 if confirmed else offered,
                        persisted_bytes=persisted,storage_confirmed=persisted is not None,
                        log_complete=bool(confirmed and summary.get('log_complete') and not dropped and closed),
                        failure=failure or worker_failure,worker_summary=summary)
        finally:
            _stop(self.process)
            self.sender.close(); self.reply.close()

# Preserve historical import/pickle identities; the public module resolves lazily.
for _name in ('StatusWindow', 'StatusEvidence', '_Secrets', '_reverse', 'BuildLogSink', '_compress_worker', '_stop', '_log_worker', '_log_confirmation', 'BuildLogPump'):
    globals()[_name].__module__ = __package__ + ".trace_channels"
