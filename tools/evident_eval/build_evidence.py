"""Bounded direct-wait transport. Trusted-host integrity, not privileged isolation."""
from dataclasses import dataclass, replace
from collections import deque
import hashlib
import fcntl
import ctypes
import json
import math
import os
from pathlib import Path
import select
import signal
import shutil
import socket
import stat
import struct
import subprocess
import sys
import time
import uuid
from typing import Callable, TypedDict

_PERSISTENCE_TIMEOUT = None

MAX_FRAME = 32768
MAX_CHANNEL_MESSAGES = 8
MAX_HOST_SUMMARY = 24 * 1024
MAX_CLAIM = 4 * 1024
MAX_BLOCK_MARKER = 4 * 1024
MAX_RAW_RECORDS = 8
MAX_CRITICAL_BYTES = (MAX_RAW_RECORDS + 3) * MAX_FRAME  # receipt, spawn, one atomic temporary
RULE_VERSION = 'direct-wait-v6'
RULE_HASH = hashlib.sha256(b'direct-wait-v6:bind-pid-ticks-parent-session-task-leader-kernel-stat;seq1-start-seq2-wait;validate-before-mutate;equal-facts-idempotent;irreversible-conflict-marker;bounded-critical-raw-store;control-separate;cancel-stage-consistent;no-carrier-priority;entry-pinned-lease-inotify-full-resolution-chain-fixed-execution-inode;independent-deadline-disconnect;measured-wait-excludes-ack').hexdigest()
IDENTITY_FIELDS = {'schema_version', 'case_id', 'build_request_id', 'round', 'origin', 'candidate_hash', 'environment_id', 'image_digest', 'entry_path', 'entry_sha256'}
PROCESS_FIELDS = ('supervisor_pid', 'supervisor_start_ticks', 'target_pid', 'target_start_ticks')
CancelToken = Callable[[], bool]
BuildIdentity = dict
TargetOutcome = dict


class ChannelCancelled(TimeoutError):
    """Cancellation was observed at a transport boundary, distinct from timeout."""


def _requested_control(deadline, requested=False):
    if type(deadline) in (int,float) and math.isfinite(deadline) and time.monotonic()>=deadline:
        return 'timeout'
    return 'cancelled' if requested else 'none'

class EvidenceGap(TypedDict):
    code: str
    missing_fields: list
    evidence_refs: list

class WriteReceipt(TypedDict):
    persisted: bool
    path: str
    error: str | None

@dataclass(frozen=True)
class TargetSpec:
    identity: dict
    argv: tuple
    cwd: str
    env: dict
    deadline: float
    stdin: int | None = None
    stdout: int | None = None
    stderr: int | None = None
    progress_fd: int | None = None
    persistence_timeout: float | None = None
    observer_argv: tuple = ()
    observer_fd: int | None = None
    observer_mode: str = 'basic'


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()

def _digest(value):
    return hashlib.sha256(_json(value)).hexdigest()

def gap(code, *refs):
    return {'code': code, 'missing_fields': ['trusted_terminal'], 'evidence_refs': list(refs)}

def validate_identity(value):
    if not isinstance(value, dict) or not IDENTITY_FIELDS <= value.keys():
        raise ValueError('identity_missing')
    for key in IDENTITY_FIELDS:
        item = value[key]
        if key in ('schema_version', 'round'):
            if type(item) is not int or item < 1:
                raise ValueError('identity_integer')
        elif not isinstance(item, str) or not item:
            raise ValueError('identity_string')
    if value['schema_version'] != 1:
        raise ValueError('unknown_schema')
    if len(_json(value)) > 2048:
        raise ValueError('identity_budget')


def process_identity(pid):
    """Read the exact kernel task-leader identity, including for QEMU guests.

    QEMU may synthesize a different starttime for its own numeric /proc/PID/stat.
    The task-leader path is shared by self and parent observers; never fall back
    to a self view or tolerate a tick difference at any binding boundary.
    """
    if type(pid) is not int or pid < 1:
        raise ValueError('process_pid')
    with Path('/proc', str(pid), 'task', str(pid), 'stat').open('rb') as stream:
        raw = stream.read(4097)
    if len(raw) > 4096 or not raw.endswith(b'\n'):
        raise ValueError('process_stat_size_or_truncated')
    prefix = str(pid).encode('ascii') + b' ('
    parts = raw.rsplit(b') ', 1)
    if not raw.startswith(prefix) or len(parts) != 2 or len(parts[0]) < len(prefix):
        raise ValueError('process_stat_pid_or_comm')
    # Require the complete Linux record through field 52, not just starttime.
    # comm can contain spaces, parentheses, newlines and non-UTF8 bytes.
    fields = parts[1][:-1].split(b' ')
    if (len(fields) < 50 or len(fields[0]) != 1 or fields[0] not in b'RSDZTtXxKWPI' or
            any(not (item[1:] if item.startswith(b'-') else item).isdigit() for item in fields[1:])):
        raise ValueError('process_stat_fields')
    if any(int(fields[index]) < 0 for index in (1, 2, 3, 19)):
        raise ValueError('process_stat_identity')
    return {'pid': pid, 'start_ticks': int(fields[19]), 'ppid': int(fields[1]),
            'pgrp': int(fields[2]), 'session':int(fields[3]), 'state': fields[0].decode('ascii')}


