"""Bounded strace source -> critical index -> lossy, isolated detailed branch.

Linux TraceSession.start owns the read FD (no target launch or target result).
prepare() starts an isolated parser *before* a formal launch. Startup readiness
(default 15 s), each record RPC (default 1 s), and source poll (50 ms) are distinct
bounds. All preparation consumes the existing activity budget at integration.
No timeout causes target launch/relaunch or silent tracer fallback.
"""
from dataclasses import dataclass
import ast
import hashlib
import json
import multiprocessing as mp
import os
import re
import select
import socket
import struct
import threading
import time

from .failure_index import ContextStore, ProcessEvent, encoded, record_process_event

MAX_RECORD = 64 * 1024
READ_SIZE = 16 * 1024
ENV_ALLOWLIST = {'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ', 'SOURCE_DATE_EPOCH'}
CREDENTIAL = re.compile(r'(?i)(?:token|password|passwd|secret|api[-_]?key|authorization|credential)')
QUOTED = r'"(?:[^"\\]|\\.)*"'
CRITICAL_CALLS = frozenset(('execve','execveat','clone','clone3','fork','vfork','chdir','chroot',
                          'fchdir','setns','unshare','pivot_root','exit','exit_group'))
# Names/operands are an explicit metadata schema, never copied syscall bodies.
METADATA_CALLS = frozenset(('open','openat','openat2','creat','close','dup','dup2','dup3','fcntl','fcntl64',
    'lseek','stat','stat64','lstat','lstat64','fstat','fstat64','newfstatat','fstatat64','statx',
    'access','faccessat','faccessat2','readlink','readlinkat','getcwd','mkdir','mkdirat','rmdir',
    'rename','renameat','renameat2','unlink','unlinkat','link','linkat','symlink','symlinkat',
    'chmod','fchmod','fchmodat','fchmodat2','chown','lchown','fchown','fchownat','umask',
    'truncate','ftruncate','utime','utimes','futimesat','utimensat','mknod','mknodat',
    'statfs','fstatfs','getxattr','lgetxattr','fgetxattr','setxattr','lsetxattr','fsetxattr',
    'listxattr','llistxattr','flistxattr','removexattr','lremovexattr','fremovexattr',
    'mmap','mmap2','munmap','mprotect','pkey_mprotect','brk','mremap','msync','mincore',
    'madvise','mlock','mlock2','munlock','mlockall','munlockall','remap_file_pages',
    'process_madvise','process_mrelease','memfd_secret','wait4','waitid','kill','tgkill','tkill',
    'pidfd_open','pidfd_send_signal','pidfd_getfd','prctl','arch_prctl')) | CRITICAL_CALLS
FD_COUNTS = {name:1 for name in ('close','dup','fcntl','fcntl64','lseek','fstat','fstat64','openat',
    'openat2','newfstatat','fstatat64','faccessat','faccessat2','readlinkat','mkdirat','unlinkat',
    'fchmod','fchmodat','fchmodat2','fchown','fchownat','ftruncate','fstatfs','fgetxattr','fsetxattr',
    'flistxattr','fremovexattr','fchdir')}
FD_COUNTS.update(dup2=2,dup3=2)


def _metadata(body, name):
    """Bounded scalar projection; unsupported operands/returns stay explicit."""
    known=name in METADATA_CALLS
    if not known and not re.fullmatch(r'[a-z][a-z0-9_]{0,63}',name):return None
    unknown=[] if known else ['name']
    result=body.rpartition(') = ')[2].split(None,2)
    value=None;error=None
    if result and re.fullmatch(r'-?(?:0x[0-9a-fA-F]{1,16}|[0-9]{1,20})',result[0]):
        value=int(result[0],16 if '0x' in result[0] else 10)
        if value==-1 and len(result)>1 and re.fullmatch(r'E[A-Z0-9_]{1,31}',result[1]):error=result[1]
    else:unknown.append('return_value')
    count=FD_COUNTS.get(name,0);fds=[]
    if count:
        args=body[body.find('(')+1:].split(',',count)
        for index in range(count):
            token=args[index].split(')',1)[0].strip() if index<len(args) else ''
            if re.fullmatch(r'-?[0-9]{1,10}',token):fds.append(int(token))
            else:fds.append(None);unknown.append('fd_operand_'+str(index))
    return dict(name=name if known else None,return_value=value,errno=error,fd_operands=fds,unknown_fields=unknown)


