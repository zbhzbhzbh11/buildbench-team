"""Bounded process context and failure candidates, independent of target outcome.

Basic observations never constitute descriptor/environment/replay proof. Context IDs
are session-local monotonically allocated identities, not PID aliases.
"""
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
import copy
import hashlib
import json
import posixpath
import threading
import uuid

CONTEXT_BUDGET = 6 * 1024 * 1024
SUMMARY_BUDGET = 2 * 1024 * 1024
CONTEXT_LIMIT = 8 * 1024
CANDIDATE_LIMIT = 64
PHASES = {'setup', 'configure', 'compile', 'link', 'test', 'package', 'unknown'}
ROLES = {'compiler', 'linker', 'test', 'build_tool', 'unknown'}
BASIC_MISSING = {'descriptor_context_unknown', 'environment_incomplete',
                 'namespace_unknown', 'pid_start_ticks_unknown'}


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


@dataclass
class ProcessEvent:
    sequence: int
    pid: int | None
    kind: str
    source: str = 'strace-basic'
    observed_time: str | None = None
    start_ticks: int | None = None
    parent_pid: int | None = None
    data: dict = field(default_factory=dict)
    missing_context: list = field(default_factory=list)


@dataclass
class EventReceipt:
    sequence: int
    context_id: str | None
    duplicate: bool = False


@dataclass
class FailureCandidate:
    failure_id: str
    context_id: str
    sequence: int
    program: str | None
    argv: list
    phase: str
    role: str
    kind: str
    exit_code: int | None = None
    signal: str | None = None
    confidence: str = 'unassociated'
    missing_context: list = field(default_factory=list)
    log_refs: list = field(default_factory=list)
    input_refs: list = field(default_factory=list)


@dataclass
class LogReference:
    path: str
    line_start: int
    line_end: int
    context_id: str | None = None
    phase: str = 'unknown'
    role: str = 'unknown'
    signature: str = ''