class EntryGuard:
    """Pin the entry inode; observe invalidation through actual launch and wait.

    argv is never rewritten. Direct ELF/shebang execution maps argv[0]; explicit
    Python or sh/bash/dash script execution maps the first supported script arg.
    Linux filesystem notifications watch pinned objects plus every path component,
    so write aliases, rename/ABA, lost watches and overflow invalidate proof.
    Remote/DrvFS filesystems are rejected: their host-side writes lack this proof.
    """
    FILE_MASK = 0x2 | 0x4 | 0x8 | 0x400 | 0x800 | 0x2000
    DIRECTORY_MASK = 0x4 | 0x40 | 0x80 | 0x100 | 0x200 | 0x400 | 0x800 | 0x2000

    def __init__(self, identity, argv, cwd):
        self.fds = []
        self.notify = None
        self.watches = {}
        self.paths = {}
        self.resolution_traces = {}
        self.snapshots = []
        self.invalid = None
        self.previous_sigio = None
        self.mount_identity = None
        self.proof = {'method':'pinned-inode-inotify-v1','status':'invalidated','reason':'initializing'}
        try:
            entry = Path(identity['entry_path'])
            launcher = Path(argv[0]) if '/' in argv[0] else Path(shutil.which(argv[0]) or '')
            if not launcher.is_absolute():launcher = Path(cwd) / launcher
            launcher = launcher.absolute()
            if not entry.is_absolute():raise ValueError('entry_not_absolute')
            execution_paths = [entry,launcher]
            self.mount_paths = (entry,launcher)
            self.mount_identity = self._mount_observation()
            if os.path.samefile(entry, launcher):
                execution_entry = launcher
                prefix = entry.read_bytes()[:4]
                mapping = 'direct_elf' if prefix == b'\x7fELF' else 'direct_shebang' if prefix.startswith(b'#!') else None
                if mapping is None:raise ValueError('unsupported_direct_entry')
            else:
                executable = launcher.resolve().name
                args = list(argv[1:])
                if executable.startswith('python'):
                    options = {'-B','-u','-s','-S','-E','-I','-O','-OO','-q','--'}
                elif executable in ('bash','sh','dash'):
                    options = {'--','--noprofile','--norc'}
                    options.update(arg for arg in args if arg.startswith('-') and len(arg)>1 and set(arg[1:]) <= set('euxvfnE'))
                else:raise ValueError('unsupported_entry_interpreter')
                while args and args[0] in options:args.pop(0)
                if not args or args[0].startswith('-'):raise ValueError('entry_argv_unmapped')
                script = Path(args[0])
                if not script.is_absolute():script = Path(cwd) / script
                if not os.path.samefile(entry, script):raise ValueError('entry_argv_unmapped')
                execution_entry = script.absolute()
                execution_paths.append(execution_entry)
                mapping = 'interpreter_script'
            self.mount_paths = tuple(execution_paths)
            self.previous_sigio = signal.getsignal(signal.SIGIO)
            signal.signal(signal.SIGIO,self._lease_broken)
            libc = ctypes.CDLL(None, use_errno=True)
            self.libc = libc
            libc.inotify_init1.argtypes = [ctypes.c_int]
            libc.inotify_init1.restype = ctypes.c_int
            libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
            libc.inotify_add_watch.restype = ctypes.c_int
            self.notify = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            if self.notify < 0:raise OSError(ctypes.get_errno(), 'inotify_init1')
            observed_fds = {path:self._observe(path) for path in dict.fromkeys(execution_paths)}
            self.mount_identity = self._mount_observation()
            fd = observed_fds[entry]
            observed = os.fstat(fd)
            execution_observed = os.fstat(observed_fds[execution_entry])
            # Early samefile checks parse the invocation; only these pinned FDs
            # establish that its execution role still denotes the declared entry.
            if (observed.st_dev,observed.st_ino) != (execution_observed.st_dev,execution_observed.st_ino):
                raise ValueError('entry_execution_mapping_changed')
            with os.fdopen(os.dup(fd), 'rb') as stream:digest = hashlib.sha256(stream.read()).hexdigest()
            if digest != identity['entry_sha256']:raise ValueError('entry_identity_mismatch_at_launch')
            self.proof = {'method':'pinned-inode-inotify-v1','status':'valid','mapping':mapping,
                          'dev':observed.st_dev,'ino':observed.st_ino,'sha256':digest,'reason':None}
            self.check()
            if self.invalid:raise ValueError(self.invalid)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _snapshot(path):
        item = os.lstat(path)
        return (item.st_dev,item.st_ino,item.st_mode,item.st_size,item.st_mtime_ns,item.st_ctime_ns,
                os.readlink(path) if stat.S_ISLNK(item.st_mode) else None)

    @classmethod
    def _resolution_trace(cls,path):
        """Observe every symlink hop, including intermediate relative/absolute jumps.

        Explicit limits mirror Linux's 40-link bound and cap path components.
        Magic descriptor paths depend on the child's descriptor table and are
        unsupported because no entry/result descriptors are inherited by it.
        """
        pending = deque(path.parts[1:])
        current = Path('/')
        records = []
        links = steps = 0
        while pending:
            part = pending.popleft()
            if part in ('','.'):continue
            if part=='..':
                current = current.parent
                continue
            steps += 1
            if steps>256:raise ValueError('entry_resolution_component_limit')
            component = current / part
            if str(component).startswith(('/proc/','/dev/fd/')):
                raise ValueError('entry_magic_link_unsupported')
            snapshot = cls._snapshot(component)
            observed = snapshot[:3] if stat.S_ISDIR(snapshot[2]) else snapshot
            records.append((str(component),observed))
            if stat.S_ISLNK(snapshot[2]):
                links += 1
                if links>40:raise ValueError('entry_resolution_link_limit')
                target = Path(snapshot[6])
                if target.is_absolute():
                    current = Path('/')
                    parts = target.parts[1:]
                else:parts = target.parts
                pending.extendleft(reversed(parts))
            else:current = component
        return tuple(records)

    def _lease_broken(self,signum,frame):
        self.invalid = 'entry_lease_broken'
        # Release promptly: invalidation must not stall an authorized writer.
        for fd in self.fds:
            try:fcntl.fcntl(fd,fcntl.F_SETLEASE,fcntl.F_UNLCK)
            except OSError:pass

    def _mount_observation(self):
        paths = {Path('/')}
        for original in self.mount_paths:
            for path in (original,original.resolve()):
                paths.add(path)
                paths.update(path.parents)
        for trace in self.resolution_traces.values():
            paths.update(Path(name) for name,_ in trace)
        records = []
        for line in Path('/proc/self/mountinfo').read_text().splitlines():
            before,after = line.split(' - ',1)
            mount = before.split()[4].replace('\\040',' ').replace('\\134','\\')
            records.append((mount,line))
        covering = set()
        for path in paths:
            value = str(path)
            matched = [(len(mount),line) for mount,line in records
                       if value==mount or value.startswith(mount.rstrip('/')+'/')]
            if not matched:raise ValueError('entry_mount_unobserved')
            covering.add(max(matched)[1])
        root = os.stat('/')
        return (os.stat('/proc/self/ns/mnt').st_ino,root.st_dev,root.st_ino,tuple(sorted(covering)))

    def _watch(self,path,mask,child=None):
        wd = self.libc.inotify_add_watch(self.notify,os.fsencode(path),mask | 0x20000000)
        if wd < 0:raise OSError(ctypes.get_errno(),'inotify_add_watch')
        self.watches.setdefault(wd,set()).add(child)

    def _observe(self,path):
        resolved = str(path.resolve())
        mount_type = None
        longest = -1
        for line in Path('/proc/self/mountinfo').read_text().splitlines():
            before,after = line.split(' - ',1)
            mount = before.split()[4].replace('\\040',' ').replace('\\134','\\')
            if (resolved == mount or resolved.startswith(mount.rstrip('/') + '/')) and len(mount)>longest:
                longest,mount_type = len(mount),after.split()[0]
        if mount_type not in ('ext4','tmpfs','overlay','xfs','btrfs'):
            raise ValueError('entry_observation_filesystem_unsupported')
        fd = os.open(path,os.O_RDONLY | os.O_CLOEXEC)
        self.fds.append(fd)
        item = os.fstat(fd)
        if not stat.S_ISREG(item.st_mode):raise ValueError('entry_not_regular')
        fcntl.fcntl(fd,fcntl.F_SETOWN,os.getpid())
        fcntl.fcntl(fd,fcntl.F_SETLEASE,fcntl.F_RDLCK)
        self.snapshots.append((fd,(item.st_dev,item.st_ino,item.st_size,item.st_mtime_ns,item.st_ctime_ns)))
        self._watch('/proc/self/fd/'+str(fd),self.FILE_MASK)
        trace = self._resolution_trace(path)
        for name,_ in trace:
            component = Path(name)
            self._watch(component.parent,self.DIRECTORY_MASK,component.name)
            self.paths[name] = self._snapshot(component)
        mapped = os.stat(path)
        if (mapped.st_dev,mapped.st_ino) != (item.st_dev,item.st_ino):
            raise ValueError('entry_path_does_not_match_pinned_inode')
        if self._resolution_trace(path) != trace:
            raise ValueError('entry_resolution_changed_during_watch_setup')
        self.resolution_traces[str(path)] = trace
        return fd

    def check(self):
        if self.invalid:return {**self.proof,'status':'invalidated','reason':self.invalid}
        try:
            if self.mount_identity != self._mount_observation():
                raise ValueError('entry_mount_namespace_changed')
            for _ in range(4):
                try:data = os.read(self.notify,65536)
                except BlockingIOError:break
                offset = 0
                while offset<len(data):
                    wd,mask,cookie,size = struct.unpack_from('iIII',data,offset)
                    name = data[offset+16:offset+16+size].split(b'\0',1)[0].decode(errors='replace')
                    offset += 16+size
                    watched = self.watches.get(wd,set())
                    if mask & (0x4000|0x8000|0x400|0x800|0x2000) or None in watched or name in watched:
                        raise ValueError('entry_or_path_changed')
            else:raise ValueError('entry_notification_budget')
            for path,previous in self.paths.items():
                # Directory contents unrelated to the mapped path may change.
                now = self._snapshot(path)
                if stat.S_ISDIR(previous[2]):
                    if now[:3] != previous[:3]:raise ValueError('entry_ancestor_changed')
                elif now != previous:raise ValueError('entry_path_changed')
            for path,previous in self.resolution_traces.items():
                if self._resolution_trace(Path(path)) != previous:
                    raise ValueError('entry_resolution_chain_changed')
            for fd,previous in self.snapshots:
                item = os.fstat(fd)
                if (item.st_dev,item.st_ino,item.st_size,item.st_mtime_ns,item.st_ctime_ns) != previous:
                    raise ValueError('entry_inode_changed')
        except Exception as error:self.invalid = str(error)[:160] or type(error).__name__
        return {**self.proof,'status':'invalidated','reason':self.invalid} if self.invalid else dict(self.proof)

    def close(self):
        if self.notify is not None and self.notify >= 0:
            os.close(self.notify)
            self.notify = None
        for fd in self.fds:os.close(fd)
        self.fds.clear()
        if self.previous_sigio is not None:
            signal.signal(signal.SIGIO,self.previous_sigio)
            self.previous_sigio = None