def redact_string(value, secrets=()):
    """Return original or empty, never rewrite output markers as more input.

    The length gate precedes scanning/regex; no replacement string is generated.
    Every output is therefore non-expansive even for one-character credentials
    or credentials equal to a former marker literal.
    """
    if len(value) > MAX_RECORD:
        return ''
    if any(secret and secret in value for secret in secrets):
        return ''
    if re.search(r'(?i)https?://[^/@\s]+:[^/@\s]+@', value):
        return ''
    if re.search(r'(?i)(?:token|password|passwd|secret|api[-_]?key|authorization|credential)\s*[:=]', value):
        return ''
    return value


def _arguments(text):
    """Split strace argument text without executing it; nesting is bounded by line."""
    parts, start, depth, quoted, escaped = [], 0, 0, False, False
    for i, char in enumerate(text):
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{(':
            depth += 1
        elif char in ']})':
            depth -= 1
        elif char == ',' and depth == 0:
            parts.append(text[start:i].strip())
            start = i + 1
    parts.append(text[start:].strip())
    return parts


def parse_record(raw, sequence):
    """Return only structured, redacted content; never echo raw errors/unknowns."""
    text = raw.decode('utf-8', 'replace')
    match = re.match(r'(?:\[pid\s+)?(\d+)\]?\s+(.*)', text)
    if not match:
        return ProcessEvent(sequence, None, 'ignored')
    pid, body = int(match[1]), match[2]
    stamp = None
    timestamp = re.match(r'(\d{2}:\d{2}:\d{2}(?:\.\d+)?|\d{10}(?:\.\d+)?)\s+(.*)', body)
    if timestamp:
        stamp, body = timestamp.groups()
    def event(kind, data=None, missing=()):
        return ProcessEvent(sequence, pid, kind, observed_time=stamp, data=data or {}, missing_context=list(missing))
    if '<unfinished ...>' in body:
        return event('gap', {'reason': 'unfinished_record'})
    if re.match(r'<\.\.\. \w+ resumed>', body):
        return event('gap', {'reason': 'resumed_record_unreconstructed'})
    name=body.partition('(')[0]
    if name not in CRITICAL_CALLS and not body.startswith('+++'):
        metadata=_metadata(body,name)
        return event('syscall' if name in METADATA_CALLS else 'ignored',metadata) if metadata is not None else event('ignored')
    exited = re.match(r'\+\+\+ exited with (\d+) \+\+\+', body)
    killed = re.match(r'\+\+\+ killed by (SIG[A-Z0-9]+)', body)
    if exited:
        return event('exit', {'exit_code': int(exited[1])})
    if killed:
        return event('signal', {'signal': killed[1]})
    changed = re.fullmatch(r'(chdir|chroot)\((' + QUOTED + r')\)\s+=\s+0', body)
    if changed:
        path = ast.literal_eval(changed[2])
        if len(path.encode()) > 1024:
            return event('gap', {'reason': 'path_truncated'})
        clean_path = redact_string(path)
        if clean_path != path:
            return event('gap', {'reason': 'path_redacted'})
        return event(changed[1], {'path': clean_path})
    if re.fullmatch(r'fchdir\(\d+\)\s+=\s+0', body):
        return event('fchdir_unknown')
    child = re.match(r'(clone3?|fork|vfork)\(.*\)\s+=\s+(\d+)(?:\s.*)?$', body)
    if child:
        return event('clone', {'child_pid': int(child[2]), 'namespace_changed': 'CLONE_NEW' in body, 'shared_fs': bool(re.search(r'\bCLONE_FS\b', body))})
    if re.match(r'(setns|unshare|pivot_root)\(', body) and re.search(r'=\s+0$', body):
        return event('namespace')
    if body.startswith(('execve(', 'execveat(')):
        executed = re.fullmatch(r'(execve|execveat)\((.*)\)\s+=\s+0', body)
        if not executed:
            if re.search(r'=\s+-1\b', body):
                return event('syscall',_metadata(body,name))
            return event('gap', {'reason': 'exec_unparseable'})
        try:
            values = _arguments(executed[2])
            if executed[1] == 'execveat':
                # dirfd/path may be relative, cannot assert executable identity.
                return event('gap', {'reason': 'execveat_context_unknown'})
            program, argv = ast.literal_eval(values[0]), ast.literal_eval(values[1])
            if not isinstance(program, str) or not isinstance(argv, list) or any(not isinstance(x, str) for x in argv):
                raise ValueError()
            missing = []
            environment = {}
            secrets = []
            try:
                env = ast.literal_eval(values[2])
                if not isinstance(env, list) or any(not isinstance(x, str) for x in env):
                    raise ValueError()
                for item in env:
                    key, separator, value = item.partition('=')
                    if separator and key not in ENV_ALLOWLIST:
                        secrets.append(value)
                    elif separator:
                        environment[key] = value
            except (SyntaxError, ValueError):
                missing.append('environment_unobserved')
            # Discover values first: a credential can occur before its flag or
            # recur in program/allowed env/previously observed cwd and root.
            hide = False
            for value in argv:
                if hide:
                    secrets.append(value)
                assignment = re.search(CREDENTIAL.pattern + r'\s*[:=]\s*(.*)', value, re.I)
                if assignment:
                    secrets.append(assignment[1])
                hide = bool(re.fullmatch(r'--?[\w-]+', value) and CREDENTIAL.search(value))
            for value in [program, *argv, *environment.values()]:
                for user, password in re.findall(r'(?i)https?://([^/@\s]+):([^/@\s]+)@', value):
                    secrets.extend((user, password))
            secrets = tuple(sorted({value for value in secrets if value}, key=len, reverse=True))
            sanitized = []
            hide = False
            for value in argv:
                hidden = hide or bool(CREDENTIAL.search(value) and '=' in value)
                clean = '' if hidden else redact_string(value, secrets)
                if clean != value:
                    missing.append('argv_redacted')
                sanitized.append(clean)
                hide = bool(re.fullmatch(r'--?[\w-]+', value) and CREDENTIAL.search(value))
            if len(encoded(sanitized)) > 4096:
                digest = hashlib.sha256(encoded(sanitized)).hexdigest()
                sanitized = []
                missing.append('argv_truncated')
            else:
                digest = None
            clean_environment = {key: redact_string(value, secrets) for key, value in environment.items()}
            if clean_environment != environment:
                missing.append('environment_redacted')
            environment = clean_environment
            if len(encoded(environment)) > 1024:
                environment = {}
                missing.append('environment_truncated')
            clean_program = redact_string(program, secrets)
            if clean_program != program:
                clean_program = None
                missing.append('program_redacted')
            if clean_program is not None and len(clean_program.encode()) > 1024:
                clean_program = None
                missing.append('program_truncated')
            data = dict(program=clean_program, argv=sanitized, environment=environment)
            if digest:
                data['argv_sha256'] = digest
            result = event('exec', data, set(missing))
            # Private transient input to critical-state scrubbing. It is NOT a
            # dataclass field, so asdict/detail/index never persist these values.
            result._known_secrets = secrets
            return result
        except (ValueError, SyntaxError, IndexError, RecursionError, MemoryError):
            return event('gap', {'reason': 'exec_unparseable'})
    metadata=_metadata(body,name)
    return event('syscall',metadata) if metadata is not None else event('ignored')


@dataclass(frozen=True)
class DetailedRecord:
    source_sequence: int
    input_bytes: int
    sanitized_bytes: int
    payload: bytes


class BoundedFramer:
    """Retain at most one complete 64 KiB line; drain excess without prefixes."""
    def __init__(self, emit, gap):
        self.emit, self.gap = emit, gap
        self.buffer = bytearray()
        self.discarding = False
        self.record_bytes = self.sequence = self.peak_bytes = 0

    def feed(self, chunk):
        # Even caller chunks are consumed in bounded slices; no splitlines copy.
        view = memoryview(chunk)
        for offset in range(0, len(view), READ_SIZE):
            piece = bytes(view[offset:offset + READ_SIZE])
            start = 0
            while start < len(piece):
                end = piece.find(b'\n', start)
                stop = len(piece) if end < 0 else end + 1
                part = piece[start:stop]
                self.record_bytes += len(part)
                if not self.discarding:
                    if len(self.buffer) + len(part) <= MAX_RECORD:
                        self.buffer.extend(part)
                        self.peak_bytes = max(self.peak_bytes, len(self.buffer))
                    else:
                        self.buffer.clear()
                        self.discarding = True
                if end >= 0:
                    self.sequence += 1
                    if self.discarding:
                        self.gap(self.sequence, self.record_bytes, 'oversize_record')
                    else:
                        self.emit(self.sequence, bytes(self.buffer).rstrip(b'\n'), self.record_bytes)
                    self.buffer.clear()
                    self.discarding, self.record_bytes = False, 0
                start = stop

    def finish(self):
        if self.record_bytes:
            self.sequence += 1
            self.gap(self.sequence, self.record_bytes, 'oversize_record' if self.discarding else 'partial_record')
            self.buffer.clear()
            self.record_bytes, self.discarding = 0, False


def _recv_exact(channel, size, deadline=None):
    data = bytearray()
    while len(data) < size:
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout()
            channel.settimeout(remaining)
        part = channel.recv(size - len(data))
        if not part:
            raise EOFError()
        data.extend(part)
    return bytes(data)


def event_fields(event):
    """Fixed Base ProcessEvent fields, for immediate JSON encoding only.

    A worker owns its event; the critical path reads it without mutation. Encode
    before any asynchronous handoff. Private redactions/extra attributes never
    enter this projection. Schema-parity tests fail if Base fields are changed.
    """
    return dict(sequence=event.sequence,pid=event.pid,kind=event.kind,source=event.source,
                observed_time=event.observed_time,start_ticks=event.start_ticks,
                parent_pid=event.parent_pid,data=event.data,missing_context=event.missing_context)


def _parser_worker(channel, parser):
    try:
        channel.sendall(b'R')
        while True:
            size, sequence = struct.unpack('!IQ', _recv_exact(channel, 12))
            if size > MAX_RECORD:
                return
            event = parser(_recv_exact(channel, size), sequence)
            response = encoded(dict(event=event_fields(event), redactions=getattr(event, '_known_secrets', ())))
            if len(response) > MAX_RECORD:
                return
            channel.sendall(struct.pack('!I', len(response)) + response)
    except BaseException:
        # Exceptions can contain credentials. Only a parent-side enum is retained.
        return
    finally:
        channel.close()


def _detail_worker(channel, slots, sink, status, written):
    try:
        while True:
            message = channel.recv(MAX_RECORD + 16)
            slots.release()
            sequence, input_bytes = struct.unpack('!QQ', message[:16])
            payload = message[16:]
            sink.write(DetailedRecord(sequence, input_bytes, len(payload), payload))
            written.value += 1
    except BaseException:
        status.value = 1
    finally:
        channel.close()


def _inherited_fds(owned):
    result=[]
    for name in os.listdir('/proc/self/fd'):
        fd=int(name)
        if fd==owned:continue
        try:
            info=os.fstat(fd)
        except OSError:continue
        result.append((fd,info.st_dev,info.st_ino,info.st_mode))
    return result


def _isolated_worker(function,args,inherited):
    # Only descriptors open BEFORE multiprocessing creates its control/sentinel
    # pipes are closed. Its new control descriptors and shared semaphore survive.
    for fd,device,inode,mode in inherited:
        try:
            info=os.fstat(fd)
            if (info.st_dev,info.st_ino,info.st_mode)==(device,inode,mode):os.close(fd)
        except OSError:pass
    if inherited:
        null=os.open(os.devnull,os.O_RDWR)
        for fd in (0,1,2):os.dup2(null,fd)
        if null>2:os.close(null)
    function(*args)


class TraceSession:
    def __init__(self, request_id, *, detail_sink=None, detail_capacity=16,
                 parser=parse_record, parser_timeout=1., startup_timeout=15.,
                 context_budget=6 * 1024 * 1024, summary_budget=2 * 1024 * 1024,
                 initial_cwd=None, initial_root=None, verified_direct_context=None,
                 worker_policy='spawn',parser_batch=False):
        if worker_policy not in ('spawn','trusted_pre_target'):
            raise ValueError('invalid_worker_policy')
        self.worker_policy=worker_policy
        if type(parser_batch) is not bool:raise ValueError('invalid_parser_batch')
        self.parser_batch=parser_batch
        self.pending=[];self.pending_bytes=0
        if not 1 <= detail_capacity <= 64:
            raise ValueError('detail_capacity must be in [1,64]')
        if not 0 < parser_timeout <= 15 or not 0 < startup_timeout <= 60:
            raise ValueError('parser time bounds outside permitted range')
        self.state = ContextStore(request_id, context_budget=context_budget, summary_budget=summary_budget,
                                  initial_cwd=initial_cwd, initial_root=initial_root,
                                  verified_direct_context=verified_direct_context)
        self.parser, self.parser_timeout, self.startup_timeout = parser, parser_timeout, startup_timeout
        self.detail_sink, self.detail_capacity = detail_sink, detail_capacity
        self.stats = dict(records=0, input_bytes=0, sanitized_bytes=0, gap_records=0, gap_bytes=0,
                          oversize_records=0, partial_records=0, framer_peak_bytes=0,
                          detail_offered_records=0, detail_dropped_records=0, detail_dropped_input_bytes=0,
                          detail_dropped_sanitized_bytes=0, detail_queue_peak=0,
                          detail_status='disabled', parser_status='not_started', observation_complete=True)
        self.stats.update(parser_batches=0,parser_batch_peak_records=0,parser_batch_peak_bytes=0,
                          parser_single_requests=0,parser_protocol='bounded-batch-v1' if parser_batch else 'single-record-v1',
                          enosys_records=0,enosys_calls=[],enosys_call_names_truncated=False)
        self.framer = BoundedFramer(self._queue_record if parser_batch else self._record,
                                   self._queued_gap if parser_batch else self._gap)
        self.context = mp.get_context('spawn')
        self.parser_process = self.detail_process = self.channel = self.detail_channel = None
        self.reader = None
        self.stop = threading.Event()
        self.started = self.finished = self.closed = False
        self.stats_lock = threading.RLock()

    def prepare(self):
        if self.started:
            return
        if self.closed:
            raise RuntimeError('session closed')
        self.started = True
        method='spawn'
        if (self.worker_policy=='trusted_pre_target' and os.name=='posix'
                and threading.current_thread() is threading.main_thread() and threading.active_count()==1):
            method='fork'
        self.context=mp.get_context(method)
        self.stats.update(worker_policy=self.worker_policy,worker_method=method)
        parent, child = socket.socketpair()
        parent.settimeout(self.startup_timeout)
        self.channel = parent
        inherited=_inherited_fds(child.fileno()) if method=='fork' else []
        self.parser_process = self.context.Process(target=_isolated_worker,
            args=(_parser_worker,(child,self.parser),inherited),daemon=True)
        try:
            self.parser_process.start()
            child.close()
            if parent.recv(1) != b'R':
                raise EOFError()
            parent.settimeout(self.parser_timeout)
            self.stats['parser_status'] = 'ready'
        except (OSError, EOFError, ValueError, RuntimeError, TypeError, AttributeError):
            child.close()
            self._parser_failed('startup_failed')
        if self.detail_sink is not None:
            receiver = None
            self.detail_error = self.context.Value('b', 0, lock=False)
            self.detail_written = self.context.Value('Q', 0, lock=False)
            try:
                # Datagram packets are atomic and nonblocking. No Queue feeder
                # thread can survive a blocked/crashed sink. The semaphore caps
                # queued record count; the kernel may impose a smaller byte cap.
                sender, receiver = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
                sender.setblocking(False)
                self.detail_channel = sender
                self.detail_slots = self.context.BoundedSemaphore(self.detail_capacity)
                inherited=_inherited_fds(receiver.fileno()) if method=='fork' else []
                self.detail_process = self.context.Process(target=_isolated_worker,
                    args=(_detail_worker,(receiver,self.detail_slots,self.detail_sink,self.detail_error,self.detail_written),inherited),daemon=True)
                self.detail_process.start()
                receiver.close()
                self.stats['detail_status'] = 'running'
            except (OSError, ValueError, RuntimeError, TypeError, AttributeError):
                if receiver is not None:
                    receiver.close()
                if self.detail_channel is not None:
                    self.detail_channel.close()
                    self.detail_channel = None
                self.stats['detail_status'] = 'startup_failed'

    @staticmethod
    def _terminate(process):
        if process is None or process.pid is None:
            return
        if process.is_alive():
            process.terminate()
        process.join(.2)
        if process.is_alive():
            process.kill()
            process.join(.2)

    def _parser_failed(self, status):
        self.stats['parser_status'] = status
        self.stats['observation_complete'] = False
        self.state.mark_gap('critical_parser_unavailable')
        if self.channel is not None:
            self.channel.close()
            self.channel = None
        self._terminate(self.parser_process)

    def _gap(self, sequence, input_bytes, reason):
        self.stats['records'] += 1
        self.stats['input_bytes'] += input_bytes
        self.stats['gap_records'] += 1
        self.stats['gap_bytes'] += input_bytes
        if reason == 'oversize_record':
            self.stats['oversize_records'] += 1
        if reason == 'partial_record':
            self.stats['partial_records'] += 1
        self.stats['observation_complete'] = False
        record_process_event(ProcessEvent(sequence, None, 'gap', data={'reason': reason}), self.state)

    def _record(self, sequence, raw, input_bytes):
        if self.channel is None:
            self._gap(sequence, input_bytes, 'critical_parser_unavailable')
            return
        try:
            self.stats['parser_single_requests']+=1
            deadline = time.monotonic() + self.parser_timeout
            self.channel.settimeout(self.parser_timeout)
            self.channel.sendall(struct.pack('!IQ', len(raw), sequence) + raw)
            event=self._receive_event(sequence,deadline)
        except socket.timeout:
            self._parser_failed('timeout')
            self._gap(sequence, input_bytes, 'critical_parser_unavailable')
            return
        except (OSError, EOFError, ValueError, TypeError, KeyError):
            self._parser_failed('failed')
            self._gap(sequence, input_bytes, 'critical_parser_unavailable')
            return
        self._accept_event(event,input_bytes)

    def _receive_event(self,sequence,deadline):
        size,=struct.unpack('!I',_recv_exact(self.channel,4,deadline))
        if size>MAX_RECORD:raise ValueError()
        response=json.loads(_recv_exact(self.channel,size,deadline))
        event=ProcessEvent(**response['event'])
        event._known_secrets=tuple(response.get('redactions',()))
        if event.sequence!=sequence:raise ValueError()
        return event

    def _queue_record(self,sequence,raw,input_bytes):
        size=len(raw)+12
        if size>MAX_RECORD:
            self._flush_batch()
            self._record(sequence,raw,input_bytes)
            return
        if len(self.pending)==32 or self.pending_bytes+size>MAX_RECORD:self._flush_batch()
        self.pending.append((sequence,raw,input_bytes));self.pending_bytes+=size

    def _queued_gap(self,sequence,input_bytes,reason):
        self._flush_batch()
        self._gap(sequence,input_bytes,reason)

    def _flush_batch(self):
        if not self.pending:return
        pending=self.pending;wire_bytes=self.pending_bytes
        self.pending=[];self.pending_bytes=0
        accepted=0
        if self.channel is not None:
            try:
                self.stats['parser_batches']+=1
                self.stats['parser_batch_peak_records']=max(self.stats['parser_batch_peak_records'],len(pending))
                self.stats['parser_batch_peak_bytes']=max(self.stats['parser_batch_peak_bytes'],wire_bytes)
                deadline=time.monotonic()+self.parser_timeout
                self.channel.settimeout(self.parser_timeout)
                # The old worker's record framing remains unchanged. A bounded
                # request concatenates <=32 frames; responses arrive incrementally.
                self.channel.sendall(b''.join(struct.pack('!IQ',len(raw),seq)+raw for seq,raw,_ in pending))
                for sequence,raw,input_bytes in pending:
                    event=self._receive_event(sequence,deadline)
                    self._accept_event(event,input_bytes);accepted+=1
            except socket.timeout:self._parser_failed('timeout')
            except (OSError,EOFError,ValueError,TypeError,KeyError):self._parser_failed('failed')
        for sequence,raw,input_bytes in pending[accepted:]:
            self._gap(sequence,input_bytes,'critical_parser_unavailable')

    def _accept_event(self,event,input_bytes):
        sequence=event.sequence
        self.stats['records'] += 1
        self.stats['input_bytes'] += input_bytes
        if event.kind == 'gap':
            self.stats['gap_records'] += 1
            self.stats['gap_bytes'] += input_bytes
            self.stats['observation_complete'] = False
        # This happens BEFORE any optional, lossy detailed record offer.
        record_process_event(event, self.state)
        if event.data.get('errno')=='ENOSYS':
            self.stats['enosys_records']+=1
            name=event.data.get('name') or 'unknown_syscall'
            names=self.stats['enosys_calls']
            if name not in names:
                if len(names)<32:names.append(name)
                else:self.stats['enosys_call_names_truncated']=True
        payload = encoded(event_fields(event))
        record = DetailedRecord(sequence, input_bytes, len(payload), payload)
        self.stats['sanitized_bytes'] += len(payload)
        self.stats['detail_offered_records'] += 1
        if not self.detail_offer(record):
            self.stats['detail_dropped_records'] += 1
            self.stats['detail_dropped_input_bytes'] += input_bytes
            self.stats['detail_dropped_sanitized_bytes'] += len(payload)

    def detail_offer(self, record):
        """T3 seam: bounded nonblocking offer AFTER critical update.

        T3 supplies a sink.write(DetailedRecord) object; it executes only in the
        disposable detail process and never receives an original raw line.
        At most capacity queued packets plus one in-flight sink record exist.
        """
        if self.detail_process is not None and self.detail_process.pid is not None and self.detail_process.exitcode is not None:
            self.stats['detail_status'] = 'write_error' if self.detail_error.value else 'worker_exited'
            return False
        if self.detail_channel is None or self.detail_error.value:
            if self.detail_channel is not None:
                self.stats['detail_status'] = 'write_error'
            return False
        if len(record.payload) > MAX_RECORD or not self.detail_slots.acquire(False):
            self.stats['detail_status'] = 'dropping'
            return False
        try:
            packet = struct.pack('!QQ', record.source_sequence, record.input_bytes) + record.payload
            self.detail_channel.send(packet)
            self.stats['detail_queue_peak'] = max(self.stats['detail_queue_peak'],
                self.detail_capacity - self.detail_slots.get_value())
            return True
        except BlockingIOError:
            self.detail_slots.release()
            self.stats['detail_status'] = 'dropping'
            return False
        except (OSError, ValueError):
            self.detail_slots.release()
            self.stats['detail_status'] = 'write_error'
            return False

    def consume_chunks(self, chunks):
        if self.finished or self.reader is not None:
            raise RuntimeError('source already attached or finished')
        self.prepare()
        try:
            for chunk in chunks:
                if self.stop.is_set():
                    self.state.mark_gap('capture_cancelled')
                    break
                self.framer.feed(chunk)
                self._flush_batch()
        finally:
            self._flush_batch()
            self.framer.finish()
            self.stats['framer_peak_bytes'] = self.framer.peak_bytes
            self.finished = True

    def start(self, read_fd):
        """Take ownership of one Linux read FD. Caller controls independent writer.

        T5 must prepare before launch, pass only the trace writer FD explicitly
        (pass_fds), and pin strace binary/options and /proc/self/fd/<writer> output.
        Candidate basic options: -D -f --seccomp-bpf -qq -s 4096 -v
        -e trace=execve,execveat,clone,clone3,fork,vfork,chdir,chroot,fchdir,
        setns,unshare,pivot_root,exit,exit_group. No --kill-on-exit or fallback.
        These options/identity/observer lifetime need T5 native validation; this
        module launches ONLY its parser/detail workers, never a formal target.
        """
        if os.name != 'posix':
            raise RuntimeError('native FD reader requires Linux')
        if self.reader is not None or self.finished:
            raise RuntimeError('source already attached or finished')
        self.prepare()
        self.reader = threading.Thread(target=self._read, args=(read_fd,), name='bounded-trace-reader', daemon=True)
        self.reader.start()

    def _read(self, read_fd):
        try:
            while not self.stop.is_set():
                ready, _, _ = select.select([read_fd], [], [], .05)
                if not ready:
                    continue
                chunk = os.read(read_fd, READ_SIZE)
                if not chunk:
                    break
                self.framer.feed(chunk)
                self._flush_batch()
            if self.stop.is_set():
                self.state.mark_gap('capture_cancelled')
                self.stats['observation_complete'] = False
        except (OSError, ValueError):
            self.state.mark_gap('source_read_error')
            self.stats['observation_complete'] = False
        finally:
            os.close(read_fd)
            self._flush_batch()
            self.framer.finish()
            self.stats['framer_peak_bytes'] = self.framer.peak_bytes
            self.finished = True

    @property
    def reader_alive(self):
        return self.reader is not None and self.reader.is_alive()

    def wait(self, timeout):
        if self.reader is not None:
            self.reader.join(timeout)
        return self.finished

    def snapshot(self):
        result = self.state.snapshot()
        capture = dict(self.stats)
        capture['framer_peak_bytes'] = self.framer.peak_bytes
        if self.detail_process is not None and self.detail_error.value:
            capture['detail_status'] = 'write_error'
        elif self.detail_process is not None and self.detail_process.pid is not None and self.detail_process.exitcode is not None:
            capture['detail_status'] = 'worker_exited'
        written = self.detail_written.value if hasattr(self, 'detail_written') else 0
        capture['detail_written_records'] = written
        capture['detail_unconfirmed_records'] = capture['detail_offered_records'] - capture['detail_dropped_records'] - written
        result['capture'] = capture
        return result

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.stop.set()
        if self.reader is not None:
            self.reader.join(self.parser_timeout + 1.)
        if self.channel is not None:
            self.channel.close()
            self.channel = None
        self._terminate(self.parser_process)
        self._terminate(self.detail_process)
        if self.detail_channel is not None:
            self.detail_channel.close()
            self.detail_channel = None