class ContextStore:
    def __init__(self, request_id, *, context_budget=CONTEXT_BUDGET,
                 summary_budget=SUMMARY_BUDGET, initial_cwd=None, initial_root=None,
                 verified_direct_context=None):
        if not 1024 <= context_budget <= CONTEXT_BUDGET:
            raise ValueError('context_budget outside bounded range')
        if not 1024 <= summary_budget <= SUMMARY_BUDGET:
            raise ValueError('summary_budget outside bounded range')
        # Never persist caller labels: they may themselves carry credentials.
        self.session_id = hashlib.sha256(str(request_id).encode()).hexdigest()[:16] + '-' + uuid.uuid4().hex
        self.context_budget, self.summary_budget = context_budget, summary_budget
        self.global_missing = set()
        self.initial_cwd = self._bounded_template(initial_cwd, 'initial_cwd_truncated')
        self.initial_root = self._bounded_template(initial_root, 'initial_root_truncated')
        # Only supported attestation fields; inspect before copying strings.
        self.direct = {}
        provided = verified_direct_context or {}
        for name in ('pid', 'start_ticks'):
            value = provided.get(name)
            if isinstance(value, int) and not isinstance(value, bool) and 0 <= value and value.bit_length() <= 64:
                self.direct[name] = value
            elif value is not None:
                self.global_missing.add('direct_launch_verified_truncated')
        if provided.get('namespace') is not None:
            namespace = self._bounded_template(provided['namespace'], 'direct_launch_verified_truncated')
            if namespace is not None:
                self.direct['namespace'] = namespace
        if len(encoded(self.direct)) > CONTEXT_LIMIT:
            self.direct.pop('namespace', None)
            self.global_missing.add('direct_launch_verified_truncated')
        self.contexts, self.processes = OrderedDict(), {}
        self.receipts = OrderedDict()
        self.failures = []
        self.context_evictions = self.candidate_evictions = 0
        self.context_field_truncations = self.context_size_evictions = 0
        self.fs_tracking_lost = False
        self.context_bytes = 2
        self._context_sizes, self._dirty = {}, set()
        self.next_id = self.last_sequence = 0
        self.lock = threading.RLock()

    def _bounded_template(self, value, reason):
        if value is None:
            return None
        # Length first: JSON encoding can allocate at most 12*8192+2 bytes here,
        # independent of an arbitrarily large caller-supplied string. Retained
        # JSON must then fit the explicit 8192-byte template-field limit.
        if not isinstance(value, str) or len(value) > CONTEXT_LIMIT or len(encoded(value)) > CONTEXT_LIMIT:
            self.global_missing.add(reason)
            return None
        return value

    def _receipt(self, sequence, context_id):
        receipt = EventReceipt(sequence, context_id)
        self.receipts[sequence] = receipt
        if len(self.receipts) > 64:
            self.receipts.popitem(last=False)
        return receipt

    def _new(self, pid, sequence, parent=None):
        self.next_id += 1
        identity = f'{self.session_id}:context:{self.next_id}'
        inherited = parent or {}
        ctx = dict(context_id=identity, pid=pid, start_ticks=None,
                   parent_context_id=inherited.get('context_id'),
                   program=None, argv=[], environment={}, cwd=inherited.get('cwd', self.initial_cwd),
                   root=inherited.get('root', self.initial_root), namespace=None,
                   exec_sequence=None, last_sequence=sequence, exited=False,
                   phase='unknown', role='unknown', context_complete=False, replay_allowed=False,
                   missing_context=sorted(BASIC_MISSING | self.global_missing | set(inherited.get('missing_context', []))))
        if not parent and pid == self.direct.get('pid'):
            # This attestation belongs only to this PID's first generation.
            ctx['direct_launch_verified'] = {k: self.direct[k] for k in ('start_ticks', 'namespace') if k in self.direct}
            self.direct = {}
        if self.fs_tracking_lost or 'shared_fs_unknown' in ctx['missing_context']:
            ctx['cwd'] = ctx['root'] = None
            ctx['missing_context'] = sorted(set(ctx['missing_context']) | {'shared_fs_unknown'})
        self.contexts[identity] = ctx
        self._dirty.add(identity)
        self.processes[pid] = identity
        return ctx

    def _context(self, pid, sequence):
        ctx = self.contexts.get(self.processes.get(pid))
        return ctx if ctx and not ctx['exited'] else self._new(pid, sequence)

    def mark_gap(self, reason='source_gap'):
        with self.lock:
            if reason in self.global_missing:
                return
            self.global_missing.add(reason)
            self.global_missing.add('source_gap')
            for key, ctx in self.contexts.items():
                ctx['missing_context'] = sorted(set(ctx['missing_context']) | self.global_missing)
                self._dirty.add(key)
            for failure in self.failures:
                failure.missing_context = sorted(set(failure.missing_context) | self.global_missing)
            self._enforce()

    def _redact_known(self, secrets):
        if not secrets:
            return
        from .trace_capture import redact_string
        # One immutable string has the same answer for this call's secret tuple.
        # Keep no cross-call/private-state cache: later contexts and new secrets
        # must be checked again. Gate length before hashing, with no encoding.
        scalar_memo = {}
        def scrub(value):
            if isinstance(value, str):
                cacheable = type(value) is str and len(value) <= 1024
                if cacheable and value in scalar_memo:
                    return scalar_memo[value]
                clean = redact_string(value, secrets)
                if cacheable and len(scalar_memo) < 256:
                    scalar_memo[value] = clean
                return clean
            if isinstance(value, list):
                return [scrub(item) for item in value]
            if isinstance(value, dict):
                return {key: scrub(item) for key, item in value.items()}
            return value
        def opaque_scalar(value):
            clean = scrub(value)
            return None if isinstance(value, str) and clean != value else clean
        before = (self.initial_cwd, self.initial_root, self.direct)
        self.initial_cwd = opaque_scalar(self.initial_cwd)
        self.initial_root = opaque_scalar(self.initial_root)
        clean_direct = scrub(self.direct)
        self.direct = {} if clean_direct != self.direct else self.direct
        if before != (self.initial_cwd, self.initial_root, self.direct):
            self.global_missing.add('context_values_redacted')
        for key, ctx in self.contexts.items():
            changed = False
            for name in ('program', 'argv', 'environment', 'cwd', 'root', 'namespace', 'direct_launch_verified'):
                if name in ctx:
                    clean = opaque_scalar(ctx[name])
                    if clean != ctx[name]:
                        ctx[name], changed = clean, True
            if changed:
                ctx['missing_context'] = sorted(set(ctx['missing_context']) | {'context_values_redacted'})
                self._dirty.add(key)
        for candidate in self.failures:
            changed = False
            for name in ('program', 'argv', 'log_refs', 'input_refs'):
                original = getattr(candidate, name)
                clean = opaque_scalar(original)
                if clean != original:
                    setattr(candidate, name, clean)
                    changed = True
            if changed:
                candidate.missing_context = sorted(set(candidate.missing_context) | {'context_values_redacted'})

    def _evict(self, key, *, oversized=False):
        old = self.contexts.pop(key)
        self.context_evictions += 1
        self.context_size_evictions += int(oversized)
        if self.processes.get(old['pid']) == key:
            del self.processes[old['pid']]
        self.context_bytes -= self._context_sizes.pop(key, 0)
        if 'shared_fs_unknown' in old['missing_context']:
            # Cannot retain an unbounded tombstone set of formerly shared PIDs.
            # After losing such membership, new generations remain conservative.
            self.fs_tracking_lost = True

    def _fit_context(self, ctx):
        # Reduce the actual largest retained dynamic field, not always argv.
        # Preserve identity and missing reasons. If fixed metadata still cannot
        # fit, _enforce evicts the whole object and makes its references missing.
        fields = {'argv': [], 'environment': {}, 'program': None, 'cwd': None,
                  'root': None, 'namespace': None, 'direct_launch_verified': {}}
        while len(encoded(ctx)) > CONTEXT_LIMIT:
            available = [name for name, empty in fields.items() if name in ctx and ctx[name] != empty]
            if not available:
                return False
            name = max(available, key=lambda field: len(encoded(ctx[field])))
            ctx[name + '_sha256'] = hashlib.sha256(encoded(ctx[name])).hexdigest()
            ctx[name] = copy.deepcopy(fields[name])
            ctx['missing_context'] = sorted(set(ctx['missing_context']) | {name + '_truncated'})
            self.context_field_truncations += 1
        return True

    def _enforce(self):
        # Bound whole retained JSON objects, including identity keys. Raw strings
        # have already been sanitized; no prefix of an oversized raw record enters here.
        for key in self._dirty:
            ctx = self.contexts.get(key)
            if ctx is None:
                continue
            if not self._fit_context(ctx):
                self._evict(key, oversized=True)
                continue
            size = len(encoded({key: ctx})) + 1  # include mapping separator
            self.context_bytes += size - self._context_sizes.get(key, 0)
            self._context_sizes[key] = size
        self._dirty.clear()
        while self.contexts and self.context_bytes > self.context_budget:
            self._evict(next(iter(self.contexts)))
        for candidate in self.failures:
            if candidate.context_id not in self.contexts:
                candidate.missing_context = sorted(set(candidate.missing_context) | {'context_evicted'})
        while self.failures and (len(self.failures) > CANDIDATE_LIMIT or len(encoded([asdict(f) for f in self.failures])) > self.summary_budget):
            self.failures.pop(0)
            self.candidate_evictions += 1

    def snapshot(self):
        with self.lock:
            self._enforce()
            return dict(contexts=copy.deepcopy(dict(self.contexts)), failures=[asdict(f) for f in self.failures],
                        context_bytes=self.context_bytes, summary_bytes=len(encoded([asdict(f) for f in self.failures])),
                        context_evictions=self.context_evictions, candidate_evictions=self.candidate_evictions,
                        context_field_truncations=self.context_field_truncations, context_size_evictions=self.context_size_evictions,
                        last_sequence=self.last_sequence, missing_context=sorted(self.global_missing))