def validate_outcome(value, expected, binding=None):
    validate_identity(expected)
    if not isinstance(value, dict):
        raise ValueError('outcome_object')
    validate_identity(value.get('identity'))
    if value['identity'] != expected:
        raise ValueError('identity_conflict')
    for key in ('result_known', 'outcome_observed_by_supervisor', 'outcome_received_by_host', 'receipt_persisted'):
        if type(value.get(key)) is not bool:
            raise ValueError('outcome_boolean')
    kind = value.get('publication_kind')
    if kind not in ('started', 'terminal'):
        raise ValueError('publication_kind')
    if type(value.get('sequence')) is not int or value['sequence'] != (1 if kind == 'started' else 2):
        raise ValueError('event_sequence')
    if value.get('launch_state') not in ('not_started', 'started', 'unknown'):
        raise ValueError('launch_state')
    if value.get('terminal_kind') not in ('exit', 'signal', 'unknown'):
        raise ValueError('terminal_kind')
    if value.get('control_state') not in ('none', 'timeout', 'cancelled'):
        raise ValueError('control_state')
    if kind == 'started' and (value['launch_state'] != 'started' or value['result_known']):
        raise ValueError('invalid_started')
    for key in PROCESS_FIELDS[:2]:
        if type(value.get(key)) is not int or value[key] < 1:
            raise ValueError('supervisor_identity')
    if value['launch_state'] == 'started':
        for key in PROCESS_FIELDS[2:]:
            if type(value.get(key)) is not int or value[key] < 1:
                raise ValueError('target_identity')
        start = value.get('target_started_at')
        if type(start) not in (float, int) or not math.isfinite(start) or start < 0:
            raise ValueError('target_started_at')
    elif any(value.get(key) is not None for key in PROCESS_FIELDS[2:]):
        raise ValueError('unstarted_target_identity')
    elif value.get('target_started_at') is not None or value.get('target_ended_at') is not None:
        raise ValueError('unstarted_timestamp')
    if kind == 'started' and value.get('target_ended_at') is not None:
        raise ValueError('started_with_end')
    if value['result_known']:
        if kind != 'terminal' or value['launch_state'] != 'started':
            raise ValueError('known_without_started')
        if not value['outcome_observed_by_supervisor'] or value.get('observed_by') != 'supervisor.waitpid':
            raise ValueError('direct_wait_missing')
        proof = value.get('entry_proof')
        if (not isinstance(proof,dict) or proof.get('status') != 'valid' or
            proof.get('sha256') != expected['entry_sha256'] or proof.get('method') != 'pinned-inode-inotify-v1'):
            raise ValueError('entry_not_verified')
        if (type(proof.get('dev')) is not int or proof['dev'] < 0 or
            type(proof.get('ino')) is not int or proof['ino'] < 1 or
            proof.get('mapping') not in ('direct_elf','direct_shebang','interpreter_script') or
            proof.get('reason') is not None):
            raise ValueError('entry_proof_fields')
        code, sig = value.get('exit_code'), value.get('signal')
        if value['terminal_kind'] == 'exit':
            if type(code) is not int or not 0 <= code <= 255 or sig is not None:
                raise ValueError('exit_code')
        elif value['terminal_kind'] == 'signal':
            if type(sig) is not int or not 1 <= sig < signal.NSIG or code is not None:
                raise ValueError('signal')
        else:
            raise ValueError('known_without_terminal')
        end = value.get('target_ended_at')
        if type(end) not in (float, int) or not math.isfinite(end) or end < start:
            raise ValueError('target_ended_at')
        elapsed = value.get('target_wait_seconds')
        if type(elapsed) not in (float,int) or not math.isfinite(elapsed) or elapsed < 0:
            raise ValueError('target_wait_seconds')
    else:
        if value.get('exit_code') is not None or value.get('signal') is not None or value['terminal_kind'] != 'unknown':
            raise ValueError('unknown_with_exit')
        if value['outcome_observed_by_supervisor']:
            raise ValueError('unknown_observed')
        allowed = ('supervisor.spawn',) if kind == 'started' else ('supervisor.launch_failed', 'supervisor.unobserved')
        if value.get('observed_by') not in allowed:
            raise ValueError('observation_source')
    if binding:
        for key in PROCESS_FIELDS:
            if key in binding and value.get(key) != binding[key]:
                raise ValueError('process_binding_' + key)
        if 'target_started_at' in binding and value.get('target_started_at') != binding['target_started_at']:
            raise ValueError('process_binding_target_started_at')
    if len(_json(value)) > MAX_FRAME:
        raise ValueError('outcome_too_large')
    return value


def _parent_fd(path):
    """Walk without symlinks; keep output directory open across atomic replace."""
    path = Path(path).absolute()
    if '..' in path.parts:
        raise ValueError('unsafe_parent_escape')
    directory = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for component in path.parent.parts[1:]:
            following = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = following
        return directory, path.name
    except BaseException:
        os.close(directory)
        raise


def _read_json(path):
    directory, name = _parent_fd(path)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError('not_regular_file')
            raw = stream.read(MAX_FRAME + 1)
        if len(raw) > MAX_FRAME:
            raise ValueError('outcome_too_large')
        document = json.loads(raw)
        if not isinstance(document, dict) or set(document) != {'payload', 'sha256'}:
            raise ValueError('receipt_envelope')
        if document['sha256'] != _digest(document['payload']):
            raise ValueError('receipt_hash_mismatch')
        return document['payload']
    finally:
        os.close(directory)


def _atomic_bytes(path, data, exclusive=False, limit=MAX_FRAME):
    if _PERSISTENCE_TIMEOUT is not None:
        try:
            from .bounded_persistence import publish
        except ImportError:
            from bounded_persistence import publish
        return publish(_atomic_bytes_inline, (path,data,exclusive,limit,True), _PERSISTENCE_TIMEOUT)
    return _atomic_bytes_inline(path,data,exclusive,limit)


def _atomic_bytes_inline(path, data, exclusive=False, limit=MAX_FRAME, bounded=False):
    if len(data) > limit:
        raise ValueError('outcome_too_large')
    directory, name = _parent_fd(path)
    # A killed writer can leave its temporary behind. Keep one bounded slot;
    # a subsequent attempt refuses it instead of accumulating random files.
    temporary = '.' + name + ('.pending' if bounded else '.tmp-' + uuid.uuid4().hex)
    try:
        try:
            if stat.S_ISLNK(os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode):
                raise ValueError('unsafe_outcome_path')
        except FileNotFoundError:
            pass
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        with os.fdopen(fd, 'wb') as stream:
            view = memoryview(data)
            while view:
                written = stream.write(view)
                if type(written) is not int or not 0 < written <= len(view):
                    raise OSError('outcome_write_no_progress')
                view = view[written:]
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            os.unlink(temporary, dir_fd=directory)
        else:
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass
        os.close(directory)


def _atomic_json(path, payload, exclusive=False, limit=MAX_FRAME):
    _atomic_bytes(path, _json({'payload': payload, 'sha256': _digest(payload)}), exclusive, limit)


class OutcomeEvidenceStore:
    """Critical evidence, explicitly charged: <=8 raw blobs plus receipt/spawn.

    Each file <=32KiB; committed raw storage <=320KiB, including a temporary
    <=352KiB. This is part of the 2MiB critical reserve inside the 8MiB evidence
    budget, never additional outcome quota. Fixed summary/claim/marker <=32KiB.
    """
    def __init__(self, base):
        base = Path(base)
        self.path = base.with_name(base.name + '.evidence')

    def ensure(self):
        directory, name = _parent_fd(self.path)
        try:
            try:os.mkdir(name, 0o700, dir_fd=directory)
            except FileExistsError:pass
            if not stat.S_ISDIR(os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode):
                raise ValueError('unsafe_evidence_directory')
        finally:os.close(directory)

    def put(self, payload, source, reserved=False):
        self.ensure()
        data = _json(payload)
        if len(data) > MAX_FRAME:
            raise ValueError('critical_record_limit')
        digest = hashlib.sha256(data).hexdigest()
        path = self.path / (digest + '.json')
        directory, _ = _parent_fd(path)
        try:
            names = os.listdir(directory)
            blobs = [name for name in names if len(name) == 69 and name.endswith('.json')]
            available = MAX_RAW_RECORDS if reserved else MAX_RAW_RECORDS - 2
            if path.name not in names and len(blobs) >= available:
                raise ValueError('critical_record_budget_exhausted')
            total = 0
            for name in names:
                item = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if name in ('receipt.json','started.json') and not stat.S_ISREG(item.st_mode):
                    continue  # Unavailable carrier must not erase a valid IPC fact.
                if not stat.S_ISREG(item.st_mode) or item.st_size > MAX_FRAME:
                    raise ValueError('unsafe_critical_record')
                total += item.st_size
            if total + (0 if path.name in names else len(data)) > MAX_CRITICAL_BYTES - MAX_FRAME:
                raise ValueError('critical_byte_budget_exhausted')
        finally:os.close(directory)
        try:_atomic_bytes(path, data, exclusive=True)
        except FileExistsError:
            self.load({'blob': path.name, 'sha256': digest, 'bytes': len(data), 'source': source})
        return {'blob': path.name, 'sha256': digest, 'bytes': len(data), 'source': str(source)[:256]}

    def load(self, ref):
        if ref.get('blob') != ref.get('sha256', '') + '.json' or type(ref.get('bytes')) is not int:
            raise ValueError('invalid_critical_reference')
        directory, name = _parent_fd(self.path / ref['blob'])
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
            with os.fdopen(fd, 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):raise ValueError('critical_not_regular')
                data = stream.read(MAX_FRAME + 1)
            if len(data) != ref['bytes'] or len(data) > MAX_FRAME or hashlib.sha256(data).hexdigest() != ref['sha256']:
                raise ValueError('critical_hash_or_size')
            return _source(json.loads(data), ref['source'])
        finally:os.close(directory)

    def recover(self):
        """Bounded recovery also finds raw facts saved before a summary/marker error."""
        try:
            names = sorted(self.path.glob('?'*64+'.json'))
            if len(names)>MAX_RAW_RECORDS:raise ValueError('critical_record_budget_exceeded')
            values = []
            for path in names:
                ref = {'blob':path.name,'sha256':path.stem,'bytes':path.stat().st_size,
                       'source':'critical:'+path.name}
                values.append(self.load(ref))
            return values
        except FileNotFoundError:return []