def role_phase(program, argv):
    name = posixpath.basename(program or '')
    if name in {'ld', 'ld.bfd', 'ld.gold', 'lld', 'ld.lld', 'collect2'}:
        return 'linker', 'link'
    if name in {'cc', 'gcc', 'g++', 'c++', 'clang', 'clang++', 'cc1', 'cc1plus', 'as'} or name.endswith(('-gcc', '-g++')):
        return 'compiler', 'compile' if '-c' in argv or name in {'cc1', 'cc1plus', 'as'} else 'unknown'
    if name in {'make', 'gmake', 'ninja', 'cmake', 'meson', 'dpkg-buildpackage', 'sh', 'bash'}:
        return 'build_tool', 'unknown'
    return 'unknown', 'unknown'


def record_process_event(event, state):
    with state.lock:
        if event.sequence <= state.last_sequence:
            previous = state.receipts.get(event.sequence)
            return EventReceipt(event.sequence, previous.context_id if previous else None, True)
        if state.last_sequence and event.sequence != state.last_sequence + 1:
            state.mark_gap()
        state.last_sequence = event.sequence
        if event.kind == 'gap':
            state.mark_gap(event.data.get('reason', 'source_gap'))
            return state._receipt(event.sequence, None)
        if event.kind in ('ignored', 'syscall') or event.pid is None:
            return state._receipt(event.sequence, None)
        state._redact_known(getattr(event, '_known_secrets', ()))
        ctx = state._context(event.pid, event.sequence)
        if event.start_ticks is not None and ctx['start_ticks'] not in (None, event.start_ticks):
            ctx = state._new(event.pid, event.sequence)
        if event.start_ticks is not None:
            ctx['start_ticks'] = event.start_ticks
            ctx['missing_context'] = [x for x in ctx['missing_context'] if x != 'pid_start_ticks_unknown']
        if event.parent_pid is not None:
            ctx['parent_pid'] = event.parent_pid
        state._dirty.add(ctx['context_id'])
        ctx['last_sequence'] = event.sequence
        ctx['missing_context'] = sorted(set(ctx['missing_context']) | set(event.missing_context))
        data = event.data
        if event.kind == 'exec':
            if ctx['exec_sequence'] is not None:
                ctx = state._new(event.pid, event.sequence, ctx)
            ctx.update(program=data['program'], argv=data['argv'], environment=data.get('environment', {}), exec_sequence=event.sequence)
            if data.get('argv_sha256'):
                ctx['argv_sha256'] = data['argv_sha256']
            if event.start_ticks is not None:
                ctx['start_ticks'] = event.start_ticks
                ctx['missing_context'] = [x for x in ctx['missing_context'] if x != 'pid_start_ticks_unknown']
            ctx['missing_context'] = sorted(set(ctx['missing_context']) | set(event.missing_context))
            ctx['role'], ctx['phase'] = role_phase(ctx['program'], ctx['argv'])
        elif event.kind == 'fchdir_unknown':
            ctx['cwd'] = None
            ctx['missing_context'] = sorted(set(ctx['missing_context']) | {'directory_fd_unknown'})
        elif event.kind in ('chdir', 'chroot') and 'shared_fs_unknown' in ctx['missing_context']:
            ctx['cwd'] = ctx['root'] = None
        elif event.kind in ('chdir', 'chroot'):
            path = data['path']
            cwd, root = ctx['cwd'], ctx['root']
            logical = posixpath.normpath(path if path.startswith('/') else posixpath.join(cwd or '/', path))
            if not path.startswith('/') and cwd is None:
                ctx['missing_context'] = sorted(set(ctx['missing_context']) | {'cwd_unknown'})
            elif event.kind == 'chdir':
                ctx['cwd'] = logical
            elif root is None:
                ctx['missing_context'] = sorted(set(ctx['missing_context']) | {'root_unknown'})
            else:
                new_root = posixpath.normpath(posixpath.join(root, logical.lstrip('/')))
                old_cwd = posixpath.normpath(posixpath.join(root, (cwd or '/').lstrip('/')))
                ctx['root'] = new_root
                if cwd is not None and (old_cwd == new_root or old_cwd.startswith(new_root + '/')):
                    relative = posixpath.relpath(old_cwd, new_root)
                    ctx['cwd'] = '/' if relative == '.' else '/' + relative
                else:
                    ctx['cwd'] = None
                    ctx['missing_context'] = sorted(set(ctx['missing_context']) | {'cwd_outside_root'})
        elif event.kind == 'clone':
            child = state._new(data['child_pid'], event.sequence, ctx)
            if data.get('shared_fs'):
                for member in (ctx, child):
                    member['cwd'] = member['root'] = None
                    member['missing_context'] = sorted(set(member['missing_context']) | {'shared_fs_unknown'})
                    state._dirty.add(member['context_id'])
            if data.get('namespace_changed'):
                child['missing_context'] = sorted(set(child['missing_context']) | {'namespace_changed'})
        elif event.kind == 'namespace':
            ctx['namespace'] = None
            ctx['missing_context'] = sorted(set(ctx['missing_context']) | {'namespace_changed'})
        elif event.kind in ('exit', 'signal'):
            ctx['exited'] = True
            status = data.get('exit_code')
            if event.kind == 'signal' or status != 0:
                # Bound argv before copying into the independently retained summary.
                state._enforce()
                candidate = FailureCandidate(f'{state.session_id}:failure:{event.sequence}', ctx['context_id'], event.sequence,
                    ctx['program'], list(ctx['argv']), ctx['phase'], ctx['role'],
                    'process_signal' if event.kind == 'signal' else 'process_exit',
                    exit_code=status, signal=data.get('signal'),
                    missing_context=sorted(set(ctx['missing_context']) | {'log_correlation_unknown'}))
                state.failures.append(candidate)
        state._dirty.add(ctx['context_id'])
        state._enforce()
        return state._receipt(event.sequence, ctx['context_id'])


def identify_failure(log, state):
    # Exact caller-supplied context association, never "last make error" guessing.
    from .trace_capture import redact_string
    with state.lock:
        found = [f for f in state.failures if log.context_id and f.context_id == log.context_id]
        for candidate in found:
            if log.phase in PHASES:
                candidate.phase = log.phase
            if log.role in ROLES:
                candidate.role = log.role
            candidate.confidence = 'correlated'
            candidate.missing_context = [x for x in candidate.missing_context if x != 'log_correlation_unknown']
            if len(candidate.log_refs) < 8:
                candidate.log_refs.append(dict(path=redact_string(log.path)[:512], line_start=log.line_start, line_end=log.line_end,
                                               signature_sha256=hashlib.sha256(log.signature.encode()).hexdigest()))
        state._enforce()
        return found


def seal_failure_records(identity, state):
    # Build identity is provenance supplied by the caller, not target exit proof.
    result = state.snapshot()
    result.update(identity=copy.deepcopy(identity), target_result='not_observed_on_this_channel')
    return result