class OutcomeWriter:
    """Supervisor persistence. Invalid/changed terminal facts cannot replace a receipt."""
    def __init__(self, path):
        self.path = Path(path)
        self.store = OutcomeEvidenceStore(path)
        self.raw_path = self.store.path / 'receipt.json'
        self.started_path = self.store.path / 'started.json'

    def publish(self, kind, payload):
        path = self.raw_path if kind == 'terminal' else self.started_path
        receipt = {'persisted': False, 'path': str(path), 'error': None}
        try:
            if kind not in ('started', 'terminal') or payload.get('publication_kind') != kind:
                raise ValueError('publication_kind')
            validate_outcome(payload, payload.get('identity'))
            self.store.ensure()
            if kind == 'started':
                try:
                    _read_json(self.raw_path)
                except FileNotFoundError:
                    pass
                else:
                    raise ValueError('started_after_terminal')
            try:
                previous = _read_json(path)
            except FileNotFoundError:
                previous = None
            if previous is not None:
                validate_outcome(previous, payload['identity'])
                keys = (*PROCESS_FIELDS, 'terminal_kind', 'exit_code', 'signal', 'result_known', 'launch_state')
                if any(previous.get(key) != payload.get(key) for key in keys):
                    raise ValueError('receipt_already_published')
            else:
                _atomic_json(path, payload, exclusive=True)
            receipt['persisted'] = True
        except Exception as error:
            receipt['error'] = str(error)[:160] or type(error).__name__
        return receipt


def read_target_outcome(path, expected, binding=None):
    try:
        path = Path(path)
        if binding is None:
            claim = _read_json(path.with_name(path.name + '.claim'))
            if claim.get('identity') != expected or claim.get('rule_hash') != RULE_HASH:
                raise ValueError('receipt_claim_conflict')
            binding = claim['binding']
        value = validate_outcome(_read_json(OutcomeWriter(path).raw_path), expected, binding)
        if value['publication_kind'] != 'terminal':
            raise ValueError('receipt_not_terminal')
        if value['result_known'] and not all(key in binding for key in PROCESS_FIELDS):
            raise ValueError('receipt_target_not_bound')
        return value
    except Exception as error:
        return {**gap('outcome_unavailable', str(path)), 'reason': str(error)[:160] or type(error).__name__}


def _blocked(writer, identity):
    marker_path = writer.path.with_name(writer.path.name + '.blocked')
    try:marker = _read_json(marker_path)
    except FileNotFoundError:
        try:marker = _read_json(writer.path.with_name(writer.path.name + '.claim')).get('blocked')
        except FileNotFoundError:return None
    if marker is not None and (marker.get('identity_hash') != _digest(identity) or marker.get('rule_hash') != RULE_HASH):
        raise ValueError('blocking_marker_identity')
    return marker


def _block(writer, state, refs, reason='outcome_conflict'):
    marker = {'identity_hash': _digest(state['identity']), 'rule_hash': RULE_HASH,
              'resolution_status': reason, 'evidence_refs': refs[:MAX_RAW_RECORDS]}
    path = writer.path.with_name(writer.path.name + '.blocked')
    try:
        previous = _blocked(writer, state['identity'])
        if previous is not None:return previous
        _atomic_json(path, marker, exclusive=True, limit=MAX_BLOCK_MARKER)
    except Exception:
        # A failed reserved marker write must not leave an old resolved ledger usable.
        claim_path = writer.path.with_name(writer.path.name + '.claim')
        claim = _read_json(claim_path)
        claim['blocked'] = marker
        _atomic_json(claim_path, claim, limit=MAX_CLAIM)
    return marker


_SUMMARY_FIELDS = ('identity', 'launch_state', 'terminal_kind', 'result_known', 'exit_code', 'signal',
    'control_state', 'outcome_observed_by_supervisor', 'outcome_received_by_host', 'receipt_persisted',
    'resolution_status', 'rule_version', 'rule_hash', 'code', 'difference_fields', 'target_pid',
    'target_start_ticks', 'supervisor_pid', 'supervisor_start_ticks', 'target_started_at', 'target_ended_at',
    'target_wait_seconds', 'target_wait_started_at', 'terminal_received_at', 'started_received_at',
    'publication_kind', 'sequence', 'observed_by', 'supervision_stop_reason', 'entry_proof')


def _persist_host(writer, state):
    refs = []
    failure = None
    for evidence in state.get('evidence', []):
        try:refs.append(writer.store.put(evidence['payload'], evidence['source'],
                      reserved=state.get('resolution_status')=='outcome_conflict'))
        except Exception as error:
            failure = error
            refs.append({'sha256': evidence['sha256'], 'source': str(evidence['source'])[:256],
                         'blob': evidence['sha256'] + '.json', 'bytes': len(_json(evidence['payload']))})
    if state.get('resolution_status') == 'outcome_conflict':
        _block(writer, state, refs)
    if failure is not None:
        state['gaps'].append(gap('critical_persistence:' + str(failure)[:120]))
    compact = {key:state[key] for key in _SUMMARY_FIELDS if key in state}
    compact['evidence_refs'] = refs[:MAX_RAW_RECORDS]
    compact['gaps'] = state.get('gaps', [])[-8:]
    compact['rejected'] = state.get('rejected', [])[-8:]
    if 'started_event' in state:
        compact['started_ref'] = writer.store.put(state['started_event'], 'started:host')
    _atomic_json(writer.path, compact, limit=MAX_HOST_SUMMARY)


def _load_host(writer):
    state = _read_json(writer.path)
    state['evidence'] = []
    state.setdefault('gaps', [])
    for ref in state.get('evidence_refs', []):
        try:state['evidence'].append(writer.store.load(ref))
        except Exception as error:state['gaps'].append(gap('critical_read:' + str(error)[:120], ref.get('blob')))
    if 'started_ref' in state:
        state['started_event'] = writer.store.load(state['started_ref'])['payload']
    return state


def read_target_started(path, expected):
    """Read the host-validated spawn event while run_target owns the live request.

    The supervisor's .spawn file alone is not proof of host receipt. The host
    ledger is written after /proc PID/start/parent validation, before started ACK.
    """
    path = Path(path)
    try:
        claim = _read_json(path.with_name(path.name + '.claim'))
        state = _load_host(OutcomeWriter(path))
        validate_identity(expected)
        if claim.get('identity') != expected or state.get('identity') != expected or claim.get('rule_hash') != RULE_HASH:
            raise ValueError('started_identity_or_rule_conflict')
        if claim.get('launch_state') != 'started' or state.get('launch_state') != 'started':
            raise ValueError('started_not_received')
        started = state['started_event']
        validate_outcome(started, expected, claim['binding'])
        if started['publication_kind'] != 'started':
            raise ValueError('started_event_kind')
        return {**started, 'started_received_at': state['started_received_at']}
    except Exception as error:
        return {**gap('started_unavailable', str(path)), 'reason': str(error)[:160] or type(error).__name__}


def _source(payload, source):
    return {'payload': payload, 'source': source, 'sha256': _digest(payload)}


def resolve_outcomes(values, expected, binding=None):
    valid, rejected = [], []
    for item in values:
        source = item if isinstance(item, dict) and 'payload' in item else _source(item, 'provided')
        fact = source['payload']
        try:
            validate_outcome(fact, expected, binding)
            if source.get('sha256') != _digest(fact):
                raise ValueError('source_hash_mismatch')
        except (ValueError, TypeError, AttributeError) as error:
            rejected.append({'source': source.get('source'), 'sha256': source.get('sha256'), 'reason': str(error)})
            continue
        if fact['result_known']:
            if not any(x['sha256'] == source['sha256'] and x['source'] == source['source'] for x in valid):
                valid.append(source)
    common = {'evidence': valid, 'rejected': rejected, 'rule_version': RULE_VERSION, 'rule_hash': RULE_HASH}
    if not valid:
        return {**common, 'resolution_status': 'unknown', 'result_known': False, 'exit_code': None, 'signal': None, 'code': 'target_exit_unobserved'}
    facts = {(x['payload']['terminal_kind'], x['payload']['exit_code'], x['payload']['signal']) for x in valid}
    if len(facts) > 1:
        return {**common, 'resolution_status': 'outcome_conflict', 'result_known': False, 'exit_code': None, 'signal': None, 'difference_fields': ['terminal_kind', 'exit_code', 'signal']}
    return {**valid[0]['payload'], **common, 'resolution_status': 'resolved'}


def reconcile_build_result(original, target, *, tracer_error=None, original_target_proven=False):
    if target.get('resolution_status') == 'outcome_conflict':
        return replace(original, exit_code=None, infrastructure_error='outcome_conflict')
    if target.get('control_state') == 'cancelled':
        code = None
        if target.get('result_known'):
            code = target['exit_code'] if target['terminal_kind'] == 'exit' else -target['signal']
        return replace(original, exit_code=code, infrastructure_error='target_cancelled', timed_out=False)
    if not target.get('result_known'):
        if original_target_proven:
            return original
        return replace(original, exit_code=None, infrastructure_error='target_exit_unobserved', timed_out=target.get('control_state') == 'timeout')
    code = target['exit_code'] if target['terminal_kind'] == 'exit' else -target['signal']
    error = original.infrastructure_error
    if tracer_error is not None and error == tracer_error:
        error = None
    return replace(original, exit_code=code, infrastructure_error=error, timed_out=target.get('control_state') == 'timeout')


class OutcomeChannel:
    """Length-delimited local socket; every send, receive and ACK has a deadline."""
    def __init__(self, sock):
        self.socket = sock
        self.socket.setblocking(False)
        self.buffer = bytearray()

    def close(self):
        self.socket.close()

    def send(self, value, deadline, cancel=lambda: False):
        raw = _json(value)
        if not 0 < len(raw) <= MAX_FRAME:
            raise ValueError('outcome_frame_limit')
        data = memoryview(struct.pack('!I', len(raw)) + raw)
        while data:
            if cancel():raise ChannelCancelled('channel_send_cancelled')
            if time.monotonic() >= deadline:
                raise TimeoutError('channel_send_deadline')
            if select.select([], [self.socket], [], min(.02, max(0, deadline-time.monotonic())))[1]:
                count = self.socket.send(data)
                if not count:
                    raise EOFError('channel_send_closed')
                data = data[count:]

    def poll(self, timeout=.02):
        if len(self.buffer) >= 4:
            size = struct.unpack('!I', self.buffer[:4])[0]
            if not 0 < size <= MAX_FRAME:
                raise ValueError('outcome_frame_limit')
            if len(self.buffer) >= size + 4:
                raw = bytes(self.buffer[4:size+4])
                del self.buffer[:size+4]
                return json.loads(raw)
        if not select.select([self.socket], [], [], timeout)[0]:
            return None
        chunk = self.socket.recv(4096)
        if not chunk:
            raise EOFError('channel_half_frame' if self.buffer else 'channel_closed')
        self.buffer.extend(chunk)
        return self.poll(0)

    def receive(self, deadline, cancel=lambda: False):
        while time.monotonic() < deadline:
            if cancel():raise ChannelCancelled('channel_receive_cancelled')
            value = self.poll(min(.02, max(0, deadline-time.monotonic())))
            if value is not None:
                return value
        raise TimeoutError('channel_receive_deadline')


def signal_bound_group(pid, start_ticks, group, session, signum):
    """Reject reused leaders; orphan groups must still belong to the saved session.

    Host keeps the supervisor session leader unreaped until cleanup. A bounded
    procfs scan is needed only after the target leader has exited; uncertainty
    returns a gap rather than signalling an unrelated group.
    """
    try:
        leader = process_identity(pid)
    except FileNotFoundError:
        leader = None
    if leader is not None:
        if (leader['start_ticks'] != start_ticks or leader['pgrp'] != group or leader['session'] != session):
            return 'cleanup_process_binding_changed'
    else:
        found = False
        deadline = time.monotonic()+.1
        with os.scandir('/proc') as entries:
            for index,entry in enumerate(entries):
                if index >= 4096 or time.monotonic() >= deadline:return 'cleanup_group_observation_limit'
                if not entry.name.isdigit():continue
                try:member = process_identity(int(entry.name))
                except (OSError,ValueError):continue
                if member['pgrp'] == group:
                    if member['session'] != session or member['start_ticks'] < start_ticks:
                        return 'cleanup_group_binding_changed'
                    found = True
        if not found:return None
    try:os.killpg(group,signum)
    except ProcessLookupError:pass
    return None


def cleanup_process_group(process, grace=.2, binding=None):
    """Escalate the saved group even when its original parent has already exited."""
    errors = []
    if binding is None:
        if process.returncode is not None:return errors
        try:
            item = process_identity(process.pid)
            binding = {'supervisor_pid':process.pid,'supervisor_start_ticks':item['start_ticks'],
                       'supervisor_process_group':item['pgrp'],'supervisor_session':item['session']}
        except FileNotFoundError:return errors
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for prefix in ('target','supervisor'):
            if not binding.get(prefix+'_pid'):continue
            try:
                error = signal_bound_group(binding[prefix+'_pid'],binding[prefix+'_start_ticks'],
                    binding.get(prefix+'_process_group',binding[prefix+'_pid']),
                    binding.get(prefix+'_session',binding['supervisor_pid']),sig)
                if error:errors.append(error)
            except OSError as error:errors.append(type(error).__name__)
        if sig == signal.SIGTERM:
            limit = time.monotonic() + grace
            while time.monotonic() < limit:
                time.sleep(.01)
    try:
        process.wait(timeout=.5)
    except subprocess.TimeoutExpired:
        errors.append('supervisor_reap_timeout')
    return errors


def _unknown(identity, launch='unknown', control='none'):
    return {'identity': identity, 'launch_state': launch, 'terminal_kind': 'unknown', 'result_known': False, 'exit_code': None, 'signal': None, 'control_state': control, 'outcome_observed_by_supervisor': False, 'outcome_received_by_host': False, 'receipt_persisted': False, 'resolution_status': 'unknown', 'evidence': [], 'rejected': [], 'gaps': [], 'rule_version': RULE_VERSION, 'rule_hash': RULE_HASH}


def _refresh(spec, writer, claim, state):
    binding = claim.get('binding', {})
    evidence = list(state.get('evidence', []))
    marker = _blocked(writer, spec.identity)
    if marker:
        for ref in marker.get('evidence_refs', []):
            try:evidence.append(writer.store.load(ref))
            except Exception as error:state['gaps'].append(gap('blocked_evidence:' + str(error)[:120], ref.get('blob')))
    for recovered in writer.store.recover():
        if not any(item['sha256']==recovered['sha256'] for item in evidence):evidence.append(recovered)
    stored = read_target_outcome(writer.path, spec.identity, binding)
    if stored.get('result_known') and all(k in binding for k in PROCESS_FIELDS):
        evidence.append(_source(stored, 'receipt:' + str(writer.raw_path)))
    elif 'code' in stored:
        state['gaps'].append(stored)
    resolved = resolve_outcomes(evidence, spec.identity, binding)
    control = state['control_state']
    state.update(resolved)
    state['control_state'] = control if control!='none' else resolved.get('control_state','none')
    state['outcome_received_by_host'] = ('terminal_received_at' in state or
        any(x['source'].startswith('ipc:') for x in resolved['evidence']))
    state['outcome_observed_by_supervisor'] = bool(resolved['evidence'])
    state['receipt_persisted'] = 'code' not in stored
    if marker:
        state.update(resolution_status=marker['resolution_status'], result_known=False, exit_code=None, signal=None)
    return state


def validate_progress(message, identity, binding, state):
    if message.get('identity') != identity or 'target_pid' not in binding:
        raise ValueError('progress_identity')
    if any(message.get(key)!=binding.get(key) for key in PROCESS_FIELDS):
        raise ValueError('progress_binding')
    elapsed=message.get('target_wait_seconds')
    received=time.monotonic()
    if (type(elapsed) not in (int,float) or not math.isfinite(elapsed)
            or not state.get('target_wait_seconds',0)<=elapsed<=received-binding['target_started_at']):
        raise ValueError('progress_wait')
    if state.get('terminal_received_at') is not None:raise ValueError('progress_after_terminal')


def emit_progress(spec, message):
    """Trusted caller receives only complete nonblocking <=PIPE_BUF packets."""
    if spec.progress_fd is None:return
    packet={k:message.get(k) for k in ('identity','publication_kind','target_wait_seconds',
        'target_started_at','target_ended_at','result_known','exit_code','signal',*PROCESS_FIELDS)}
    packet['received_at']=time.monotonic()
    raw=_json(packet)+b'\n'
    if len(raw)>4096:return
    try:os.write(spec.progress_fd,raw)
    except OSError:pass


def run_target(spec, writer, cancel):
    """Nonblocking per-request ownership prevents reentry from rewriting a live ledger."""
    global _PERSISTENCE_TIMEOUT
    previous_timeout = _PERSISTENCE_TIMEOUT
    if spec.persistence_timeout is not None and (type(spec.persistence_timeout) not in (int,float)
            or not math.isfinite(spec.persistence_timeout) or not .01<=spec.persistence_timeout<=.25):
        raise ValueError('invalid_persistence_timeout')
    directory = lock = None
    try:
        directory, name = _parent_fd(writer.path.with_name(writer.path.name + '.lock'))
        lock = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        if not stat.S_ISREG(os.fstat(lock).st_mode):
            raise ValueError('lock_not_regular')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception as error:
        if lock is not None:
            os.close(lock)
        if directory is not None:
            os.close(directory)
        state = _unknown(spec.identity, 'unknown')
        state['gaps'].append(gap('request_lock:' + type(error).__name__))
        return state
    try:
        _PERSISTENCE_TIMEOUT = spec.persistence_timeout
        return _run_target_locked(spec, writer, cancel)
    finally:
        _PERSISTENCE_TIMEOUT = previous_timeout
        fcntl.flock(lock, fcntl.LOCK_UN)
        os.close(lock)
        os.close(directory)


def _run_target_locked(spec, writer, cancel):
    """At most one launch. Consume IPC while waiting; compare independent receipt.

    Exclusive claim survives failure. Reentry is read-only with respect to target
    execution and rechecks late receipts. Adapter must refresh before scheduling.
    """
    state = _unknown(spec.identity, 'not_started')
    claim_path = writer.path.with_name(writer.path.name + '.claim')
    host_path = writer.path
    process = parent = child = channel = None
    claim = None
    try:
        validate_identity(spec.identity)
        if os.name != 'posix':
            raise ValueError('target_supervision_requires_posix')
        if not spec.argv or not all(isinstance(x, str) for x in spec.argv):
            raise ValueError('invalid_argv')
        if not isinstance(spec.env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in spec.env.items()):
            raise ValueError('invalid_environment')
        if type(spec.deadline) not in (float, int) or not math.isfinite(spec.deadline):
            raise ValueError('invalid_deadline')
        for name in ('stdin','stdout','stderr'):
            fd=getattr(spec,name)
            if fd is not None:
                if type(fd) is not int or (fd<0 and fd not in ((-3,-2) if name=='stderr' else (-3,))):
                    raise ValueError('invalid_stdio_descriptor')
                if fd>=0:os.fstat(fd)
        if spec.progress_fd is not None:
            if type(spec.progress_fd) is not int or spec.progress_fd<0 or not stat.S_ISFIFO(os.fstat(spec.progress_fd).st_mode):
                raise ValueError('progress_requires_pipe')
        try:from .trace_strategy import validate_mode
        except ImportError:from trace_strategy import validate_mode
        validate_mode(spec.observer_mode)
        if spec.observer_mode=='off' and spec.observer_argv:raise ValueError('disabled_observer_argv')
        if spec.observer_argv:
            if not all(isinstance(x,str) and x for x in spec.observer_argv):raise ValueError('invalid_observer_argv')
            if type(spec.observer_fd) is not int or not stat.S_ISFIFO(os.fstat(spec.observer_fd).st_mode):raise ValueError('observer_requires_pipe')
        try:
            claim = _read_json(claim_path)
        except FileNotFoundError:
            claim = None
        if claim is not None:
            if claim.get('identity') != spec.identity or claim.get('rule_hash') != RULE_HASH:
                raise ValueError('request_reentry_identity_or_rule_conflict')
            try:
                state = _load_host(writer)
                if state.get('identity') != spec.identity:
                    raise ValueError('host_ledger_identity_conflict')
            except FileNotFoundError:
                state = _unknown(spec.identity, claim.get('launch_state', 'unknown'))
            state = _refresh(spec, writer, claim, state)
            try:
                _persist_host(writer, state)
            except Exception as error:
                state['gaps'].append(gap('host_persistence:' + type(error).__name__, str(host_path)))
            return state
        control = _requested_control(spec.deadline,cancel())
        if control!='none':
            state['control_state'] = control
            state['gaps'].append(gap('inactive_before_launch'))
            return state
        entry = Path(spec.identity['entry_path'])
        if not entry.is_absolute() or hashlib.sha256(entry.read_bytes()).hexdigest() != spec.identity['entry_sha256']:
            raise ValueError('entry_identity_mismatch')
        parent, child = socket.socketpair()
        channel = OutcomeChannel(parent)
        claim = {'identity': spec.identity, 'rule_hash': RULE_HASH, 'binding': {}, 'launch_state': 'unknown'}
        _atomic_json(claim_path, claim, exclusive=True, limit=MAX_CLAIM)
        control = _requested_control(spec.deadline,cancel())
        if control!='none':
            state['control_state'] = control
            claim['launch_state'] = state['launch_state'] = 'not_started'
            claim['control_state'] = control
            _atomic_json(claim_path, claim, limit=MAX_CLAIM)
            raise TimeoutError('inactive_before_supervisor')
        state['launch_state'] = 'unknown'
        helper = Path(__file__).with_name('build_supervisor.py')
        process = subprocess.Popen([sys.executable, '-B', str(helper), str(child.fileno())], pass_fds=(child.fileno(),)+((spec.observer_fd,) if spec.observer_argv else ()), env=dict(spec.env), cwd=spec.cwd, start_new_session=True,
            stdin=spec.stdin,stdout=spec.stdout,stderr=spec.stderr,close_fds=True)
        child.close()
        snapshot = process_identity(process.pid)
        binding = {'supervisor_pid':process.pid,'supervisor_start_ticks':snapshot['start_ticks'],
                   'supervisor_process_group':snapshot['pgrp'],'supervisor_session':snapshot['session']}
        claim['binding'] = binding
        _atomic_json(claim_path, claim, limit=MAX_CLAIM)
        channel.send({'identity': spec.identity, 'argv': spec.argv, 'cwd': spec.cwd, 'receipt_path': str(writer.path.absolute()), 'deadline': spec.deadline,
            'persistence_timeout':spec.persistence_timeout,'progress_enabled':spec.progress_fd is not None,
            'observer_argv':spec.observer_argv,'observer_fd':spec.observer_fd,'observer_mode':spec.observer_mode}, min(spec.deadline, time.monotonic()+.5), cancel)
        if spec.progress_fd is not None:os.set_blocking(spec.progress_fd,False)
        stopping = None
        channel_open = True
        received_count = 0
        while True:
            now = time.monotonic()
            if stopping is None and (cancel() or now >= spec.deadline):
                state['control_state'] = 'timeout' if now >= spec.deadline else 'cancelled'
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                stopping = now + .35
            if stopping is not None and now >= stopping:
                break
            if channel_open:
                try:
                    message = channel.poll(.02)
                    if message is not None:
                        if message.get('publication_kind')=='progress':
                            validate_progress(message,spec.identity,binding,state)
                            state['target_wait_seconds']=message['target_wait_seconds']
                            emit_progress(spec,message)
                            continue
                        received_count += 1
                        if received_count > MAX_CHANNEL_MESSAGES:
                            raise ValueError('channel_record_limit')
                        validate_outcome(message, spec.identity, binding)
                        if message['outcome_received_by_host']:
                            raise ValueError('peer_claimed_host_receipt')
                        if message['publication_kind'] == 'started':
                            if 'target_pid' in binding:
                                raise ValueError('duplicate_started')
                            target = process_identity(message['target_pid'])
                            if target['ppid'] != process.pid or target['start_ticks'] != message['target_start_ticks']:
                                raise ValueError('target_not_supervisor_child')
                            binding.update({key: message[key] for key in PROCESS_FIELDS[2:]})
                            binding['target_process_group'] = target['pgrp']
                            binding['target_session'] = target['session']
                            binding['target_started_at'] = message['target_started_at']
                            claim['binding'] = binding
                            claim['launch_state'] = state['launch_state'] = 'started'
                            state['started_event'] = dict(message)
                            state['started_received_at'] = time.monotonic()
                            try:_atomic_json(claim_path, claim, limit=MAX_CLAIM)
                            except OSError as error:state['gaps'].append(gap('claim_persistence:'+type(error).__name__))
                        else:
                            if message['launch_state'] == 'started' and 'target_pid' not in binding:
                                raise ValueError('terminal_without_started')
                            state['terminal_received_at'] = time.monotonic()
                            if state['control_state']=='none':state['control_state']=message['control_state']
                            if message['result_known']:
                                source = _source(message, 'ipc:' + str(process.pid))
                                control = state['control_state']
                                state.update(resolve_outcomes([*state['evidence'], source], spec.identity, binding))
                                state['control_state'] = control
                                state['outcome_received_by_host'] = True
                            else:
                                state['launch_state'] = message['launch_state']
                                state['gaps'].append(gap('supervisor_target_not_observed'))
                        try:
                            channel.send({'ack': message['sequence'], 'accepted': True}, time.monotonic()+.1)
                        except Exception as error:
                            state['gaps'].append(gap('ack:' + type(error).__name__))
                        # ACK confirms validated memory receipt, not disk flush completion.
                        emit_progress(spec,message)
                        try:
                            _persist_host(writer, state)
                        except Exception as error:
                            state['gaps'].append(gap('host_persistence:' + type(error).__name__, str(host_path)))
                except (OSError, EOFError, ValueError, TypeError) as error:
                    state['gaps'].append(gap('channel:' + (str(error)[:160] or type(error).__name__)))
                    channel_open = False
                    if not isinstance(error, EOFError):
                        stopping = time.monotonic()
            else:
                time.sleep(.01)
            # Keep the supervisor unreaped until cleanup so its PGID cannot be reused.
            if not channel_open and process_identity(process.pid)['state'] == 'Z':
                break
        for error in cleanup_process_group(process,binding=claim.get('binding')):
            state['gaps'].append(gap('cleanup:' + error))
        state = _refresh(spec, writer, claim, state)
    except Exception as error:
        if 'terminal_received_at' not in state and state['control_state']=='none':
            state['control_state']=_requested_control(spec.deadline,isinstance(error,ChannelCancelled))
        state['gaps'].append(gap('supervision:' + (str(error)[:160] or type(error).__name__)))
        if process is not None:
            cleanup_process_group(process,binding=claim.get('binding') if claim else None)
        if claim is not None and claim.get('identity') == spec.identity:
            try:state = _refresh(spec, writer, claim, state)
            except Exception as refresh_error:
                state.update(result_known=False,exit_code=None,signal=None,resolution_status='outcome_state_unavailable')
                state['gaps'].append(gap('refresh:' + str(refresh_error)[:120]))
    finally:
        if channel is not None:
            channel.close()
        elif parent is not None:
            parent.close()
        if child is not None:
            child.close()
    if claim is not None and claim.get('identity') == spec.identity:
        try:
            _persist_host(writer, state)
        except Exception as error:
            state['gaps'].append(gap('host_persistence:' + type(error).__name__, str(host_path)))
    return state
