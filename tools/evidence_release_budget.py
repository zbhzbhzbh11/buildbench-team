"""One native budget authority for the 0.6.1 release and a later Runner200 handoff."""

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import wraps
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile
from threading import Lock, RLock

from tools.evidence_trial_proxy import MODEL, MODEL_VERSION, RESERVE_CNY, TrialProxy, TrialProxyBlocked, _charge


AUTHORITY_ID = 'evidence-release061-runner200-20261106'
RELEASE_SCOPE = 'evidence-decision-release061-five-case'
NATIVE_HOME = Path('/home/han')
AUTHORITY_ROOT = NATIVE_HOME / 'buildbench-evidence-061-budget-20261106'
RELEASE_OUTPUT_ROOT = NATIVE_HOME / 'buildbench-evidence-061-release-20261106'
RECOVERY_OUTPUT_ROOT = NATIVE_HOME / 'buildbench-evidence-061-recovery-20261106'
PROJECT_RUN_ID = 'evident-buildbench-20261014T075107Z'
PROJECT_LEDGER = Path('/mnt/d/竞赛/build-bench/测试结果') / PROJECT_RUN_ID / 'model-ledger.json'
PROJECT_BASELINE_COUNT = 10597
PROJECT_BASELINE_SHA256 = '21485510da4f687e37a89d2d33a4a588e814bd3e1510f1ea40cea6c734b75065'
EXTERNAL_COMMITTED = Decimal('2.54451888')
COMBINED_CAP = Decimal(120)
RELEASE_CAP = Decimal(5)
PROJECT_CAP = Decimal(200)
RELEASE_OWNER = 'release061'
RUNNER_OWNER = 'runner200'
BEIJING = timezone(timedelta(hours=8))
SHA256 = re.compile(r'[0-9a-f]{64}\Z')
_LEASE_EVIDENCE = ContextVar('native_lease_immutable_evidence', default=None)
RELEASE_WINDOW_SECONDS = 1205
AUTHORIZATION_V1 = 'evidence-release-budget-authorization-v1'
AUTHORIZATION_V2 = 'evidence-release-budget-authorization-v2'
STATE_V1 = 'evidence-release-budget-state-v1'
STATE_V2 = 'evidence-release-budget-state-v2'
FROZEN_OPENING_POLICY = 'frozen_opening_no_active_cap'
OPENING_AMOUNT_FIELDS = ('settled_cny', 'unknown_reserved_cny')
OPENING_IDENTITY_FIELDS = ('ledger_sha256', 'records_sha256', 'record_count', 'settled_count', 'unknown_count')
CAP_AMENDMENT_SCHEMA = 'buildbench-incremental-budget-cap-amendment-v1'
CAP_RECEIPT_SCHEMA = 'buildbench-incremental-budget-cap-amendment-receipt-v1'
AMENDED_COMBINED_CAP = Decimal(200)
INCREMENTAL_PERIOD = 'evidence-release061-runner200-20261106-incremental-v2'
CAP_FREEZE_EXPERIMENTS = {
    'runner200-evidence061-incremental-20261106',
    'runner200-evidence061-resource-correction-20261107',
    'runner200-evidence061-resource-extension119-20261107',
}
ISOLATION_AUTH_SCHEMA = 'buildbench-runner-unknown-isolation-authorization-v1'
ISOLATION_RECEIPT_SCHEMA = 'buildbench-runner-unknown-isolation-receipt-v1'
PARALLEL_AUTH_SCHEMA = 'buildbench-runner-parallel-admission-v1'
PARALLEL_CLAIM_SCHEMA = 'buildbench-runner-parallel-claim-v1'
ISOLATION_TARGET = {
    'intent_id': '78d62054353172e665dc2b73aaf20c2c64c1b28262a0bcf1b8fcf4a44184f5aa',
    'task_id': '4b62be7a3c13eb0f4b841ad51e14a635',
    'case_id': 'launchpad-mantic-arm64-amd64-spirv-llvm-translator-15-3b9504cc9bc6',
    'freeze_sha256': '70df06aaf41fddc75c43560c18ad093c3d941c8d5e2a880065e29dd0aa221ee6',
    'request_sha256': '7d043d535e9c07b3c36c584c2bbe9f628bbae94ad2c575c7eafb696a56557330',
}


class ReleaseBudgetBlocked(TrialProxyBlocked):
    """Decline a launch or reservation without carrying credentials or raw responses."""


class ParallelAccountWait(ReleaseBudgetBlocked):
    """Shared account pause, suitable for the gateway's structured admission path."""
    def __init__(self, state, now):
        self.account_wait = deepcopy(state)
        self.code = state.get('code') or 'runner_parallel_account_probe_pending'
        self.retryable = state.get('retryable') is not False
        self.epoch = state['epoch']; self.diagnostic_ref = state.get('diagnostic_ref')
        self.next_probe_after = state.get('next_probe_after')
        self.retry_after_seconds = (max(1,math.ceil((aware(self.next_probe_after)-now).total_seconds()))
            if self.next_probe_after else (1 if self.retryable else 0))
        super().__init__(self.code)

    def as_dict(self):
        return dict(reason=self.code,code=self.code,retryable=self.retryable,epoch=self.epoch,
                    retry_after_seconds=self.retry_after_seconds,next_probe_after=self.next_probe_after,
                    wait_scope='shared_account',operation='account_wait',diagnostic_ref=self.diagnostic_ref)


def require(condition, message):
    if not condition:
        raise ReleaseBudgetBlocked(message)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def money(value):
    return format(value.normalize(), 'f') if value else '0'


def amount(value):
    try:
        result = Decimal(str(value))
    except ArithmeticError:
        raise ReleaseBudgetBlocked('invalid CNY amount') from None
    require(result.is_finite() and result >= 0, 'invalid CNY amount')
    return result


def plain(path):
    path = Path(path)
    require(path.is_absolute() and path.resolve() == path, 'budget path is not an absolute plain path')
    return path


def read_json(path):
    cache = _LEASE_EVIDENCE.get()
    entry = cache['references'].get(str(path)) if cache is not None else None
    if entry is not None:
        path = checked_reference(entry['reference'])
        raw = entry['raw']
    else:
        raw = None
        path = plain(path)
        require(path.is_file(), 'budget evidence file is missing')

    def unique(pairs):
        mapping = dict(pairs)
        require(len(mapping) == len(pairs), 'duplicate budget JSON field')
        return mapping

    try:
        raw = path.read_bytes() if raw is None else raw
        return raw, json.loads(raw, object_pairs_hook=unique)
    except (ValueError, OSError):
        raise ReleaseBudgetBlocked('budget evidence cannot be read') from None


def file_reference(path):
    path = plain(path)
    raw = path.read_bytes()
    return {'path': str(path), 'bytes': len(raw), 'sha256': sha(raw)}


def checked_reference(reference):
    require(isinstance(reference, dict) and set(reference) == {'path', 'bytes', 'sha256'},
            'budget amendment evidence reference invalid')
    cache = _LEASE_EVIDENCE.get()
    key = reference['path']
    if cache is not None and key not in cache['mutable_paths']:
        entry = cache['references'].get(key)
        path = Path(key)
        if entry is not None and entry['reference'] == reference:
            require(_evidence_stamp(path) == entry['stamp'], 'budget amendment evidence identity changed')
        else:
            path = plain(key)
            before = _evidence_stamp(path)
            require(path.is_file() and file_reference(path) == reference, 'budget amendment evidence identity changed')
            raw = path.read_bytes()
            require(len(raw) == reference['bytes'] and sha(raw) == reference['sha256']
                    and _evidence_stamp(path) == before, 'budget amendment evidence changed while reading')
            entry = dict(reference=deepcopy(reference), raw=raw, stamp=before)
            cache['references'][key] = entry
        for dependencies in cache['collectors']:
            dependencies[key] = deepcopy(reference)
        return path
    path = plain(key)
    require(path.is_file() and file_reference(path) == reference, 'budget amendment evidence identity changed')
    return path


def _evidence_stamp(path):
    """ctime/inode and each ancestor reject same-size/mtime swaps and symlinks."""
    try:
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode), 'budget evidence is not a regular file')
        parents = []
        for parent in path.parents:
            item = parent.lstat()
            require(stat.S_ISDIR(item.st_mode), 'budget evidence ancestor changed')
            parents.append((item.st_dev, item.st_ino, item.st_mode, item.st_uid))
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
                info.st_mode, info.st_uid, info.st_nlink, tuple(parents))
    except OSError:
        raise ReleaseBudgetBlocked('budget evidence cannot be verified') from None


def lease_immutable_policy(method):
    """Memoize immutable derivations only; mutable state remains freshly checked."""
    @wraps(method)
    def checked(self, reference, state, *args, **kwargs):
        cache = _LEASE_EVIDENCE.get()
        if cache is None:
            return method(self, reference, state, *args, **kwargs)
        key = sha(encoded(dict(reference=reference, state=state, args=args, kwargs=kwargs,
            identity=self.identity, lock_path=str(self.lock_path), legacy=self.legacy_project_gate,
            parallel_authorization=self._parallel_authorization)))
        entry = cache['policies'].get(key)
        if entry is not None:
            for dependency in entry['dependencies'].values():
                checked_reference(dependency)
            policy = entry['value'][0]
            require(self.issued_at <= aware(policy.get('issued_at')) <= aware(self.clock()),
                    'parallel authorization identity invalid')
            return deepcopy(entry['value'])
        dependencies = {}
        cache['collectors'].append(dependencies)
        try:
            value = method(self, reference, state, *args, **kwargs)
        finally:
            cache['collectors'].pop()
        cache['policies'][key] = dict(value=deepcopy(value), dependencies=dependencies)
        return value
    return checked


def process_identity(pid=None):
    """Native process startup identity. PID reuse and zombies never prove ownership."""
    pid = os.getpid() if pid is None else pid
    require(type(pid) is int and pid > 0, 'parallel process pid invalid')
    try:
        directory = Path('/proc')/str(pid)
        require(directory.stat().st_uid == os.geteuid(), 'parallel process owner changed')
        fields = (directory/'stat').read_text().rsplit(')', 1)[1].split()
        require(fields[0] not in ('Z', 'X'), 'parallel process is not live')
        return dict(pid=pid, proc_start_ticks=int(fields[19]),
                    boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())
    except (OSError, ValueError, IndexError):
        raise ReleaseBudgetBlocked('parallel process identity unavailable') from None


def _process_finished(identity):
    try:
        return process_identity(identity['pid']) != {k:identity[k] for k in ('pid','proc_start_ticks','boot_id')}
    except ReleaseBudgetBlocked:
        try:
            fields=(Path('/proc')/str(identity['pid'])/'stat').read_text().rsplit(')',1)[1].split()
            return fields[0] in ('Z','X')
        except FileNotFoundError:
            return True
        except (OSError,ValueError,IndexError):
            return False  # Unreadable is not proof that a process has ended.


def _owns_global_flock(path):
    try:
        info=plain(path).stat()
        target=(os.major(info.st_dev),os.minor(info.st_dev),info.st_ino)
        for line in Path('/proc/locks').read_text().splitlines():
            words=line.split()
            if len(words)>5 and words[1:4]==['FLOCK','ADVISORY','WRITE'] and words[4]==str(os.getpid()):
                major,minor,inode=words[5].split(':')
                if (int(major,16),int(minor,16),int(inode))==target:return True
    except (OSError,ValueError):
        pass
    return False


def _parallel_process_groups_finished(identities):
    """Read process groups only; no signal or PID/TTL inference grants retirement."""
    groups={identity['pid'] for identity in identities}
    for path in Path('/proc').iterdir():
        if not path.name.isdigit():continue
        try:
            if path.stat().st_uid!=os.geteuid():continue
            fields=(path/'stat').read_text().rsplit(')',1)[1].split()
            if fields[0] not in ('Z','X') and (int(fields[2]) in groups or int(fields[3]) in groups):return False
        except FileNotFoundError:continue
        except (OSError,ValueError,IndexError):return False
    return True


def write_state(path, state):
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix='.authority-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded(state) + b'\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def aware(value):
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else value
        require(isinstance(moment, datetime) and moment.utcoffset() is not None, 'budget time is not offset-aware')
        return moment.astimezone(BEIJING)
    except (ValueError, OverflowError):
        raise ReleaseBudgetBlocked('budget time is invalid') from None


def offpeak_interval(moment, seconds):
    def offpeak(point):
        return point.weekday() >= 5 or not (9 <= point.hour < 12 or 14 <= point.hour < 18)

    end = moment + timedelta(seconds=seconds)
    return (offpeak(end) and
            all(offpeak(moment + timedelta(seconds=offset)) for offset in range(0, math.ceil(seconds), 30)))


def valid_usage(usage, output_cap):
    names = ('prompt_tokens', 'completion_tokens', 'total_tokens',
             'prompt_cache_hit_tokens', 'prompt_cache_miss_tokens')
    require(isinstance(usage, dict), 'unconfirmed settlement usage')
    usage = {key: usage.get(key) for key in names}
    require(all(type(value) is int and value >= 0 for value in usage.values()),
            'unconfirmed settlement usage')
    prompt, output, total, hit, miss = (usage[key] for key in names)
    require(prompt <= 1048576 and output <= output_cap and prompt + output == total and hit + miss == prompt,
            'inconsistent settlement usage')
    return usage


def exclusive_update(method):
    @wraps(method)
    def update(self, *args, **kwargs):
        with self._state_guard:
            require(not self._observe_only, 'budget observation lease cannot write')
            require(not self._drain_only or method.__name__ in
                    ('settle_runner','cancel_runner','mark_runner_unknown','close_runner_stage'),
                    'budget drain lease cannot authorize new work')
            require(not self._reconcile_only or method.__name__ in
                    ('cancel_runner', 'recover_runner', 'mark_runner_unknown', 'amend_combined_cap',
                     'isolate_runner_unknown', 'reconcile_parallel_owner', 'recover_parallel_sources',
                     'quarantine_parallel_unknown_case'),
                    'budget reconciliation lease cannot dispatch')
            return method(self, *args, **kwargs)
    return update


class ReleaseBudget:
    """Serialize release and successor spending without changing historic ledgers.

    The release bridge journal retains its original wire and fee evidence. The
    authority binds its physical path and, at handoff, its final digest. The
    successor records new reserves in the same authority after an explicit
    handoff. A stale or unknown charge never creates a refundable balance.
    """

    def __init__(self, authority_root, output_root, authorization_path, *, clock=None):
        self.root = plain(authority_root)
        self.output = plain(output_root)
        self.authorization_path = plain(authorization_path)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        require(os.name == 'posix' and self.root == AUTHORITY_ROOT
                and self.output in (RELEASE_OUTPUT_ROOT, RECOVERY_OUTPUT_ROOT),
                'budget authority and release output require canonical native roots')
        self.state_path = self.root / 'authority.json'
        self.lock_path = self.root / 'authority.lock'
        self.release_ledger = self.output / 'model-proxy/trial-ledger.json'
        self._fd = self._owner = None
        self._observe_only = self._reconcile_only = self._drain_only = False
        self._lease_guard = Lock()
        self._state_guard = RLock()
        self._parallel_authorization = None
        raw, authorization = read_json(self.authorization_path)
        require(isinstance(authorization, dict) and authorization.get('schema') in
                (AUTHORIZATION_V1, AUTHORIZATION_V2), 'budget authorization version invalid')
        self.legacy_project_gate = authorization['schema'] == AUTHORIZATION_V1
        self.issued_at = aware(authorization.get('issued_at'))
        rebind = authorization.get('release_runtime_rebind')
        if self.output == RECOVERY_OUTPUT_ROOT:
            require(not self.legacy_project_gate and isinstance(rebind, dict)
                    and set(rebind) == {'previous_release_runtime', 'previous_stop_sha256', 'previous_stop_bytes'}
                    and rebind['previous_release_runtime'] == str(RELEASE_OUTPUT_ROOT)
                    and isinstance(rebind['previous_stop_sha256'], str)
                    and SHA256.fullmatch(rebind['previous_stop_sha256'])
                    and type(rebind['previous_stop_bytes']) is int and rebind['previous_stop_bytes'] > 0,
                    'budget recovery runtime requires explicit prior STOP identity')
        else:
            require(rebind is None, 'budget runtime rebind must name the canonical recovery runtime')
        expected = {
            'authority_id': AUTHORITY_ID,
            'release_scope': RELEASE_SCOPE, 'combined_cap_cny': '120', 'release_cap_cny': '5',
            'legacy_cap_cny': '200', 'offpeak_only': True, 'authority_root': str(self.root),
            'release_runtime': str(self.output), 'project_ledger': str(PROJECT_LEDGER),
            'external_project_committed_cny': money(EXTERNAL_COMMITTED),
        }
        require(all(authorization.get(key) == value for key, value in expected.items())
                and authorization.get('offpeak_only') is True
                and isinstance(authorization.get('source_thread'), str) and authorization['source_thread'].strip()
                and self.issued_at <= aware(self.clock()),
                'budget authorization identity invalid')
        self.identity = {
            'schema': STATE_V1 if self.legacy_project_gate else STATE_V2, 'authority_id': AUTHORITY_ID,
            'authorization_sha256': sha(raw), 'release_ledger': str(self.release_ledger),
            'combined_cap_cny': '120', 'release_cap_cny': '5', 'project_cap_cny': '200',
        }
        if not self.legacy_project_gate:
            previous = authorization.get('previous_authorization_sha256')
            opening = authorization.get('legacy_opening')
            require(isinstance(previous, str) and SHA256.fullmatch(previous)
                    and authorization.get('legacy_project_policy') == FROZEN_OPENING_POLICY
                    and isinstance(opening, dict) and set(opening) == set(OPENING_AMOUNT_FIELDS + OPENING_IDENTITY_FIELDS)
                    and all(isinstance(opening[k], str) and SHA256.fullmatch(opening[k])
                            for k in ('ledger_sha256', 'records_sha256'))
                    and all(type(opening[k]) is int and opening[k] >= 0
                            for k in ('record_count', 'settled_count', 'unknown_count'))
                    and opening['record_count'] == opening['settled_count'] + opening['unknown_count'],
                    'budget legacy opening identity invalid')
            for key in OPENING_AMOUNT_FIELDS:
                amount(opening[key])
            del self.identity['project_cap_cny']
            self.identity.update(legacy_project_policy=FROZEN_OPENING_POLICY, historical_project_cap_cny='200',
                                 historical_external_project_committed_cny=money(EXTERNAL_COMMITTED),
                                 legacy_opening=opening, previous_authorization_sha256=previous)
            if rebind is not None:
                self.identity['release_runtime_rebind'] = rebind

    @staticmethod
    def _safe_owner(info, file_type):
        return file_type(info.st_mode) and info.st_uid == os.geteuid() and not (info.st_mode & 0o077)

    def _binding(self, fd):
        info = os.fstat(fd)
        require(self._safe_owner(info, stat.S_ISREG) and info.st_nlink == 1,
                'budget lock permissions or link count invalid')
        current = self.lock_path.lstat()
        require((info.st_dev, info.st_ino) == (current.st_dev, current.st_ino),
                'budget lock identity changed')
        return {'device': info.st_dev, 'inode': info.st_ino}

    @contextmanager
    def lease(self, owner=RELEASE_OWNER, *, successor_authorization_sha256=None,
              observe_only=False, reconcile_only=False, drain_only=False):
        import fcntl

        require(owner in (RELEASE_OWNER, RUNNER_OWNER), 'budget owner is invalid')
        require(type(drain_only) is bool and sum(map(bool,(observe_only,reconcile_only,drain_only))) <= 1
                and (not (reconcile_only or drain_only) or owner == RUNNER_OWNER),
                'budget lease mode is invalid')
        require(self._lease_guard.acquire(blocking=False), 'budget owner already holds a lease')
        fd = None
        evidence_token = None
        try:
            if not self.legacy_project_gate:
                require(os.path.lexists(self.state_path), 'v2 authority requires migration of the original native state')
            try:
                self.root.mkdir(mode=0o700, exist_ok=True)
                require(self._safe_owner(self.root.lstat(), stat.S_ISDIR), 'budget authority directory is not private')
                flags = os.O_RDWR | os.O_NOFOLLOW
                if not os.path.lexists(self.state_path):
                    require(owner == RELEASE_OWNER, 'budget owner requires explicit handoff')
                    flags |= os.O_CREAT
                fd = os.open(self.lock_path, flags, 0o600)
            except OSError:
                raise ReleaseBudgetBlocked('budget lock unavailable') from None
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise ReleaseBudgetBlocked('budget lease held by another writer') from None
            binding = self._binding(fd)
            if not os.path.lexists(self.state_path):
                require(not observe_only and not reconcile_only and not drain_only, 'budget authority has no state to inspect')
                require(not os.path.lexists(self.release_ledger), 'release ledger exists before authority claim')
                write_state(self.state_path, {**self.identity, 'lock': binding, 'owner': RELEASE_OWNER,
                            'release_claimed': False, 'handoff': None, 'runner_intents': {}})
            self._fd, self._owner = fd, owner
            self._observe_only, self._reconcile_only = observe_only, reconcile_only
            self._drain_only = drain_only
            evidence_token = _LEASE_EVIDENCE.set(dict(references={}, policies={}, collectors=[],
                mutable_paths={str(self.state_path), str(self.release_ledger), str(PROJECT_LEDGER)}))
            state = self._state()
            if owner == RUNNER_OWNER:
                require(state['handoff']['successor_authorization_sha256'] == successor_authorization_sha256,
                        'successor authorization identity mismatch')
            if self.legacy_project_gate:
                self._project_remaining()
            yield self
        finally:
            if evidence_token is not None:
                _LEASE_EVIDENCE.reset(evidence_token)
            with self._state_guard:
                self._fd = self._owner = None
                self._observe_only = self._reconcile_only = self._drain_only = False
                if fd is not None:
                    os.close(fd)
            self._lease_guard.release()

    def _state(self, expected_owner=None, *, allow_stop=False):
        require(self._fd is not None and (expected_owner is None or self._owner == expected_owner),
                'budget owner has no matching lease')
        require(allow_stop or self._observe_only or self._reconcile_only or self._drain_only
                or not os.path.lexists(self.root / 'STOP'), 'shared budget STOP is present')
        require(os.path.lexists(self.state_path) and self._safe_owner(self.state_path.lstat(), stat.S_ISREG),
                'budget authority state permissions invalid')
        _, state = read_json(self.state_path)
        require(isinstance(state, dict) and all(state.get(k) == v for k, v in self.identity.items())
                and state.get('lock') == self._binding(self._fd)
                and sha(read_json(self.authorization_path)[0]) == self.identity['authorization_sha256'],
                'budget authorization or lock identity changed')
        require(state.get('owner') == self._owner, 'budget owner requires explicit handoff')
        require(type(state.get('release_claimed')) is bool and isinstance(state.get('runner_intents'), dict)
                and ((self._owner == RUNNER_OWNER and isinstance(state.get('handoff'), dict))
                     or (self._owner == RELEASE_OWNER and state.get('handoff') is None and not state['runner_intents'])),
                'budget authority state invalid')
        if not self.legacy_project_gate:
            migration = state.get('migration')
            require(isinstance(migration, dict) and isinstance(migration.get('previous_state_sha256'), str)
                    and SHA256.fullmatch(migration['previous_state_sha256'])
                    and migration.get('previous_authorization_sha256') == self.identity['previous_authorization_sha256'],
                    'budget migration evidence invalid')
            self._check_prior_stop()
        return state

    def _check_prior_stop(self):
        rebind = self.identity.get('release_runtime_rebind')
        if rebind is None:
            return
        try:
            path = plain(RELEASE_OUTPUT_ROOT / 'STOP')
            require(path.is_file(), 'original release STOP is missing')
            raw = path.read_bytes()
        except OSError:
            raise ReleaseBudgetBlocked('original release STOP cannot be verified') from None
        require(len(raw) == rebind['previous_stop_bytes'] and sha(raw) == rebind['previous_stop_sha256'],
                'original release STOP identity changed')

    def _project_accounting(self):
        raw, data = read_json(PROJECT_LEDGER)
        require(isinstance(data, dict) and data.get('schema') == 'evident.budget.v1'
                and data.get('run_id') == PROJECT_RUN_ID and data.get('limit_cny') == 200
                and isinstance(data.get('records'), list), 'old project budget identity changed')
        records = data['records']
        require(len(records) >= PROJECT_BASELINE_COUNT
                and sha(encoded(records[:PROJECT_BASELINE_COUNT])) == PROJECT_BASELINE_SHA256,
                'historical project charges or unknown reserves changed')
        settled = held = Decimal(0)
        settled_count = 0
        identities = set()
        for row in records:
            require(isinstance(row, dict) and isinstance(row.get('id'), str) and row['id'] not in identities
                    and row.get('status') in ('settled', 'unsettled', 'reserved', 'unknown'),
                    'old project reservation record invalid')
            identities.add(row['id'])
            if row['status'] == 'settled':
                settled += amount(row.get('cost_cny'))
                settled_count += 1
            else:
                held += amount(row.get('reservation_cny'))
        return raw, records, settled_count, settled, held

    def _project_remaining(self):
        _, _, _, settled, held = self._project_accounting()
        return max(Decimal(0), PROJECT_CAP - EXTERNAL_COMMITTED - settled - held)

    def project_remaining(self):
        """Return gross release headroom. TrialProxy subtracts its own ledger once."""
        self._state(RELEASE_OWNER)
        return min(RELEASE_CAP, COMBINED_CAP, self._project_remaining()) if self.legacy_project_gate else RELEASE_CAP

    def legacy_account_commitments(self):
        state = self._state()
        if self.legacy_project_gate:
            return Decimal(0)
        # The frozen ledger lacks per-row account and debit confirmation. Keep
        # its unresolved amount against cash until authoritative attribution.
        return amount(state['legacy_opening']['unknown_reserved_cny'])

    def account_available(self, cash_cny):
        return max(Decimal(0), amount(cash_cny) - self.legacy_account_commitments())

    @exclusive_update
    def migrate_authorization(self, new_authorization_path, *, expected_state_sha256, expected_authorization_sha256):
        """Replace v1 policy under its original lease without replacing the authority or lock."""
        require(self.legacy_project_gate, 'budget authorization migration requires v1 authority')
        state = self._state()
        previous_raw, same_state = read_json(self.state_path)
        require(state == same_state and sha(previous_raw) == expected_state_sha256,
                'budget migration previous state identity mismatch')
        new_raw, new_auth = read_json(new_authorization_path)
        require(sha(new_raw) == expected_authorization_sha256 and isinstance(new_auth, dict)
                and isinstance(new_auth.get('release_runtime'), str),
                'budget migration authorization identity mismatch')
        upgraded = ReleaseBudget(self.root, new_auth['release_runtime'], new_authorization_path, clock=self.clock)
        require(not upgraded.legacy_project_gate
                and upgraded.identity['authorization_sha256'] == expected_authorization_sha256
                and upgraded.identity['previous_authorization_sha256'] == self.identity['authorization_sha256']
                and upgraded.issued_at >= self.issued_at,
                'budget migration authorization lineage mismatch')
        if upgraded.output != self.output:
            require(state['owner'] == RELEASE_OWNER and not state['release_claimed']
                    and not state['runner_intents'] and state['handoff'] is None
                    and self.output.is_dir() and {entry.name for entry in self.output.iterdir()} == {'STOP'}
                    and not os.path.lexists(upgraded.output),
                    'budget runtime rebind requires unclaimed original release and a fresh recovery path')
            upgraded._check_prior_stop()
        raw, records, settled_count, settled, held = self._project_accounting()
        opening = upgraded.identity['legacy_opening']
        observed = {'ledger_sha256': sha(raw), 'records_sha256': sha(encoded(records)),
                    'record_count': len(records), 'settled_count': settled_count,
                    'unknown_count': len(records) - settled_count}
        require(all(opening[k] == observed[k] for k in OPENING_IDENTITY_FIELDS)
                and amount(opening['settled_cny']) == settled and amount(opening['unknown_reserved_cny']) == held,
                'budget migration legacy opening does not match frozen ledger')
        release_spent, release_held, release_digest, _ = self._release_totals(state)
        runner_spent, runner_held = self._runner_totals(state)
        total = release_spent + release_held + runner_spent + runner_held
        require(total <= COMBINED_CAP, 'budget migration cannot reset the combined cap')
        receipt = {'previous_state_sha256': expected_state_sha256,
                   'previous_authorization_sha256': self.identity['authorization_sha256'],
                   'authorization_sha256': expected_authorization_sha256,
                   'release_ledger_sha256': release_digest, 'owner': state['owner'], 'lock': state['lock'],
                   'period_committed_cny': money(total), 'combined_remaining_cny': money(COMBINED_CAP - total),
                   'migrated_at': aware(self.clock()).isoformat()}
        if upgraded.output != self.output:
            receipt['release_runtime_rebind'] = upgraded.identity['release_runtime_rebind']
        del state['project_cap_cny']
        state.update(upgraded.identity, migration=receipt)
        write_state(self.state_path, state)
        return {**receipt, 'state_sha256': sha(encoded(state) + b'\n'), 'legacy_opening': opening}

    def require_release_window(self):
        require(offpeak_interval(aware(self.clock()), RELEASE_WINDOW_SECONDS),
                'release requires full offpeak arm window')

    @exclusive_update
    def trial_proxy(self, legacy, credential_loader, *, check_dispatch=None):
        state = self._state(RELEASE_OWNER)
        require(not state['release_claimed'] and not os.path.lexists(self.release_ledger),
                'release model bridge already claimed')
        self.require_release_window()
        require(self.output.is_dir() and self.output.lstat().st_uid == os.geteuid()
                and not os.path.lexists(self.output / 'model-proxy'),
                'release proxy path is not a fresh native directory')
        state['release_claimed'] = True
        write_state(self.state_path, state)

        def dispatch_guard():
            self._state(RELEASE_OWNER)
            if check_dispatch is not None:
                check_dispatch()

        return TrialProxy(self.release_ledger.parent, legacy, credential_loader, self.project_remaining,
                          peak_allowed=False, check_dispatch=dispatch_guard, clock=self.clock,
                          account_available=self.account_available, durable_send_intent=not self.legacy_project_gate)

    def _release_totals(self, state):
        if not os.path.lexists(self.release_ledger):
            require(state['handoff'] is None, 'sealed release ledger disappeared')
            return Decimal(0), Decimal(0), None, False
        raw, data = read_json(self.release_ledger)
        digest = sha(raw)
        require(state['release_claimed'] and (state['handoff'] is None or
                state['handoff'].get('release_ledger_sha256') == digest), 'release ledger identity changed')
        require(isinstance(data, dict) and data.get('schema') == 'evidence-had-trial-ledger.1'
                and data.get('limit_cny') == '10' and data.get('peak_allowed') is False
                and data.get('simulation_only') is False and data.get('requested_model') == MODEL
                and data.get('model_version') == MODEL_VERSION and isinstance(data.get('arms'), dict)
                and isinstance(data.get('intents'), dict), 'release ledger incompatible with offpeak authority')
        spent = held = Decimal(0)
        stopped = data.get('halt_reason') is not None
        for row in data['arms'].values():
            require(row.get('status') in ('active', 'ended'), 'release arm status invalid')
            stopped |= row['status'] == 'active'
        for key, row in data['intents'].items():
            require(SHA256.fullmatch(key) and row.get('arm') in data['arms']
                    and row.get('status') in ('reserved', 'sending', 'unknown', 'settled', 'canceled')
                    and amount(row.get('reserve_cny')) == RESERVE_CNY, 'release intent invalid')
            if row['status'] == 'settled':
                tier = row.get('settlement_tier')
                charge = amount(row.get('actual_cny'))
                require(tier in ('peak', 'off_peak') and charge <= RESERVE_CNY
                        and charge == _charge(valid_usage(row.get('usage'), 16000), tier),
                        'release settlement invalid')
                spent += charge
                stopped |= tier != 'off_peak'
            elif row['status'] == 'canceled':
                require(row.get('cancel_reason') == 'no_durable_send_intent' and 'send_intent_at' not in row,
                        'release cancellation evidence invalid')
            else:
                held += RESERVE_CNY
        require(spent + held <= RELEASE_CAP, 'release subcap exceeded')
        return spent, held, digest, stopped

    @staticmethod
    def _runner_totals(state):
        spent = held = Decimal(0)
        for key, row in state['runner_intents'].items():
            require(SHA256.fullmatch(key) and row.get('status') in ('reserved', 'sending', 'unknown', 'settled', 'canceled')
                    and amount(row.get('reserve_cny')) == RESERVE_CNY, 'runner intent invalid')
            intent = row.get('intent')
            if intent is not None:
                ReleaseBudget._check_runner_intent(key, intent)
            if row['status'] in ('sending', 'canceled'):
                require(intent is not None, 'runner transaction intent is missing')
            if row['status'] == 'settled':
                charge = amount(row.get('actual_cny'))
                require(charge <= RESERVE_CNY and isinstance(row.get('response_sha256'), str)
                        and SHA256.fullmatch(row['response_sha256'])
                        and charge == _charge(valid_usage(row.get('usage'),
                                                         intent['output_token_limit'] if intent else 16000), 'off_peak'),
                        'runner settlement invalid')
                spent += charge
            elif row['status'] != 'canceled':
                held += RESERVE_CNY
        return spent, held

    @staticmethod
    def _check_runner_intent(key, intent):
        fields = {'id', 'period_id', 'scope', 'status', 'stage_sha256', 'request_key',
                  'payload_sha256', 'input_token_upper_bound', 'output_token_limit', 'reservation_cny', 'cost_cny'}
        require(isinstance(intent, dict) and set(intent) == fields and intent['id'] == key
                and isinstance(intent['period_id'], str) and intent['period_id']
                and intent['scope'] == RUNNER_OWNER and intent['status'] == 'reserved'
                and all(isinstance(intent[field], str) and SHA256.fullmatch(intent[field])
                        for field in ('stage_sha256', 'payload_sha256'))
                and type(intent['request_key']) is int and intent['request_key'] > 0
                and type(intent['input_token_upper_bound']) is int
                and 0 < intent['input_token_upper_bound'] <= 1048576
                and type(intent['output_token_limit']) is int and 0 < intent['output_token_limit'] <= 16000
                and amount(intent['reservation_cny']) == RESERVE_CNY and intent['cost_cny'] is None
                and sha(encoded({field: intent[field] for field in ('period_id', 'stage_sha256', 'request_key')})) == key,
                'runner transaction identity invalid')

    def runner_records(self):
        state = self._state(RUNNER_OWNER)
        self._runner_totals(state)
        return state['runner_intents']

    def release_records(self):
        state = self._state()
        _, _, digest, _ = self._release_totals(state)
        if digest is None:
            return {}
        raw, data = read_json(self.release_ledger)
        require(sha(raw) == digest, 'release ledger changed during observation')
        return data['intents']

    def snapshot(self):
        state = self._state()
        release_spent, release_held, digest, stopped = self._release_totals(state)
        runner_spent, runner_held = self._runner_totals(state)
        isolations = self._validated_runner_isolations(state)
        quarantined = [key for key in isolations if state['runner_intents'][key]['status'] == 'unknown']
        quarantined_amount = sum((amount(state['runner_intents'][key]['reserve_cny']) for key in quarantined), Decimal(0))
        blocking = runner_held - quarantined_amount + release_held
        total = release_spent + release_held + runner_spent + runner_held
        cap = self._effective_combined_cap(state)
        require(total <= cap, 'combined budget exceeded')
        result = {
            'authority_id': AUTHORITY_ID, 'owner': state['owner'], 'release_ledger_sha256': digest,
            'release_spent_cny': money(release_spent), 'release_reserved_cny': money(release_held),
            'runner_spent_cny': money(runner_spent), 'runner_reserved_cny': money(runner_held),
            'combined_remaining_cny': money(cap - total),
            'effective_combined_cap_cny': money(cap),
            'effective_runner_cap_cny': money(cap - release_spent - release_held),
            'budget_cap_amendment': state.get('budget_cap_amendment', {}).get('authorization'),
            'project_remaining_cny': (money(max(Decimal(0), self._project_remaining() - total))
                                      if self.legacy_project_gate else None),
            'halted': bool(stopped or blocking),
            'quarantined_unknown_cny': money(quarantined_amount),
            'blocking_unresolved_cny': money(blocking),
            'quarantined_unknown_intent_ids': sorted(quarantined),
            'quarantined_case_ids': sorted({record['case_id'] for record in isolations.values()}),
            'runner_unknown_isolations': {key: record['receipt'] for key, record in isolations.items()},
        }
        if not self.legacy_project_gate:
            result.update(legacy_project_gate_active=False, legacy_opening=state['legacy_opening'],
                          historical_external_project_committed_cny=state['historical_external_project_committed_cny'],
                          budget_policy_version=2)
        result.update(self._parallel_snapshot(state, stopped, quarantined))
        return result

    @lease_immutable_policy
    def _parallel_policy(self, reference, state, *, historical=False):
        _, policy = read_json(checked_reference(reference))
        expected = dict(schema=PARALLEL_AUTH_SCHEMA, scope='two_case_same_native_authority',
            explicit_human_authorization=True, max_slots=2, authority_id=AUTHORITY_ID,
            period_id=INCREMENTAL_PERIOD, authority_lock=str(self.lock_path),
            successor_grant_sha256=state['handoff']['successor_authorization_sha256'],
            native_authorization_sha256=self.identity['authorization_sha256'], effective_combined_cap_cny='200')
        require(not self.legacy_project_gate and all(policy.get(k) == v for k,v in expected.items())
                and policy.get('explicit_human_authorization') is True and type(policy.get('max_slots')) is int
                and self.issued_at <= aware(policy.get('issued_at')) <= aware(self.clock()),
                'parallel authorization identity invalid')
        require(historical or checked_reference(policy['native_writer']) == Path(__file__).resolve(),
                'parallel native writer changed')
        checked_reference(policy['native_writer'])
        require((policy.get('execution_mode') is None and policy.get('max_active_cases') is None)
                or (policy.get('execution_mode')=='serial' and type(policy.get('max_active_cases')) is int and policy['max_active_cases']==1),
                'parallel serial execution profile invalid')
        for key in ('scheduler_module', 'gateway', 'code_review', 'authorization_evidence'):
            checked_reference(policy[key])
        predecessor = policy.get('predecessor_native_writer')
        if predecessor is not None:
            checked_reference(predecessor)
        require(policy.get('budget_amendment') == state.get('budget_cap_amendment', {}).get('authorization'),
                'parallel original budget amendment changed')
        _, collection = read_json(checked_reference(policy['collection']))
        ids = collection.get('fixed_case_ids')
        require(collection.get('fixed_denominator') == 200 and isinstance(ids,list)
                and len(ids) == len(set(ids)) == 200, 'parallel fixed200 collection changed')
        freeze_set = policy.get('freeze_set')
        require(isinstance(freeze_set,list) and len(freeze_set) == 2
                and len(collection.get('partitions',[])) == 2, 'parallel two frozen partitions required')
        sources = {}
        for reference in freeze_set:
            _, freeze = read_json(checked_reference(reference)); config = freeze['config']
            require(freeze.get('simulation') is False and config.get('model') == policy.get('model')
                    and config.get('agent',{}).get('zip',{}).get('sha256') == policy.get('agent_zip_sha256')
                    and SHA256.fullmatch(str(policy.get('agent_zip_sha256',''))), 'parallel frozen execution changed')
            _, period = read_json(checked_reference(config['budget']['period_authorization']))
            require(SHA256.fullmatch(str(policy.get('account_identity_sha256','')))
                    and period.get('account_identity_sha256') == policy['account_identity_sha256']
                    and period.get('authority_id') == AUTHORITY_ID and period.get('period_id') == INCREMENTAL_PERIOD
                    and period.get('authority_lock') == str(self.lock_path), 'parallel account binding changed')
            part = [p for p in collection['partitions'] if p.get('freeze') == reference]
            require(len(part) == 1 and part[0]['case_ids'] == [c['case_id'] for c in config['cases']],
                    'parallel frozen partition roster changed')
            for case in config['cases']:
                require(case['case_id'] not in sources, 'parallel partition case duplicated')
                sources[case['case_id']] = (reference, config, case)
        require(set(sources) == set(ids), 'parallel fixed200 roster incomplete')
        targets = policy.get('explicit_unknown_isolation_targets', [])
        require(isinstance(targets,list) and len(targets) <= 200,
                'parallel explicit isolation targets invalid')
        seen = {key:set() for key in ('intent_id','task_id','case_id','request_sha256')}
        for target in targets:
            require(isinstance(target,dict) and set(target) == set(ISOLATION_TARGET)
                    and isinstance(target.get('case_id'),str) and target['case_id'] in sources
                    and isinstance(target.get('task_id'),str) and re.fullmatch(r'[0-9a-f]{32}',target['task_id'])
                    and all(isinstance(target.get(key),str) and SHA256.fullmatch(target[key]) for key in
                            ('intent_id','freeze_sha256','request_sha256'))
                    and target['freeze_sha256'] == sources[target['case_id']][0]['sha256'],
                    'parallel explicit isolation target identity invalid')
            for key,values in seen.items():
                require(target[key] not in values, 'parallel explicit isolation target duplicated')
                values.add(target[key])
        return policy, sources

    def _parallel_history_policies(self, policy, state):
        references=policy.get('historical_parallel_authorizations',[])
        require(isinstance(references,list) and len(references)<=16,'parallel historical source proofs invalid')
        result={}
        common=('authority_id','period_id','authority_lock','successor_grant_sha256','native_authorization_sha256',
                'effective_combined_cap_cny','budget_amendment','model','agent_zip_sha256','account_identity_sha256',
                'collection','freeze_set','max_slots','agent_total_seconds')
        for reference in references:
            key=sha(encoded(reference))
            require(key not in result and reference!=self._parallel_authorization,'parallel historical source proof duplicated')
            old,_=self._parallel_policy(reference,state,historical=True)
            require(policy.get('agent_total_seconds')==old.get('agent_total_seconds')==1200
                    and all(old.get(k)==policy.get(k) for k in common)
                    and (1 if policy.get('execution_mode')=='serial' else 2)<=(1 if old.get('execution_mode')=='serial' else 2)
                    and all(target in policy.get('explicit_unknown_isolation_targets',[])
                            for target in old.get('explicit_unknown_isolation_targets',[])),
                    'parallel historical financial execution contract changed')
            result[key]=(reference,old)
        return result

    def _registered_parallel_policy(self, reference, state):
        if self._parallel_authorization is None or reference==self._parallel_authorization:
            return self._parallel_policy(reference,state)
        current,_=self._parallel_policy(self._parallel_authorization,state)
        old=self._parallel_history_policies(current,state).get(sha(encoded(reference)))
        require(old is not None and old[0]==reference,'parallel registration source is not explicitly historical')
        return self._parallel_policy(reference,state,historical=True)

    def _parallel_source_history(self, registration, state):
        history=registration.get('source_history',[])
        require(isinstance(history,list) and len(history)<=16,'parallel source history invalid')
        require(not registration.get('source_recovery') or (history and history[-1]==registration['source_recovery']),
                'parallel source history recovery anchor changed')
        retired=[]
        for ordinal,reference in enumerate(history):
            _,receipt=read_json(checked_reference(reference))
            _,proof=read_json(checked_reference(receipt['recovery']))
            _,before=read_json(checked_reference(receipt['before_state']))
            unknown=receipt.get('schema')=='buildbench-parallel-source-recovery-receipt-v2'
            excluded=('parallel_admission','runner_unknown_isolations') if unknown else ('parallel_admission',)
            require((receipt.get('schema'),proof.get('schema')) in (
                        ('buildbench-parallel-source-recovery-receipt-v1','buildbench-parallel-source-recovery-v1'),
                        ('buildbench-parallel-source-recovery-receipt-v2','buildbench-parallel-unknown-case-recovery-v1'))
                    and receipt['before_state']['sha256']==proof.get('prior_state_sha256')
                    and receipt.get('old_authorization')==proof.get('old_authorization')
                    and receipt.get('new_authorization')==proof.get('new_authorization')
                    and receipt.get('old_registration')==before.get('parallel_admission')
                    and receipt['old_registration']['authorization']==receipt['old_authorization']
                    and receipt['old_registration'].get('source_history',[])==history[:ordinal]
                    and sha(encoded({k:v for k,v in before.items() if k not in excluded}))==receipt.get('financial_state_sha256'),
                    'parallel source recovery history changed')
            self._registered_parallel_policy(receipt['old_authorization'],state)
            self._registered_parallel_policy(receipt['new_authorization'],state)
            oldclaims=receipt['old_registration']['claims']
            active={k:r for k,r in oldclaims.items() if r['status']=='active'}
            if unknown:
                target=proof['target'];key=target['claim_id']
                require(receipt.get('disposition')=='quarantined_unknown' and receipt.get('target')==target
                        and set(active)==set(receipt.get('quarantined_unknown',{}))=={key},
                        'parallel quarantined claim set changed')
                entry=receipt['quarantined_unknown'][key];standard_ref=receipt['standard_isolation_receipt']
                _,standard=read_json(checked_reference(standard_ref))
                require(entry.get('status')=='quarantined_unknown' and entry.get('original')==active[key]
                        and entry.get('recovery_authorization')==receipt['recovery']
                        and entry.get('standard_isolation_receipt')==standard_ref
                        and standard.get('schema')==ISOLATION_RECEIPT_SCHEMA
                        and standard.get('authorization')==proof['isolation_authorization']
                        and standard.get('before_state')==receipt['before_state']
                        and standard.get('request_record_sha256')==sha(encoded(before['runner_intents'][target['intent_id']]))
                        and state.get('runner_unknown_isolations',{}).get(target['intent_id'],{}).get('receipt')==standard_ref
                        and receipt.get('previous_isolations_sha256')==sha(encoded(before.get('runner_unknown_isolations',{})))
                        and all(state['runner_unknown_isolations'].get(k)==v for k,v in before.get('runner_unknown_isolations',{}).items()),
                        'parallel quarantine isolation archive changed')
            else:
                require(set(receipt.get('retired_unstarted',{}))==set(active)
                        and set(proof.get('retired_claims',{}))==set(active),'parallel retired claim set changed')
                for key,row in active.items():
                    entry=receipt['retired_unstarted'][key]
                    require(entry.get('status')=='retired_unstarted' and entry.get('original')==row
                            and entry.get('evidence')==proof['retired_claims'][key], 'parallel retired claim archive changed')
            for row in oldclaims.values():
                _,claim=read_json(checked_reference(row['claim_ref']))
                require(claim==row['claim'] and claim['request_sha256']==sha(encoded(row['stage_request'])),
                        'parallel historical claim identity changed')
                retired.append(row)
        require(not history or receipt['new_authorization']==registration['authorization'],
                'parallel source history current authorization changed')
        return retired

    def _parallel_lineage(self, reference):
        """Only an explicit new source authorization may read an old immutable writer's receipts."""
        require(self._parallel_authorization is not None, 'budget prior writer requires parallel source lineage')
        state = self._state(RUNNER_OWNER)
        policy, _ = self._parallel_policy(self._parallel_authorization, state)
        histories=self._parallel_history_policies(policy,state)
        predecessor=policy.get('predecessor_native_writer')
        allowed=[predecessor,policy['native_writer']]+[p['native_writer'] for _,p in histories.values()]
        require(reference in allowed,'budget predecessor native writer changed')
        checked_reference(reference)
        _, cap = read_json(checked_reference(state['budget_cap_amendment']['authorization']))
        require(cap['native_writer'] == predecessor, 'parallel predecessor differs from original cap writer')
        for record in state.get('runner_unknown_isolations',{}).values():
            _, isolation = read_json(checked_reference(record['authorization']))
            require(isolation['native_writer'] in allowed,
                    'parallel isolation writer is outside exact source lineage')
            checked_reference(isolation['native_writer'])

    @staticmethod
    def _live_process(identity, *, current=False):
        require(isinstance(identity,dict) and set(identity) == {'pid','proc_start_ticks','boot_id'}
                and type(identity.get('pid')) is int and type(identity.get('proc_start_ticks')) is int
                and identity['proc_start_ticks'] > 0 and isinstance(identity.get('boot_id'),str)
                and identity['boot_id'], 'parallel process proof invalid')
        require(process_identity(identity['pid']) == identity
                and (not current or process_identity() == identity), 'parallel process ownership changed')

    def _parallel_registration(self, state, *, live=True):
        registration = state.get('parallel_admission')
        require(isinstance(registration,dict), 'parallel scheduler is not registered')
        registered_policy,_=self._registered_parallel_policy(registration['authorization'], state)
        scheduler = registration['scheduler']
        identity = {k:scheduler[k] for k in ('pid','proc_start_ticks','boot_id')}
        require(scheduler.get('scheduler_id') == sha(encoded(dict(
            authorization_sha256=registration['authorization']['sha256'], **identity))),
            'parallel scheduler identity changed')
        if live:
            self._live_process(identity)
        history=registration.get('scheduler_history',[])
        require(isinstance(history,list) and type(registration.get('owner_epoch',0)) is int
                and registration.get('owner_epoch',0)==len(history), 'parallel owner epoch changed')
        scheduler_ids={scheduler['scheduler_id']}
        for index,entry in enumerate(history):
            old=entry['scheduler'];_, recovery=read_json(checked_reference(entry['recovery']))
            following=history[index+1]['scheduler'] if index+1<len(history) else scheduler
            require(old['scheduler_id'] not in scheduler_ids and recovery.get('schema')=='buildbench-runner-parallel-owner-recovery-v1'
                    and recovery.get('authorization')==registration['authorization']
                    and recovery.get('old_scheduler')==old and recovery.get('new_scheduler')==following
                    and recovery.get('prior_registration_sha256')==entry['prior_registration_sha256'],
                    'parallel scheduler history changed')
            scheduler_ids.add(old['scheduler_id'])
        require(isinstance(registration.get('claims'),dict), 'parallel claims registry invalid')
        retired=self._parallel_source_history(registration,state)
        slots = set(); workers = set()
        cases={r['claim']['case_id'] for r in retired};tasks={r['claim']['task_id'] for r in retired}
        requests={r['claim']['request_sha256'] for r in retired}
        for key,row in registration['claims'].items():
            claim = row.get('claim',{})
            require(row.get('status') in ('active','closed') and key == claim.get('claim_id')
                    and claim.get('schema') == PARALLEL_CLAIM_SCHEMA
                    and key == sha(encoded({k:v for k,v in claim.items() if k!='claim_id'}))
                    and claim.get('scheduler_id') in scheduler_ids
                    and claim.get('authorization_sha256') == registration['authorization']['sha256']
                    and type(claim.get('slot')) is int and claim['slot'] in (0,1),
                    'parallel claim registry identity changed')
            _, saved = read_json(checked_reference(row['claim_ref']))
            require(saved == claim and claim['request_sha256'] == sha(encoded(row['stage_request']))
                    and all(claim[k] == row['stage_request'][k] for k in
                            ('experiment_id','freeze_sha256','case_id','task_id')), 'parallel claim registry binding changed')
            require(claim['case_id'] not in cases and claim['task_id'] not in tasks
                    and claim['request_sha256'] not in requests, 'parallel duplicate stage registry')
            cases.add(claim['case_id']); tasks.add(claim['task_id']); requests.add(claim['request_sha256'])
            if row['status'] == 'active':
                require(registered_policy.get('execution_mode')!='serial' or (claim['slot']==0 and not slots),
                        'serial registration exceeds one active slot0')
                require(claim['scheduler_id']==scheduler['scheduler_id'], 'parallel active claim belongs to prior owner')
                worker = encoded(claim['worker'])
                require(claim['slot'] not in slots and worker not in workers,
                        'parallel slot or worker registry duplicated')
                slots.add(claim['slot']); workers.add(worker)
        return registration

    def observe_parallel_registration(self, authorization_ref):
        """Read a dead parent's original registry under an explicitly verified source lineage."""
        previous=self._parallel_authorization;self._parallel_authorization=deepcopy(authorization_ref)
        try:
            state=self._state(RUNNER_OWNER,allow_stop=True)
            self._parallel_policy(authorization_ref,state)
            if state.get('parallel_admission') is not None:
                require(state['parallel_admission'].get('authorization')==authorization_ref,
                        'parallel observation authorization changed')
                self._parallel_registration(state,live=False)
            return self.snapshot()
        except Exception:
            self._parallel_authorization=previous
            raise

    def bind_parallel_claims(self, authorization_ref, scheduler_identity):
        """First bind registers one central process; worker rebinds are read-only and idempotent."""
        require(not self._drain_only, 'parallel bind is forbidden in drain lease')
        previous = self._parallel_authorization
        self._parallel_authorization = deepcopy(authorization_ref)
        try:
            state = self._state(RUNNER_OWNER)
            self._parallel_policy(authorization_ref, state)
            require(self._effective_combined_cap(state) == AMENDED_COMBINED_CAP,
                    'parallel requires original amended cap200')
            scheduler = deepcopy(scheduler_identity)
            identity = {k:scheduler[k] for k in ('pid','proc_start_ticks','boot_id')}
            self._live_process(identity)
            require(scheduler.get('scheduler_id') == sha(encoded(dict(
                authorization_sha256=authorization_ref['sha256'], **identity))), 'parallel scheduler binding changed')
            existing = state.get('parallel_admission')
            if existing is not None:
                require(existing['authorization'] == authorization_ref and existing['scheduler'] == scheduler,
                        'parallel scheduler replacement requires explicit recovery')
                registration = self._parallel_registration(state)
                current = process_identity()
                require(current == identity or any(r['status'] == 'active' and r['claim']['worker'] == current
                        for r in registration['claims'].values()), 'parallel bind caller is not registered')
                return deepcopy(registration)
            require(not self._observe_only and not self._reconcile_only, 'parallel registration requires writer lease')
            self._live_process(identity, current=True)
            require(not self.snapshot()['halted'], 'parallel registration requires quiescent accounting')
            registration = dict(authorization=deepcopy(authorization_ref), scheduler=scheduler, claims={})
            state['parallel_admission'] = registration
            write_state(self.state_path, state)
            return deepcopy(registration)
        except Exception:
            self._parallel_authorization = previous
            raise

    def _parallel_stage(self, request, policy_sources):
        required = {'schema','experiment_id','freeze_sha256','case_id','round','stage','original_sha256',
                    'input_candidate_sha256','previous_candidate','feedback','history','agent_total_seconds','task_id'}
        require(isinstance(request,dict) and set(request) == required and request.get('case_id') in policy_sources,
                'parallel stage is not in frozen R1 roster')
        freeze, config, case = policy_sources[request['case_id']]
        require(request['schema'] == 'buildbench-validation-stage-request-v1' and request['stage'] == 'agent'
                and type(request['round']) is int and request['round'] == 1
                and request['experiment_id'] == config['experiment_id'] and request['freeze_sha256'] == freeze['sha256']
                and request['original_sha256'] == case['original_sha256'] == request['input_candidate_sha256']
                and request['previous_candidate'] is None and request['feedback'] is None and request['history'] == []
                and request['agent_total_seconds'] == 1200
                and request['task_id'] == sha(encoded({k:v for k,v in request.items() if k!='task_id'}))[:32],
                'parallel stage request identity changed')

    @exclusive_update
    def claim_runner_stage(self, slot, stage_request, worker_identity, *, scheduler_id):
        state = self._state(RUNNER_OWNER); registration = self._parallel_registration(state)
        scheduler = registration['scheduler']
        self._live_process({k:scheduler[k] for k in ('pid','proc_start_ticks','boot_id')}, current=True)
        require(scheduler_id == scheduler['scheduler_id'] and type(slot) is int and slot in (0,1),
                'parallel scheduler or slot invalid')
        policy, sources = self._parallel_policy(registration['authorization'], state)
        require(policy.get('execution_mode')!='serial' or (slot==0 and not any(r['status']=='active' for r in registration['claims'].values())),
                'serial admission permits only one active case in slot0')
        self._parallel_stage(stage_request, sources)
        require(not any(old['claim']['case_id']==stage_request['case_id'] or old['claim']['task_id']==stage_request['task_id']
                        or old['claim']['request_sha256']==sha(encoded(stage_request))
                        for old in self._parallel_source_history(registration,state)),
                'parallel retired historical stage cannot be claimed again')
        self._live_process(worker_identity)
        require(worker_identity['pid'] != scheduler['pid'], 'parallel worker must be an independent process')
        for row in registration['claims'].values():
            old = row['claim']
            require(all(old[k] != value for k,value in (
                ('case_id',stage_request['case_id']), ('task_id',stage_request['task_id']),
                ('request_sha256',sha(encoded(stage_request))))), 'parallel stage already claimed')
            require(row['status'] != 'active' or (old['slot'] != slot and old['worker'] != worker_identity),
                    'parallel slot or worker already active')
        require(not any(r.get('intent',{}).get('stage_sha256') == sha(encoded(stage_request))
                        for r in state['runner_intents'].values()), 'parallel stage already has model history')
        require(self.snapshot()['parallel_dispatch_allowed'], 'parallel accounting remains unresolved')
        claim = dict(schema=PARALLEL_CLAIM_SCHEMA, slot=slot, scheduler_id=scheduler_id,
            authorization_sha256=registration['authorization']['sha256'],
            **{k:stage_request[k] for k in ('experiment_id','freeze_sha256','case_id','task_id')},
            request_sha256=sha(encoded(stage_request)), worker=deepcopy(worker_identity))
        claim['claim_id'] = sha(encoded(claim))
        directory = self.root/'parallel-claims'; directory.mkdir(mode=0o700,exist_ok=True)
        require(self._safe_owner(directory.lstat(),stat.S_ISDIR) and not directory.is_symlink(),
                'parallel claim directory is not private')
        path = directory/(claim['claim_id']+'.json')
        require(not os.path.lexists(path), 'parallel claim evidence already exists')
        with path.open('xb') as stream:
            stream.write(encoded(claim)+b'\n'); stream.flush(); os.fsync(stream.fileno())
        path.chmod(0o600)
        reference = file_reference(path)
        registration['claims'][claim['claim_id']] = dict(claim=claim, claim_ref=reference,
                                                        status='active', stage_request=deepcopy(stage_request))
        write_state(self.state_path,state)
        return reference

    def _checked_parallel_claim(self, state, reference, request=None, *, worker=False, live=True):
        registration = self._parallel_registration(state, live=live)
        _, claim = read_json(checked_reference(reference))
        row = registration['claims'].get(claim.get('claim_id'))
        require(isinstance(row,dict) and row.get('claim_ref') == reference and row.get('claim') == claim
                and row.get('status') == 'active' and claim.get('schema') == PARALLEL_CLAIM_SCHEMA
                and claim['claim_id'] == sha(encoded({k:v for k,v in claim.items() if k!='claim_id'}))
                and claim['scheduler_id'] == registration['scheduler']['scheduler_id']
                and claim['authorization_sha256'] == registration['authorization']['sha256'],
                'parallel claim is not registered active')
        _, sources = self._parallel_policy(registration['authorization'],state)
        self._parallel_stage(row['stage_request'],sources)
        require(claim['request_sha256'] == sha(encoded(row['stage_request'])) and all(
            claim[k] == row['stage_request'][k] for k in ('experiment_id','freeze_sha256','case_id','task_id'))
            and (request is None or request == row['stage_request']), 'parallel claim stage changed')
        if live or worker:
            self._live_process(claim['worker'],current=worker)
        return claim

    def validate_runner_claim(self, parallel_claim, stage_request):
        state = self._state(RUNNER_OWNER)
        require(not os.path.lexists(self.root/'STOP'), 'parallel claim dispatch is stopped')
        return deepcopy(self._checked_parallel_claim(state,parallel_claim,stage_request,worker=True))

    @staticmethod
    def _account_wait_state(registration):
        value = registration.get('account_wait',dict(schema='buildbench-parallel-account-wait-v1',status='ready',
            epoch=0,code=None,retryable=True,next_probe_after=None,diagnostic_ref=None,probes={},
            probe_owner=None,resume_observation=None))
        require(value.get('schema') == 'buildbench-parallel-account-wait-v1'
                and value.get('status') in ('ready','waiting','probing','blocked')
                and type(value.get('epoch')) is int and value['epoch'] >= 0
                and isinstance(value.get('probes'),dict), 'parallel account state invalid')
        return deepcopy(value)

    def _account_actor(self, state, parallel_claim, *, live=True):
        if parallel_claim is not None:
            claim = self._checked_parallel_claim(state,parallel_claim,worker=True,live=live)
            return claim['claim_id'],claim['worker']
        registration = self._parallel_registration(state,live=live)
        actor = {k:registration['scheduler'][k] for k in ('pid','proc_start_ticks','boot_id')}
        self._live_process(actor,current=True)
        return None,actor

    def require_account_ready(self, *, parallel_claim=None):
        state = self._state(RUNNER_OWNER); self._account_actor(state,parallel_claim)
        value = self._account_wait_state(state['parallel_admission'])
        if value['status'] != 'ready':
            raise ParallelAccountWait(value,aware(self.clock()))
        return value

    @exclusive_update
    def begin_account_probe(self, *, parallel_claim=None):
        """Grant a GET-only epoch token; no lock or money reservation survives this transaction."""
        state = self._state(RUNNER_OWNER); claim_id,actor = self._account_actor(state,parallel_claim)
        registration = state['parallel_admission']; value = self._account_wait_state(registration)
        now = aware(self.clock())
        if value['status'] == 'blocked' or value['status'] == 'probing' or (
                value['status'] == 'waiting' and (value['next_probe_after'] is None
                                               or now < aware(value['next_probe_after']))):
            raise ParallelAccountWait(value,now)
        require(not any(p['worker'] == actor for p in value['probes'].values()),
                'parallel caller already owns an account probe')
        probe = dict(epoch=value['epoch'],claim_id=claim_id,worker=deepcopy(actor),started_at=now.isoformat())
        probe_id = sha(encoded(dict(**probe,nonce=os.urandom(16).hex())))
        value['probes'][probe_id] = probe
        if value['status'] != 'ready':
            value.update(status='probing',probe_owner=probe_id)
        registration['account_wait'] = value; write_state(self.state_path,state)
        return dict(probe_id=probe_id,epoch=probe['epoch'],started_at=probe['started_at'])

    @exclusive_update
    def cancel_account_probe(self, probe_id, *, parallel_claim=None):
        """Consume an unused GET token without clearing any pause or advancing its epoch."""
        state=self._state(RUNNER_OWNER,allow_stop=True)
        claim_id,actor=self._account_actor(state,parallel_claim,live=False)
        registration=state['parallel_admission'];value=self._account_wait_state(registration)
        probe=value['probes'].get(probe_id)
        if probe is None:
            return deepcopy(value)
        require(probe['worker']==actor and probe['claim_id']==claim_id,'parallel account probe cancel ownership changed')
        del value['probes'][probe_id]
        if value.get('probe_owner')==probe_id:
            value['probe_owner']=None
            if value['status']=='probing':value['status']='waiting'
        registration['account_wait']=value;write_state(self.state_path,state)
        return deepcopy(value)

    @staticmethod
    def _pause_account_value(value, diagnostic, now, probe_id=None):
        code = diagnostic.get('code',diagnostic.get('reason'))
        require(isinstance(code,str) and re.fullmatch(r'runner_account_[a-z0-9_]+',code)
                and type(diagnostic.get('retryable')) is bool, 'parallel account diagnostic invalid')
        seconds = diagnostic.get('retry_after_seconds',0)
        require(type(seconds) in (int,float) and math.isfinite(seconds) and seconds >= 0,
                'parallel account retry hint invalid')
        if probe_id is not None:
            value['probes'].pop(probe_id,None)
        permanent = value['status'] == 'blocked' or not diagnostic['retryable']
        if value['status'] == 'blocked':
            code, reference = value['code'],value['diagnostic_ref']
        else:
            reference = diagnostic.get('diagnostic_ref')
        due = now+timedelta(seconds=seconds)
        if value.get('next_probe_after'):
            due = max(due,aware(value['next_probe_after']))
        value.update(status='blocked' if permanent else 'waiting',epoch=value['epoch']+1,code=code,
            retryable=not permanent,next_probe_after=None if permanent else due.isoformat(),
            diagnostic_ref=reference,probe_owner=None)
        return value

    @exclusive_update
    def record_account_wait(self, diagnostic, *, parallel_claim=None, probe_id=None):
        state = self._state(RUNNER_OWNER,allow_stop=True)
        claim_id,actor = self._account_actor(state,parallel_claim,live=False)
        registration = state['parallel_admission']; value = self._account_wait_state(registration)
        if probe_id is not None:
            probe = value['probes'].get(probe_id)
            require(isinstance(probe,dict) and probe['worker'] == actor and probe['claim_id'] == claim_id,
                    'parallel account failure probe ownership changed')
        reference = diagnostic.get('diagnostic_ref')
        if reference is not None:
            path = checked_reference(reference)
            require(path.is_relative_to(self.root) and self._safe_owner(path.lstat(),stat.S_ISREG),
                    'parallel account diagnostic is not private native evidence')
            _, evidence = read_json(path)
            require(evidence.get('schema') == 'buildbench-account-admission-diagnostic-v1'
                    and evidence.get('code') == diagnostic.get('code')
                    and evidence.get('retryable') == diagnostic.get('retryable'),
                    'parallel account diagnostic binding changed')
        value = self._pause_account_value(value,diagnostic,aware(self.clock()),probe_id)
        registration['account_wait'] = value; write_state(self.state_path,state)
        return deepcopy(value)

    def _all_account_commitments(self, state):
        release_spent,release_held,_,_ = self._release_totals(state)
        runner_spent,runner_held = self._runner_totals(state)
        return self.legacy_account_commitments()+release_spent+release_held+runner_spent+runner_held

    @exclusive_update
    def resume_account(self, expected_epoch, fresh_account, *, parallel_claim=None, probe_id):
        state = self._state(RUNNER_OWNER); claim_id,actor = self._account_actor(state,parallel_claim)
        registration = state['parallel_admission']; value = self._account_wait_state(registration)
        probe = value['probes'].get(probe_id)
        require(type(expected_epoch) is int and isinstance(probe,dict) and probe['epoch'] == expected_epoch
                and probe['worker'] == actor and probe['claim_id'] == claim_id,
                'parallel account success probe ownership changed')
        if value['epoch'] != expected_epoch:
            del value['probes'][probe_id]
            registration['account_wait'] = value; write_state(self.state_path,state)
            return dict(ready=False,status='stale_probe',account_wait=deepcopy(value))
        policy,_ = self._parallel_policy(registration['authorization'],state); now = aware(self.clock())
        require(value['status'] != 'blocked' and value['status'] in ('ready','probing')
                and (value['status'] == 'ready' or value.get('probe_owner') == probe_id)
                and fresh_account.get('source') == 'authenticated_read_only_provider_api'
                and fresh_account.get('currency') == 'CNY' and fresh_account.get('model') == policy['model']
                and fresh_account.get('account_identity_sha256') == policy['account_identity_sha256']
                and aware(probe['started_at']) <= aware(fresh_account.get('observed_at')) <= now
                and now < aware(fresh_account.get('pricing_valid_until')),
                'parallel account fresh observation invalid')
        if amount(fresh_account.get('cash_cny')) < self._all_account_commitments(state)+RESERVE_CNY:
            value=self._pause_account_value(value,dict(code='runner_account_insufficient_balance',
                retryable=False,retry_after_seconds=0),now,probe_id)
            registration['account_wait']=value;write_state(self.state_path,state)
            return dict(ready=False,status='insufficient_balance',account_wait=deepcopy(value))
        del value['probes'][probe_id]
        value.update(status='ready',code=None,retryable=True,next_probe_after=None,diagnostic_ref=None,probe_owner=None,
            resume_observation=dict(epoch=expected_epoch,probe_id=probe_id,started_at=probe['started_at'],
                observed_at=fresh_account['observed_at'],account_identity_sha256=policy['account_identity_sha256'],
                model=policy['model'],fresh_account_sha256=sha(encoded(fresh_account))))
        registration['account_wait']=value;write_state(self.state_path,state)
        return dict(ready=True,account_wait=deepcopy(value))

    def _parallel_snapshot(self, state, stopped, quarantined):
        registration = state.get('parallel_admission'); claims = {}; active = []; unowned = []; reasons = []
        if registration is not None:
            claims = registration.get('claims',{})
            try:
                self._parallel_registration(state)
            except (ReleaseBudgetBlocked,KeyError,OSError):
                reasons.append('parallel_scheduler_or_authorization_unavailable')
            for row in claims.values():
                if row.get('status') == 'active':
                    try:
                        self._checked_parallel_claim(state,row['claim_ref'])
                    except (ReleaseBudgetBlocked,KeyError,TypeError,OSError):
                        reasons.append('parallel_active_claim_owner_unavailable')
        else:
            reasons.append('parallel_not_registered')
        unknown = []
        for key,row in state['runner_intents'].items():
            if row['status'] == 'unknown' and key not in quarantined:
                unknown.append(key)
            if row['status'] not in ('reserved','sending'):
                continue
            try:
                claim = self._checked_parallel_claim(state,row.get('parallel_claim'))
                require(row.get('intent',{}).get('stage_sha256') == claim['request_sha256'],
                        'parallel intent stage differs from claim')
                peers = [r for r in state['runner_intents'].values() if r['status'] in ('reserved','sending')
                         and r.get('parallel_claim') == row['parallel_claim']]
                require(len(peers) == 1, 'parallel worker has multiple open requests')
                active.append(key)
            except (ReleaseBudgetBlocked,KeyError,TypeError,OSError):
                unowned.append(key)
        if stopped: reasons.append('release_accounting_halted')
        if os.path.lexists(self.root/'STOP'): reasons.append('shared_STOP_present')
        if unknown: reasons.append('unknown_intent_unresolved')
        if unowned: reasons.append('unowned_open_intent')
        account_wait = self._account_wait_state(registration) if registration else None
        if account_wait is not None and account_wait['status'] != 'ready':
            reasons.append('shared_account_wait')
        return dict(parallel_authorization=deepcopy(registration['authorization']) if registration else None,
            parallel_scheduler=deepcopy(registration['scheduler']) if registration else None,
            parallel_claims=deepcopy(claims), active_claimed_intent_ids=sorted(active),
            unowned_open_intent_ids=sorted(unowned), blocking_unknown_intent_ids=sorted(unknown),
            parallel_account_wait=account_wait,
            parallel_registration_sha256=sha(encoded(registration)) if registration else None,
            parallel_owner_epoch=registration.get('owner_epoch',0) if registration else None,
            parallel_scheduler_history=deepcopy(registration.get('scheduler_history',[])) if registration else [],
            parallel_source_history=deepcopy(registration.get('source_history',[])) if registration else [],
            parallel_dispatch_allowed=not reasons, parallel_blocking_reasons=reasons)

    def _parallel_row_owner(self, state, row):
        if not row.get('parallel_claim'):
            return
        registration = self._parallel_registration(state,live=False)
        if self._reconcile_only:
            self._live_process({k:registration['scheduler'][k] for k in ('pid','proc_start_ticks','boot_id')},current=True)
            active=any(r['status']=='active' and r['claim_ref']==row['parallel_claim'] for r in registration['claims'].values())
            if not active:
                for reference in registration.get('source_history',[]):
                    _,receipt=read_json(checked_reference(reference))
                    if receipt.get('schema')!='buildbench-parallel-source-recovery-receipt-v2':continue
                    for entry in receipt['quarantined_unknown'].values():
                        if entry['original']['claim_ref']!=row['parallel_claim']:continue
                        identity=row.get('intent',{}).get('id');target=receipt['target']
                        _,before=read_json(checked_reference(receipt['before_state']))
                        original=before['runner_intents'].get(identity,{})
                        mutable=('status','actual_cny','usage','response_sha256')
                        require(identity==target['intent_id'] and original.get('status')=='unknown'
                                and row.get('status') in ('unknown','settled')
                                and (row==original if row['status']=='unknown' else
                                     {k:v for k,v in row.items() if k not in mutable}=={k:v for k,v in original.items() if k not in mutable})
                                and state.get('runner_unknown_isolations',{}).get(identity,{}).get('receipt')==receipt['standard_isolation_receipt'],
                                'archived parallel reconciliation request changed')
                        self._validated_runner_isolations(state)
                        return  # Only ownership is admitted; recover_runner still verifies the real receipt and usage.
                raise ReleaseBudgetBlocked('archived parallel request lacks formal unknown quarantine')
            self._checked_parallel_claim(state,row['parallel_claim'],live=False)
        else:
            claim = self._checked_parallel_claim(state,row['parallel_claim'],live=False)
            self._live_process(claim['worker'],current=True)

    @exclusive_update
    def close_runner_stage(self, claim_id, terminal_evidence_ref):
        state = self._state(RUNNER_OWNER); registration = self._parallel_registration(state)
        scheduler = registration['scheduler']
        self._live_process({k:scheduler[k] for k in ('pid','proc_start_ticks','boot_id')},current=True)
        row=self._close_parallel_claim(state,registration,claim_id,terminal_evidence_ref)
        write_state(self.state_path,state)
        return deepcopy(row)

    def _close_parallel_claim(self,state,registration,claim_id,terminal_evidence_ref):
        row = registration['claims'].get(claim_id)
        require(isinstance(row,dict), 'parallel claim not found')
        if row['status'] == 'closed':
            require(row['terminal_evidence'] == terminal_evidence_ref, 'parallel terminal evidence changed')
            checked_reference(terminal_evidence_ref)
            return row
        claim = row['claim']; _, terminal = read_json(checked_reference(terminal_evidence_ref))
        require(terminal.get('schema') == 'buildbench-central-worker-result-v1'
                and terminal.get('claim_ref') == row['claim_ref'] and all(terminal.get(k) == claim[k]
                    for k in ('case_id','task_id','request_sha256')), 'parallel terminal binding changed')
        stage = self.root/'runner-stages'/claim['task_id']
        _, opened = read_json(stage/'stage.json'); _, closed = read_json(stage/'closed.json')
        expected_stage = dict(schema='evidence-release-runner-stage-v1',round=row['stage_request']['round'],
            successor_grant_sha256=state['handoff']['successor_authorization_sha256'],
            **{k:claim[k] for k in ('case_id','task_id','request_sha256')})
        require(opened == closed == expected_stage,
                'parallel stage is not closed')
        require(all(r['status'] in ('settled','canceled') for r in state['runner_intents'].values()
                    if r.get('intent',{}).get('stage_sha256') == claim['request_sha256']),
                'parallel stage intents remain unresolved')
        row.update(status='closed',terminal_evidence=deepcopy(terminal_evidence_ref))
        return row

    @exclusive_update
    def reconcile_parallel_owner(self, recovery_ref, new_scheduler_identity):
        """Atomically adopt only verified finished work; never infer completion from death or TTL."""
        state=self._state(RUNNER_OWNER,allow_stop=True);registration=self._parallel_registration(state,live=False)
        self.snapshot()  # Validate original cap, immutable isolation receipts and all financial rows before any update.
        policy,_=self._parallel_policy(registration['authorization'],state)
        _,proof=read_json(checked_reference(recovery_ref))
        old=registration['scheduler'];new=deepcopy(new_scheduler_identity)
        self._live_process({k:new[k] for k in ('pid','proc_start_ticks','boot_id')},current=True)
        _,collection=read_json(checked_reference(policy['collection']))
        require(policy.get('owner_recovery_allowed') is True and proof.get('schema')=='buildbench-runner-parallel-owner-recovery-v1'
                and proof.get('authorization')==registration['authorization']
                and proof.get('prior_registration_sha256')==sha(encoded(registration))
                and proof.get('old_scheduler')==old and proof.get('new_scheduler')==new
                and all(proof.get(k)==policy[k] for k in ('native_writer','scheduler_module','code_review'))
                and proof.get('global_lock')==collection.get('single_dispatcher_lock')
                and _owns_global_flock(proof['global_lock'])
                and aware(policy['issued_at'])<=aware(proof.get('issued_at'))<=aware(self.clock())
                and new.get('scheduler_id')==sha(encoded(dict(authorization_sha256=registration['authorization']['sha256'],
                    **{k:new[k] for k in ('pid','proc_start_ticks','boot_id')}))),
                'parallel owner recovery authorization changed')
        if not _process_finished(old):
            return dict(state='observe_only',reason='prior_scheduler_not_confirmed_finished',snapshot=self.snapshot())
        if any(not _process_finished(r['claim']['worker']) for r in registration['claims'].values()):
            return dict(state='observe_only',reason='prior_worker_not_confirmed_finished',snapshot=self.snapshot())
        active={key:row for key,row in registration['claims'].items() if row['status']=='active'}
        terminal=proof.get('terminal_evidence',{});responses=proof.get('response_receipts',{})
        require(isinstance(terminal,dict) and set(terminal)==set(active) and isinstance(responses,dict),
                'parallel recovery terminal evidence incomplete')
        try:
            for key,reference in responses.items():
                row=state['runner_intents'].get(key,{})
                require(row.get('status') in ('sending','unknown') and row.get('parallel_claim') is not None
                        and any(row['parallel_claim']==r['claim_ref'] for r in active.values()),
                        'parallel recovery response is outside old claims')
                path=checked_reference(reference)
                require(path.is_relative_to(self.root) and self._safe_owner(path.lstat(),stat.S_ISREG),
                        'parallel response recovery evidence is not private')
                _,receipt=read_json(path)
                require(receipt.get('schema')=='evidence-release-runner-response-v1'
                        and receipt.get('intent_id')==key and receipt.get('sent_at')==row.get('sent_at')
                        and receipt.get('payload_sha256')==row['intent']['payload_sha256']
                        and SHA256.fullmatch(str(receipt.get('response_sha256',''))),
                        'parallel recovery response binding changed')
                end=aware(receipt.get('completed_at'));require(end<=aware(self.clock()),'parallel recovery response is in future')
                self._settle_runner_row(state,row,receipt.get('usage'),receipt['response_sha256'],
                    aware(row['sent_at']),end,write=False)
            for key in active:self._close_parallel_claim(state,registration,key,terminal[key])
            # Unowned unresolved sends/unknown cannot be hidden by a parent restart.
            quarantined=self._validated_runner_isolations(state)
            require(not any(r['status'] in ('reserved','sending','unknown') and key not in quarantined
                            for key,r in state['runner_intents'].items()),'parallel recovery unresolved native intents')
        except (ReleaseBudgetBlocked,KeyError,OSError) as error:
            return dict(state='observe_only',reason=str(error),snapshot=self.snapshot())
        history=registration.setdefault('scheduler_history',[])
        history.append(dict(scheduler=deepcopy(old),recovery=deepcopy(recovery_ref),
                            prior_registration_sha256=proof['prior_registration_sha256']))
        registration['scheduler']=new;registration['owner_epoch']=len(history)
        if 'account_wait' in registration:
            value=self._account_wait_state(registration)
            value.setdefault('retired_probes',{}).update(value['probes']);value['probes']={}
            value['probe_owner']=None
            if value['status']=='probing':value['status']='waiting'
            registration['account_wait']=value
        write_state(self.state_path,state)
        return dict(state='recovered',snapshot=self.snapshot())

    def _zero_parallel_claim(self, row, evidence, old_policy, sources, state):
        claim=row['claim'];request=row['stage_request']
        self._parallel_stage(request,sources)
        require(evidence.get('claim_ref')==row['claim_ref'],'source recovery original claim changed')
        _,saved=read_json(checked_reference(row['claim_ref']))
        require(saved==claim,'source recovery original claim bytes changed')
        config=sources[claim['case_id']][1]
        task=plain(config['hosted_rounds']['batch_root'])/'cases'/sha(encoded(claim['case_id']))[:16]/'tasks'/claim['task_id']
        require(task.is_dir() and {p.name for p in task.iterdir()}=={'intent.json'}
                and checked_reference(evidence['stage_intent'])==task/'intent.json'
                and checked_reference(evidence['case_state'])==task.parent.parent/'state.json',
                'source recovery task has preparation or launch evidence')
        _,intent=read_json(task/'intent.json');_,case=read_json(evidence['case_state']['path'])
        rounds=case.get('rounds',[])
        require(intent==request and case.get('case_id')==claim['case_id'] and len(rounds)==1
                and rounds[0].get('agent_request')==request and rounds[0].get('actual_Agent_executed') is not True
                and rounds[0].get('candidate') is None and rounds[0].get('agent_receipt') is None
                and not rounds[0].get('validations'),'source recovery original Case R1 changed')
        require(not os.path.lexists(self.root/'runner-stages'/claim['task_id'])
                and not any(r.get('intent',{}).get('stage_sha256')==claim['request_sha256']
                            or r.get('parallel_claim')==row['claim_ref'] for r in state['runner_intents'].values()),
                'source recovery stage or model dispatch evidence exists')
        errors=evidence.get('worker_errors')
        require(isinstance(errors,list) and 0<len(errors)<=4,'source recovery worker error proof required')
        for reference in errors:
            _,error=read_json(checked_reference(reference))
            require(error.get('schema')=='buildbench-central-worker-error-v1'
                    and error.get('observed_pid')==claim['worker']['pid'] and error.get('claim_ref')==row['claim_ref']
                    and all(error.get(k)==claim[k] for k in ('case_id','task_id','freeze_sha256','experiment_id','request_sha256'))
                    and error.get('worker_module')==old_policy['worker_module']
                    and error.get('worker_callable')==old_policy['worker_callable']
                    and error.get('scheduler_module')==old_policy['scheduler_module']
                    and error.get('error_type')=='ValueError'
                    and str(error.get('traceback','')).rstrip().endswith((
                        'ValueError: Agent_admission:budget lease held by another writer',
                        'ValueError: Agent_admission:parallel_native_dispatch_blocked'))
                    and aware(old_policy['issued_at'])<=aware(error.get('observed_at'))<=aware(self.clock()),
                    'source recovery worker error identity changed')

    @exclusive_update
    def recover_parallel_sources(self, recovery_ref):
        """Retire explicitly proved never-dispatched claims; do not replay their original Case R1."""
        require(self._reconcile_only,'parallel source recovery requires reconciliation lease')
        previous=self._parallel_authorization
        try:
            _,proof=read_json(checked_reference(recovery_ref))
            require(proof.get('schema')=='buildbench-parallel-source-recovery-v1'
                    and proof.get('scope')=='retire_unstarted_claims_replace_reviewed_sources'
                    and proof.get('explicit_human_authorization') is True,'parallel source recovery authorization invalid')
            self._parallel_authorization=deepcopy(proof['new_authorization'])
            raw,state=read_json(self.state_path);require(state==self._state(RUNNER_OWNER,allow_stop=True),'source recovery state changed')
            new,sources=self._parallel_policy(proof['new_authorization'],state)
            old,old_sources=self._registered_parallel_policy(proof['old_authorization'],state)
            new_scheduler=deepcopy(proof['new_scheduler'])
            require(new_scheduler.get('scheduler_id')==sha(encoded(dict(authorization_sha256=proof['new_authorization']['sha256'],
                    **{k:new_scheduler[k] for k in ('pid','proc_start_ticks','boot_id')})))
                    and new.get('agent_total_seconds')==old.get('agent_total_seconds')==1200
                    and all(proof.get(k)==new[k] for k in ('native_writer','scheduler_module','gateway','code_review','authorization_evidence'))
                    and aware(new['issued_at'])<=aware(proof.get('issued_at'))<=aware(self.clock()),
                    'parallel source recovery reviewed sources changed')
            _,collection=read_json(checked_reference(new['collection']))
            _,cap=read_json(checked_reference(state['budget_cap_amendment']['authorization']))
            writer_locks=[str(plain(read_json(checked_reference(r))[1]['config']['hosted_rounds']['batch_root'])/'writer.lock')
                          for r in cap['freeze_set']]
            require(len(writer_locks)==len(set(writer_locks))==3 and proof.get('writer_locks')==writer_locks
                    and proof.get('global_lock')==collection.get('single_dispatcher_lock')
                    and all(_owns_global_flock(path) for path in [proof['global_lock'],*writer_locks]),
                    'parallel source recovery requires all writer locks')
            registration=self._parallel_registration(state,live=False)
            for reference in registration.get('source_history',[]):
                _,prior=read_json(checked_reference(reference))
                if prior.get('recovery')==recovery_ref:
                    return dict(state='already_recovered',recovery_authorization=deepcopy(recovery_ref),
                        new_authorization=deepcopy(proof['new_authorization']),receipt=reference,snapshot=self.snapshot())
            self._live_process({k:new_scheduler[k] for k in ('pid','proc_start_ticks','boot_id')},current=True)
            require(registration['authorization']==proof['old_authorization']
                    and registration['scheduler']==proof.get('old_scheduler')
                    and sha(raw)==proof.get('prior_state_sha256'),'parallel source recovery prior state changed')
            require(_process_finished(registration['scheduler'])
                    and all(_process_finished(r['claim']['worker']) for r in registration['claims'].values()),
                    'parallel source recovery prior process is not confirmed dead')
            active={k:r for k,r in registration['claims'].items() if r['status']=='active'}
            require(active and set(proof.get('retired_claims',{}))==set(active)
                    and not any(r['status'] in ('reserved','sending') for r in state['runner_intents'].values()),
                    'parallel source recovery active claim set or sending state changed')
            for key,row in active.items():self._zero_parallel_claim(row,proof['retired_claims'][key],old,old_sources,state)
            self.snapshot()  # Validate every old fee, cap and immutable isolation receipt before writing anything.
            folder=self.root/'parallel-source-recoveries'/recovery_ref['sha256'];folder.mkdir(parents=True,mode=0o700,exist_ok=True)
            require(self._safe_owner(folder.lstat(),stat.S_ISDIR),'parallel source recovery archive is not private')
            before_path=folder/'before-state.json'
            if not before_path.exists():
                with before_path.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
                before_path.chmod(0o600)
            require(before_path.read_bytes()==raw,'parallel source recovery prior archive changed')
            receipt=dict(schema='buildbench-parallel-source-recovery-receipt-v1',recovery=deepcopy(recovery_ref),
                old_authorization=proof['old_authorization'],new_authorization=proof['new_authorization'],
                before_state=file_reference(before_path),old_registration=deepcopy(registration),
                retired_unstarted={k:dict(status='retired_unstarted',original=deepcopy(row),evidence=proof['retired_claims'][k]) for k,row in active.items()},
                financial_state_sha256=sha(encoded({k:v for k,v in state.items() if k!='parallel_admission'})))
            receipt_path=folder/'receipt.json'
            if receipt_path.exists():require(read_json(receipt_path)[1]==receipt,'parallel source recovery receipt changed')
            else:write_state(receipt_path,receipt)
            receipt_ref=file_reference(receipt_path)
            state['parallel_admission']=dict(authorization=proof['new_authorization'],scheduler=new_scheduler,claims={},
                source_history=[*registration.get('source_history',[]),receipt_ref],source_recovery=receipt_ref)
            if 'account_wait' in registration:
                wait=deepcopy(registration['account_wait']);wait.setdefault('retired_probes',{}).update(wait.get('probes',{}))
                wait['probes']={};wait['probe_owner']=None
                if wait.get('status')=='probing':wait['status']='waiting'
                state['parallel_admission']['account_wait']=wait
            require({k:v for k,v in state.items() if k!='parallel_admission'}==
                    {k:v for k,v in read_json(before_path)[1].items() if k!='parallel_admission'},
                    'parallel source recovery changed financial history')
            write_state(self.state_path,state)
            return dict(state='recovered',recovery_authorization=deepcopy(recovery_ref),
                new_authorization=deepcopy(proof['new_authorization']),receipt=receipt_ref,snapshot=self.snapshot())
        except Exception:
            self._parallel_authorization=previous
            raise

    def _parallel_unknown_evidence(self, proof, state, registration, sources, old_policy, new_policy):
        target=proof['target'];keys=set(ISOLATION_TARGET)|{'claim_id','reservation_cny'}
        require(isinstance(target,dict) and set(target)==keys and target['reservation_cny']==money(RESERVE_CNY),
                'parallel unknown exact target invalid')
        active={k:r for k,r in registration['claims'].items() if r['status']=='active'}
        require(set(active)=={target['claim_id']},'parallel unknown requires exactly its active claim')
        row=active[target['claim_id']];claim=row['claim'];request=row['stage_request']
        self._parallel_stage(request,sources)
        require(all(target[k]==claim[k] for k in ('case_id','task_id','freeze_sha256','request_sha256','claim_id'))
                and proof['claim_ref']==row['claim_ref'],'parallel unknown claim identity changed')
        _,saved=read_json(checked_reference(proof['claim_ref']));require(saved==claim,'parallel unknown original claim changed')
        stage_rows={k:r for k,r in state['runner_intents'].items() if r.get('intent',{}).get('stage_sha256')==target['request_sha256']}
        require(proof.get('model_intent_ids')==sorted(stage_rows)==[target['intent_id']],
                'parallel unknown full request set changed')
        native=stage_rows[target['intent_id']]
        require(native.get('status')=='unknown' and native.get('reserve_cny')==money(RESERVE_CNY)
                and native.get('parallel_claim')==row['claim_ref'] and isinstance(native.get('sent_at'),str),
                'parallel unknown original full reservation changed')
        config=sources[target['case_id']][1]
        task=plain(config['hosted_rounds']['batch_root'])/'cases'/sha(encoded(target['case_id']))[:16]/'tasks'/target['task_id']
        stage=self.root/'runner-stages'/target['task_id']
        paths=dict(stage_request=task/'intent.json',process_intent=task/'workspace/output/process-intent.json',
            process_start=task/'workspace/output/process-start-v2.json',process_exit=task/'workspace/output/process-exit.json',
            process_cleanup=task/'workspace/output/process-cleanup-v1.json',agent_result=task/'workspace/output/agent-result.json',
            stage=stage/'stage.json',closed_stage=stage/'closed.json',upstream_request=stage/target['intent_id']/'upstream-request.json')
        bodies={}
        for key,path in paths.items():
            require(checked_reference(proof[key])==path,'parallel unknown original evidence path changed')
            if key!='upstream_request':bodies[key]=read_json(path)[1]
        require(bodies['stage_request']==request and proof['upstream_request']['sha256']==native['intent']['payload_sha256']
                and not os.path.lexists(stage/target['intent_id']/'response-receipt.json'),
                'parallel unknown request wire or settlement evidence changed')
        _,job=read_json(checked_reference(proof['central_job']))
        terminal=plain(job['terminal_result_path'])
        require(job.get('request')==request and job.get('claim_ref')==row['claim_ref']
                and job.get('case_id')==target['case_id'] and job.get('task_id')==target['task_id']
                and job.get('worker')==claim['worker'] and job.get('scheduler')==registration['scheduler']
                and job.get('authorization')==registration['authorization']
                and terminal.name==target['task_id']+'.json'
                and proof.get('expected_absent_paths')==[str(task/'hosted-result.json'),str(task/'receipt.json'),str(terminal)]
                and all(not os.path.lexists(p) for p in proof['expected_absent_paths']),
                'parallel unknown canonical absence or original job changed')
        binding=dict(task_id=target['task_id'],request_sha256=target['request_sha256'])
        entered=bodies['process_intent'];started=bodies['process_start'];exited=bodies['process_exit'];cleanup=bodies['process_cleanup']
        require(entered==binding and all(all(body.get(k)==v for k,v in binding.items()) for body in (started,exited,cleanup))
                and started.get('schema')=='buildbench-hosted-process-start-v2'
                and started.get('agent_total_seconds')==1200 and started.get('agent_zip_sha256')==old_policy['agent_zip_sha256']
                and type(started.get('pid')) is int and started['pid']>0 and started.get('pgid')==started['pid'] and started.get('sid')==started['pid']
                and type(started.get('proc_start_ticks')) is int and started['proc_start_ticks']>0
                and started.get('boot_id')==registration['scheduler']['boot_id']
                and type(exited.get('exit_code')) is int and type(exited.get('timed_out')) is bool
                and cleanup.get('state')=='closed' and isinstance(cleanup.get('signals'),list)
                and bodies['agent_result'].get('status')=='failed' and bodies['agent_result'].get('modified_paths')==[],
                'parallel unknown Agent terminal cleanup is not proved')
        expected=dict(schema='evidence-release-runner-stage-v1',round=1,
            successor_grant_sha256=state['handoff']['successor_authorization_sha256'],**binding,case_id=target['case_id'])
        require(bodies['stage']==bodies['closed_stage']==expected,'parallel unknown gateway stage not closed')
        identities=[registration['scheduler'],*[r['claim']['worker'] for r in registration['claims'].values()],started]
        require(all(_process_finished(identity) for identity in identities) and _parallel_process_groups_finished(identities),
                'parallel unknown related processes are not confirmed finished')
        for directory in (self.root/'runner-stages').iterdir():
            require(read_json(directory/'stage.json')[1]==read_json(directory/'closed.json')[1],
                    'parallel unknown another gateway stage is open')
        authorization=self._isolation_authorization(proof['isolation_authorization'],state)
        require(all(authorization.get(k)==target[k] for k in ISOLATION_TARGET)
                and authorization.get('prior_state_sha256')==proof['prior_state_sha256']
                and authorization.get('effective_gateway')==new_policy['gateway']
                and authorization.get('runner_review')==new_policy['code_review']
                and authorization.get('authorization_evidence')==new_policy['authorization_evidence']
                and all(authorization.get(k)==proof[k] for k in ('stage_request','process_intent','process_exit','stage','closed_stage')),
                'parallel unknown standard isolation authorization changed')
        return row,native,authorization

    @exclusive_update
    def quarantine_parallel_unknown_case(self, recovery_ref):
        """Archive one finished unknown, retaining all money and never asserting completed delivery."""
        require(self._reconcile_only,'parallel unknown quarantine requires reconciliation lease')
        previous=self._parallel_authorization
        try:
            _,proof=read_json(checked_reference(recovery_ref))
            require(proof.get('schema')=='buildbench-parallel-unknown-case-recovery-v1'
                    and proof.get('scope')=='quarantine_finished_unknown_case_preserve_full_reservation'
                    and proof.get('explicit_human_authorization') is True,'parallel unknown quarantine authorization invalid')
            self._parallel_authorization=deepcopy(proof['new_authorization'])
            raw,state=read_json(self.state_path);require(state==self._state(RUNNER_OWNER,allow_stop=True),'parallel unknown state changed')
            new,_=self._parallel_policy(proof['new_authorization'],state)
            old,sources=self._registered_parallel_policy(proof['old_authorization'],state)
            target=proof['target'];new_scheduler=deepcopy(proof['new_scheduler'])
            require(new_scheduler.get('scheduler_id')==sha(encoded(dict(authorization_sha256=proof['new_authorization']['sha256'],
                    **{k:new_scheduler[k] for k in ('pid','proc_start_ticks','boot_id')})))
                    and all(proof.get(k)==new[k] for k in ('native_writer','scheduler_module','gateway','code_review','authorization_evidence'))
                    and aware(new['issued_at'])<=aware(proof.get('issued_at'))<=aware(self.clock()),
                    'parallel unknown reviewed source identity changed')
            grant={k:target[k] for k in ISOLATION_TARGET}
            require({sha(encoded(t)) for t in new.get('explicit_unknown_isolation_targets',[])}==
                    {sha(encoded(t)) for t in [*old.get('explicit_unknown_isolation_targets',[]),grant]},
                    'parallel unknown grant is not the precise monotone addition')
            _,collection=read_json(checked_reference(new['collection']))
            _,cap=read_json(checked_reference(state['budget_cap_amendment']['authorization']))
            writer_locks=[str(plain(read_json(checked_reference(r))[1]['config']['hosted_rounds']['batch_root'])/'writer.lock') for r in cap['freeze_set']]
            require(len(writer_locks)==len(set(writer_locks))==3 and proof.get('writer_locks')==writer_locks
                    and proof.get('global_lock')==collection.get('single_dispatcher_lock')
                    and all(_owns_global_flock(p) for p in [proof['global_lock'],*writer_locks]),
                    'parallel unknown quarantine requires all writer locks')
            registration=self._parallel_registration(state,live=False)
            for reference in registration.get('source_history',[]):
                _,prior=read_json(checked_reference(reference))
                if prior.get('recovery')==recovery_ref:
                    require(prior.get('schema')=='buildbench-parallel-source-recovery-receipt-v2'
                            and prior.get('target')==target,'parallel unknown formal receipt changed')
                    return dict(state='already_recovered',recovery_authorization=deepcopy(recovery_ref),
                        new_authorization=deepcopy(proof['new_authorization']),receipt=reference,snapshot=self.snapshot())
            self._live_process({k:new_scheduler[k] for k in ('pid','proc_start_ticks','boot_id')},current=True)
            require(registration['authorization']==proof['old_authorization'] and registration['scheduler']==proof.get('old_scheduler')
                    and sha(raw)==proof.get('prior_state_sha256')
                    and not any(r['status'] in ('reserved','sending') for r in state['runner_intents'].values()),
                    'parallel unknown prior state or sending set changed')
            original,native,authorization=self._parallel_unknown_evidence(proof,state,registration,sources,old,new)
            require(target['intent_id'] not in state.get('runner_unknown_isolations',{}),'parallel unknown was already isolated differently')
            self.snapshot()
            folder=self.root/'parallel-unknown-recoveries'/recovery_ref['sha256'];folder.mkdir(parents=True,mode=0o700,exist_ok=True)
            require(self._safe_owner(folder.lstat(),stat.S_ISDIR),'parallel unknown archive is not private')
            iso_folder=self.root/'unknown-isolations'/target['intent_id']/proof['isolation_authorization']['sha256']
            iso_folder.mkdir(parents=True,mode=0o700,exist_ok=True)
            require(self._safe_owner(iso_folder.lstat(),stat.S_ISDIR),'parallel unknown isolation archive not private')
            # The standard authorization is independent of the retrying owner's
            # recovery approval. A pre-commit crash must not move its evidence.
            before_path=iso_folder/'before-state.json'
            if not before_path.exists():
                with before_path.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
                before_path.chmod(0o600)
            require(before_path.read_bytes()==raw,'parallel unknown before archive changed')
            identity=('authority_id','period_id','authority_lock','successor_grant_sha256','reservation_cny',
                'intent_id','case_id','task_id','freeze_sha256','request_sha256','prior_state_sha256',
                'stage_request','process_intent','process_exit','stage','closed_stage')
            standard=dict(schema=ISOLATION_RECEIPT_SCHEMA,authorization=proof['isolation_authorization'],
                **{k:authorization[k] for k in identity},before_state=file_reference(before_path),
                request_record_sha256=sha(encoded(native)),isolated_at=aware(self.clock()).isoformat())
            iso_path=iso_folder/'receipt.json'
            if iso_path.exists():
                existing=read_json(iso_path)[1]
                require({k:v for k,v in existing.items() if k!='isolated_at'}=={k:v for k,v in standard.items() if k!='isolated_at'},
                        'parallel unknown standard receipt changed')
                standard=existing
            else:write_state(iso_path,standard)
            iso_ref=file_reference(iso_path)
            receipt=dict(schema='buildbench-parallel-source-recovery-receipt-v2',disposition='quarantined_unknown',
                recovery=deepcopy(recovery_ref),old_authorization=proof['old_authorization'],new_authorization=proof['new_authorization'],
                before_state=file_reference(before_path),old_registration=deepcopy(registration),target=deepcopy(target),
                standard_isolation_receipt=iso_ref,quarantined_unknown={target['claim_id']:dict(status='quarantined_unknown',
                    original=deepcopy(original),recovery_authorization=deepcopy(recovery_ref),standard_isolation_receipt=iso_ref)},
                financial_state_sha256=sha(encoded({k:v for k,v in state.items() if k not in ('parallel_admission','runner_unknown_isolations')})),
                previous_isolations_sha256=sha(encoded(state.get('runner_unknown_isolations',{}))))
            receipt_path=folder/'receipt.json'
            if receipt_path.exists():require(read_json(receipt_path)[1]==receipt,'parallel unknown formal receipt archive changed')
            else:write_state(receipt_path,receipt)
            receipt_ref=file_reference(receipt_path)
            state.setdefault('runner_unknown_isolations',{})[target['intent_id']]={**standard,'receipt':iso_ref}
            state['parallel_admission']=dict(authorization=proof['new_authorization'],scheduler=new_scheduler,claims={},
                source_history=[*registration.get('source_history',[]),receipt_ref],source_recovery=receipt_ref)
            if 'account_wait' in registration:
                wait=deepcopy(registration['account_wait']);wait.setdefault('retired_probes',{}).update(wait.get('probes',{}))
                wait['probes']={};wait['probe_owner']=None
                if wait.get('status')=='probing':wait['status']='waiting'
                state['parallel_admission']['account_wait']=wait
            before=read_json(before_path)[1]
            require({k:v for k,v in state.items() if k not in ('parallel_admission','runner_unknown_isolations')}==
                    {k:v for k,v in before.items() if k not in ('parallel_admission','runner_unknown_isolations')}
                    and all(state['runner_unknown_isolations'].get(k)==v for k,v in before.get('runner_unknown_isolations',{}).items())
                    and set(state['runner_unknown_isolations'])==set(before.get('runner_unknown_isolations',{}))|{target['intent_id']},
                    'parallel unknown quarantine changed funding or prior isolation metadata')
            write_state(self.state_path,state)
            return dict(state='recovered',recovery_authorization=deepcopy(recovery_ref),new_authorization=deepcopy(proof['new_authorization']),
                receipt=receipt_ref,snapshot=self.snapshot())
        except Exception:
            self._parallel_authorization=previous
            raise

    def _isolation_target(self, authorization, state):
        target = {key:authorization.get(key) for key in ISOLATION_TARGET}
        if target == ISOLATION_TARGET:
            return target
        require(self._parallel_authorization is not None,
                'runner unknown isolation target requires explicit parallel authorization')
        policy, _ = self._parallel_policy(self._parallel_authorization,state)
        require(target in policy.get('explicit_unknown_isolation_targets',[]),
                'runner unknown isolation target is not explicitly authorized')
        return target

    def _isolation_authorization(self, reference, state, *, existing=False):
        _, authorization = read_json(checked_reference(reference))
        target = self._isolation_target(authorization,state)
        expected = {'schema': ISOLATION_AUTH_SCHEMA, 'scope': 'isolate_unknown_case_preserve_reservation',
                    'authority_id': AUTHORITY_ID, 'period_id': INCREMENTAL_PERIOD,
                    'authority_lock': str(self.lock_path), 'reservation_cny': money(RESERVE_CNY),
                    'successor_grant_sha256': state['handoff']['successor_authorization_sha256'], **target}
        require(authorization.get('explicit_human_authorization') is True
                and all(authorization.get(key) == value for key, value in expected.items())
                and isinstance(authorization.get('prior_state_sha256'), str)
                and SHA256.fullmatch(authorization['prior_state_sha256'])
                and self.issued_at <= aware(authorization.get('issued_at')) <= aware(self.clock()),
                'runner unknown isolation authorization invalid')
        writer = checked_reference(authorization['native_writer'])
        if writer != Path(__file__).resolve():
            require(existing, 'runner unknown isolation writer changed')
            self._parallel_lineage(authorization['native_writer'])
        for key in ('authorization_evidence', 'effective_gateway', 'runner_review'):
            checked_reference(authorization[key])
        return authorization

    def _validated_runner_isolations(self, state):
        isolations = state.get('runner_unknown_isolations', {})
        require(isinstance(isolations, dict), 'runner unknown isolation registry invalid')
        for key, record in isolations.items():
            require(isinstance(record,dict),
                    'runner unknown isolation is outside authorized intent')
            authorization = self._isolation_authorization(record['authorization'], state, existing=True)
            target = self._isolation_target(authorization,state)
            require(key == target['intent_id'], 'runner unknown isolation registry target changed')
            _, receipt = read_json(checked_reference(record['receipt']))
            require(receipt == {name: value for name, value in record.items() if name != 'receipt'}
                    and receipt.get('schema') == ISOLATION_RECEIPT_SCHEMA
                    and all(receipt.get(name) == value for name, value in target.items())
                    and receipt.get('prior_state_sha256') == authorization['prior_state_sha256']
                    and receipt['before_state']['sha256'] == authorization['prior_state_sha256'],
                    'runner unknown isolation receipt changed')
            _, before = read_json(checked_reference(receipt['before_state']))
            original = before['runner_intents'][key]
            current = state['runner_intents'][key]
            require(sha(encoded(original)) == receipt['request_record_sha256']
                    and original['status'] == 'unknown' and current['status'] in ('unknown', 'settled')
                    and (current == original if current['status'] == 'unknown' else
                         {name: value for name, value in current.items() if name not in
                          ('status', 'actual_cny', 'usage', 'response_sha256')} ==
                         {name: value for name, value in original.items() if name != 'status'}),
                    'runner unknown isolation original request changed')
            for name in ('stage_request', 'process_intent', 'process_exit', 'stage', 'closed_stage'):
                require(record[name] == authorization[name], 'runner unknown isolation proof reference changed')
                checked_reference(record[name])
        return isolations

    @exclusive_update
    def isolate_runner_unknown(self, authorization_path, *, expected_authorization_sha256, expected_state_sha256,
                               parallel_authorization=None):
        """A source-proof context permits admin reconciliation, never a scheduler/slot grant."""
        previous = self._parallel_authorization
        if parallel_authorization is not None:
            self._parallel_authorization = deepcopy(parallel_authorization)
        try:
            state = self._state(RUNNER_OWNER,allow_stop=True)
            if parallel_authorization is not None:
                self._parallel_policy(parallel_authorization,state)
                registration = state.get('parallel_admission')
                require(registration is None or registration.get('authorization') == parallel_authorization,
                        'runner isolation parallel registration authorization changed')
            return self._isolate_runner_unknown(authorization_path,
                expected_authorization_sha256=expected_authorization_sha256,expected_state_sha256=expected_state_sha256)
        except Exception:
            self._parallel_authorization = previous
            raise

    def _isolate_runner_unknown(self, authorization_path, *, expected_authorization_sha256, expected_state_sha256):
        """Isolate only the approved exited case while retaining its full unknown reservation."""
        state = self._state(RUNNER_OWNER, allow_stop=True)
        reference = file_reference(authorization_path)
        require(reference['sha256'] == expected_authorization_sha256, 'runner unknown isolation authorization hash changed')
        authorization = self._isolation_authorization(reference, state)
        target = authorization['intent_id']
        current = self._validated_runner_isolations(state)
        if target in current:
            require(current[target]['authorization'] == reference, 'runner unknown isolation already authorized differently')
            return {'isolation': current[target], 'state_sha256': file_reference(self.state_path)['sha256'],
                    'snapshot': self.snapshot()}
        raw, before = read_json(self.state_path)
        require(before == state and sha(raw) == expected_state_sha256 == authorization['prior_state_sha256'],
                'runner unknown isolation previous state changed')
        require(self._effective_combined_cap(state) == AMENDED_COMBINED_CAP, 'runner unknown isolation requires effective cap200')
        require(not any(row['status'] in ('reserved', 'sending') for row in state['runner_intents'].values()),
                'runner unknown isolation has active writes')
        row = state['runner_intents'].get(target, {})
        require(row.get('status') == 'unknown' and amount(row.get('reserve_cny')) == RESERVE_CNY and row.get('sent_at')
                and row.get('intent', {}).get('stage_sha256') == authorization['request_sha256']
                and row['intent']['period_id'] == INCREMENTAL_PERIOD, 'runner unknown isolation target changed')
        _, request = read_json(checked_reference(authorization['stage_request']))
        require(sha(encoded(request)) == authorization['request_sha256']
                and request.get('task_id') == authorization['task_id']
                and request.get('case_id') == authorization['case_id']
                and request.get('freeze_sha256') == authorization['freeze_sha256']
                and request['task_id'] == sha(encoded({key: value for key, value in request.items() if key != 'task_id'}))[:32],
                'runner unknown isolation request identity changed')
        _, cap_authorization = read_json(checked_reference(state['budget_cap_amendment']['authorization']))
        matching_batch = None
        for freeze_ref in cap_authorization['freeze_set']:
            freeze_path = checked_reference(freeze_ref)
            _, freeze = read_json(freeze_path)
            batch = plain(freeze['config']['hosted_rounds']['batch_root'])
            if freeze['config']['experiment_id'] == request['experiment_id']:
                require(freeze_ref['sha256'] == request['freeze_sha256'], 'runner unknown isolation frozen experiment changed')
                matching_batch = batch
            for pattern in ('*/tasks/*/workspace/output/process-intent.json',
                            '*/tasks/*/preparation-attempts/*/workspace/output/process-intent.json'):
                for entered_path in (batch / 'cases').glob(pattern):
                    _, entered = read_json(entered_path)
                    _, exited = read_json(entered_path.with_name('process-exit.json'))
                    require(entered and all(exited.get(key) == value for key, value in entered.items()),
                            'runner unknown isolation Agent has no terminal process proof')
        require(matching_batch is not None, 'runner unknown isolation request outside frozen set')
        task = matching_batch / 'cases' / sha(encoded(request['case_id']))[:16] / 'tasks' / request['task_id']
        require(checked_reference(authorization['stage_request']) == task / 'intent.json'
                and checked_reference(authorization['process_intent']) == task / 'workspace/output/process-intent.json'
                and checked_reference(authorization['process_exit']) == task / 'workspace/output/process-exit.json',
                'runner unknown isolation process path changed')
        _, entered = read_json(authorization['process_intent']['path'])
        _, exited = read_json(authorization['process_exit']['path'])
        expected_process = {'task_id': request['task_id'], 'request_sha256': authorization['request_sha256']}
        require(entered == expected_process and all(exited.get(key) == value for key, value in entered.items())
                and type(exited.get('exit_code')) is int and type(exited.get('timed_out')) is bool,
                'runner unknown isolation process outcome unconfirmed')
        stage = self.root / 'runner-stages' / request['task_id']
        require(checked_reference(authorization['stage']) == stage / 'stage.json'
                and checked_reference(authorization['closed_stage']) == stage / 'closed.json',
                'runner unknown isolation gateway stage path changed')
        for directory in (self.root / 'runner-stages').iterdir():
            _, opened = read_json(directory / 'stage.json')
            _, closed = read_json(directory / 'closed.json')
            require(opened == closed, 'runner unknown isolation gateway still active')
        _, opened = read_json(stage / 'stage.json')
        require(opened.get('task_id') == request['task_id'] and opened.get('case_id') == request['case_id']
                and opened.get('request_sha256') == authorization['request_sha256']
                and opened.get('successor_grant_sha256') == authorization['successor_grant_sha256'],
                'runner unknown isolation gateway identity changed')
        folder = self.root / 'unknown-isolations' / target / reference['sha256']
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        require(self._safe_owner(folder.lstat(), stat.S_ISDIR), 'runner unknown isolation archive is not private')
        before_path = folder / 'before-state.json'
        if not before_path.exists():
            with before_path.open('xb') as stream:
                stream.write(raw); stream.flush(); os.fsync(stream.fileno())
            before_path.chmod(0o600)
        require(before_path.read_bytes() == raw, 'runner unknown isolation original archive changed')
        identity = ('authority_id', 'period_id', 'authority_lock', 'successor_grant_sha256', 'reservation_cny',
                    'intent_id', 'case_id', 'task_id', 'freeze_sha256', 'request_sha256', 'prior_state_sha256',
                    'stage_request', 'process_intent', 'process_exit', 'stage', 'closed_stage')
        receipt = {'schema': ISOLATION_RECEIPT_SCHEMA, 'authorization': reference,
                   **{key: authorization[key] for key in identity}, 'before_state': file_reference(before_path),
                   'request_record_sha256': sha(encoded(row)), 'isolated_at': aware(self.clock()).isoformat()}
        receipt_path = folder / 'receipt.json'
        if receipt_path.exists():
            _, previous = read_json(receipt_path)
            require({key: value for key, value in previous.items() if key != 'isolated_at'} ==
                    {key: value for key, value in receipt.items() if key != 'isolated_at'},
                    'runner unknown isolation archived receipt changed')
            receipt = previous
        else:
            write_state(receipt_path, receipt)
        state.setdefault('runner_unknown_isolations', {})[target] = {**receipt, 'receipt': file_reference(receipt_path)}
        require({key: value for key, value in state.items() if key != 'runner_unknown_isolations'} ==
                {key: value for key, value in before.items() if key != 'runner_unknown_isolations'},
                'runner unknown isolation changed accounting')
        write_state(self.state_path, state)
        return {'isolation': state['runner_unknown_isolations'][target],
                'state_sha256': file_reference(self.state_path)['sha256'], 'snapshot': self.snapshot()}

    def _cap_authorization(self, reference, state, *, existing=False):
        path = checked_reference(reference)
        _, authorization = read_json(path)
        expected = {'schema': CAP_AMENDMENT_SCHEMA, 'scope': 'shared_incremental_release_runner_period',
                    'authority_id': AUTHORITY_ID, 'period_id': INCREMENTAL_PERIOD,
                    'authority_lock': str(self.lock_path),
                    'successor_grant_sha256': state['handoff']['successor_authorization_sha256'],
                    'native_authorization_sha256': self.identity['authorization_sha256'],
                    'previous_combined_cap_cny': '120', 'effective_combined_cap_cny': '200',
                    'additional_cap_cny': '80'}
        require(not self.legacy_project_gate and authorization.get('explicit_human_authorization') is True
                and all(authorization.get(key) == value for key, value in expected.items())
                and isinstance(authorization.get('prior_state_sha256'), str)
                and SHA256.fullmatch(authorization['prior_state_sha256'])
                and self.issued_at <= aware(authorization.get('issued_at')) <= aware(self.clock()),
                'budget cap amendment authorization invalid')
        writer = checked_reference(authorization['native_writer'])
        if writer != Path(__file__).resolve():
            require(existing, 'budget cap amendment native writer changed')
            self._parallel_lineage(authorization['native_writer'])
        for key in ('authorization_evidence', 'effective_gateway', 'runner_review'):
            checked_reference(authorization[key])
        return authorization

    def _effective_combined_cap(self, state):
        amendment = state.get('budget_cap_amendment')
        if amendment is None:
            return COMBINED_CAP
        require(isinstance(amendment, dict), 'budget cap amendment receipt invalid')
        authorization = self._cap_authorization(amendment['authorization'], state, existing=True)
        _, receipt = read_json(checked_reference(amendment['receipt']))
        require(receipt == {key: value for key, value in amendment.items() if key != 'receipt'}
                and receipt.get('schema') == CAP_RECEIPT_SCHEMA
                and receipt.get('effective_combined_cap_cny') == '200'
                and receipt.get('previous_combined_cap_cny') == '120'
                and receipt.get('additional_cap_cny') == '80'
                and receipt.get('previous_state_sha256') == authorization['prior_state_sha256']
                and receipt['before_state']['sha256'] == authorization['prior_state_sha256']
                and receipt.get('original_native_authorization_sha256') == self.identity['authorization_sha256']
                and receipt.get('lock') == state['lock'], 'budget cap amendment receipt identity changed')
        checked_reference(receipt['before_state'])
        return AMENDED_COMBINED_CAP

    @exclusive_update
    def amend_combined_cap(self, authorization_path, *, expected_authorization_sha256, expected_state_sha256):
        """Caller holds all frozen batch writers before this original native lease."""
        state = self._state(RUNNER_OWNER, allow_stop=True)
        reference = file_reference(authorization_path)
        require(reference['sha256'] == expected_authorization_sha256, 'budget cap amendment authorization hash changed')
        authorization = self._cap_authorization(reference, state)
        if state.get('budget_cap_amendment') is not None:
            require(state['budget_cap_amendment']['authorization'] == reference,
                    'budget cap amendment already has another authorization')
            self._effective_combined_cap(state)
            return {'amendment': state['budget_cap_amendment'], 'state_sha256': file_reference(self.state_path)['sha256'],
                    'snapshot': self.snapshot()}
        before_raw, before = read_json(self.state_path)
        require(before == state and sha(before_raw) == expected_state_sha256 == authorization['prior_state_sha256'],
                'budget cap amendment previous state changed')
        require(not any(row['status'] in ('reserved', 'sending') for row in state['runner_intents'].values()),
                'budget cap amendment has a live runner send')
        seen = set()
        freezes = authorization.get('freeze_set')
        require(isinstance(freezes, list) and len(freezes) == 3, 'budget cap amendment freeze set invalid')
        for freeze_ref in freezes:
            freeze_path = checked_reference(freeze_ref)
            _, frozen = read_json(freeze_path)
            cfg = frozen['config']
            batch = plain(cfg['hosted_rounds']['batch_root'])
            _, period = read_json(checked_reference(cfg['budget']['period_authorization']))
            require(frozen.get('simulation') is False and cfg['experiment_id'] in CAP_FREEZE_EXPERIMENTS
                    and cfg['experiment_id'] not in seen and batch / 'freeze.json' == freeze_path
                    and period.get('period_id') == INCREMENTAL_PERIOD and period.get('authority_id') == AUTHORITY_ID
                    and period.get('authority_lock') == str(self.lock_path)
                    and period.get('successor_grant_sha256') == authorization['successor_grant_sha256']
                    and period.get('aggregate_limit_cny') == '120' and period.get('release_limit_cny') == '5',
                    'budget cap amendment frozen period changed')
            seen.add(cfg['experiment_id'])
            for pattern in ('*/tasks/*/workspace/output/process-intent.json',
                            '*/tasks/*/preparation-attempts/*/workspace/output/process-intent.json'):
                for intent in (batch / 'cases').glob(pattern):
                    _, entered = read_json(intent)
                    _, exited = read_json(intent.with_name('process-exit.json'))
                    require(entered and all(exited.get(key) == value for key, value in entered.items()),
                            'budget cap amendment runner process not closed')
        require(seen == CAP_FREEZE_EXPERIMENTS, 'budget cap amendment freeze set incomplete')
        for stage in (self.root / 'runner-stages').glob('*/stage.json'):
            require(read_json(stage)[1] == read_json(stage.with_name('closed.json'))[1],
                    'budget cap amendment gateway stage not closed')
        release_before = self.release_ledger.read_bytes()
        self._release_totals(state)
        self._runner_totals(state)
        folder = self.root / 'cap-amendments' / reference['sha256']
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        require(self._safe_owner(folder.lstat(), stat.S_ISDIR), 'budget cap amendment archive is not private')
        before_path = folder / 'before-state.json'
        if not before_path.exists():
            with before_path.open('xb') as stream:
                stream.write(before_raw)
                stream.flush()
                os.fsync(stream.fileno())
            before_path.chmod(0o600)
        require(before_path.read_bytes() == before_raw, 'budget cap amendment previous archive changed')
        preserved = {key: sha(encoded(state[key])) for key in ('runner_intents', 'legacy_opening', 'handoff', 'lock')}
        receipt = {'schema': CAP_RECEIPT_SCHEMA, 'authorization': reference,
                   'previous_state_sha256': sha(before_raw), 'before_state': file_reference(before_path),
                   'original_native_authorization_sha256': self.identity['authorization_sha256'],
                   'previous_combined_cap_cny': '120', 'effective_combined_cap_cny': '200', 'additional_cap_cny': '80',
                   'preserved': preserved, 'release_ledger_sha256': sha(release_before), 'lock': state['lock'],
                   'amended_at': aware(self.clock()).isoformat()}
        receipt_path = folder / 'receipt.json'
        if receipt_path.exists():
            existing = read_json(receipt_path)[1]
            require({key: value for key, value in existing.items() if key != 'amended_at'} ==
                    {key: value for key, value in receipt.items() if key != 'amended_at'},
                    'budget cap amendment immutable receipt changed')
            receipt = existing
        else:
            write_state(receipt_path, receipt)
        state['budget_cap_amendment'] = {**receipt, 'receipt': file_reference(receipt_path)}
        require({key: value for key, value in state.items() if key != 'budget_cap_amendment'} == before
                and self.release_ledger.read_bytes() == release_before, 'budget cap amendment changed accounting')
        write_state(self.state_path, state)
        return {'amendment': state['budget_cap_amendment'], 'state_sha256': file_reference(self.state_path)['sha256'],
                'snapshot': self.snapshot()}

    @exclusive_update
    def handoff(self, terminal_receipt, *, expected_sha256, successor_authorization_sha256):
        state = self._state(RELEASE_OWNER)
        require(isinstance(successor_authorization_sha256, str)
                and SHA256.fullmatch(successor_authorization_sha256), 'successor authorization identity required')
        path = plain(terminal_receipt)
        raw, terminal = read_json(path)
        spent, held, digest, stopped = self._release_totals(state)
        require(digest and not held and not stopped, 'release has unresolved, active or peak settlement')
        require(path.is_relative_to(self.output) and sha(raw) == expected_sha256
                and isinstance(terminal, dict) and terminal.get('schema') == 'evidence-release-budget-terminal-v1'
                and terminal.get('scope') == RELEASE_SCOPE and terminal.get('status') in ('completed', 'stopped')
                and terminal.get('ledger_sha256') == digest, 'release terminal evidence identity invalid')
        state['owner'] = RUNNER_OWNER
        state['handoff'] = {'terminal_sha256': expected_sha256, 'release_ledger_sha256': digest,
                            'release_spent_cny': money(spent), 'at': aware(self.clock()).isoformat(),
                            'successor_authorization_sha256': successor_authorization_sha256}
        write_state(self.state_path, state)

    @exclusive_update
    def reserve_runner(self, intent_id, *, account_balance_cny, max_seconds,
                       unreflected_commitments_cny=None, intent=None, stage_request=None, parallel_claim=None):
        state = self._state(RUNNER_OWNER)
        require(isinstance(intent_id, str) and SHA256.fullmatch(intent_id)
                and intent_id not in state['runner_intents'], 'runner request identity invalid or already reserved')
        now = aware(self.clock())
        require(type(max_seconds) in (int, float) and 0 < max_seconds <= 600
                and offpeak_interval(now, math.ceil(max_seconds)), 'runner request requires full offpeak window')
        remaining = self.snapshot()
        if parallel_claim is None:
            require(not remaining['halted'], 'a prior intent remains unresolved')
        else:
            claim = self._checked_parallel_claim(state,parallel_claim,stage_request,worker=True)
            self.require_account_ready(parallel_claim=parallel_claim)
            require(isinstance(intent,dict) and intent.get('stage_sha256') == claim['request_sha256'],
                    'parallel reservation stage differs from claim')
            require(remaining['parallel_dispatch_allowed'], 'a prior intent remains unresolved')
            require(not any(r['status'] in ('reserved','sending','unknown') and
                            r.get('parallel_claim') == parallel_claim for r in state['runner_intents'].values()),
                    'parallel worker already has an open request')
        if remaining['runner_unknown_isolations']:
            require(isinstance(stage_request, dict) and isinstance(intent, dict)
                    and sha(encoded(stage_request)) == intent.get('stage_sha256')
                    and stage_request.get('task_id') == sha(encoded({key: value for key, value in stage_request.items()
                                                                    if key != 'task_id'}))[:32]
                    and isinstance(stage_request.get('case_id'), str),
                    'runner isolated accounting requires exact stage identity')
            require(stage_request['case_id'] not in remaining['quarantined_case_ids'],
                    'runner isolated case cannot be dispatched again')
        minimum_commitments = self.legacy_account_commitments() + amount(remaining['quarantined_unknown_cny'])
        if parallel_claim is not None:
            # The GET can predate a different worker's reserve/settlement. Re-read
            # all current-period obligations under this original authority lock.
            minimum_commitments = self.legacy_account_commitments() + sum((amount(remaining[k]) for k in
                ('release_spent_cny','release_reserved_cny','runner_spent_cny','runner_reserved_cny')),Decimal(0))
        commitments = minimum_commitments if unreflected_commitments_cny is None else amount(unreflected_commitments_cny)
        if parallel_claim is not None:
            commitments = max(commitments,minimum_commitments)
        else:
            require(commitments >= minimum_commitments, 'cash snapshot omitted unresolved legacy commitments')
        cash_headroom=amount(account_balance_cny)-commitments
        if parallel_claim is not None and cash_headroom < RESERVE_CNY:
            registration=state['parallel_admission']
            value=self._pause_account_value(self._account_wait_state(registration),dict(
                code='runner_account_insufficient_balance',retryable=False,retry_after_seconds=0),now)
            registration['account_wait']=value;write_state(self.state_path,state)
            raise ParallelAccountWait(value,now)
        limits = [amount(remaining['combined_remaining_cny']), cash_headroom]
        if self.legacy_project_gate:
            limits.append(amount(remaining['project_remaining_cny']))
        require(min(limits) >= RESERVE_CNY, 'insufficient shared CNY reservation')
        row = {'status': 'reserved', 'reserve_cny': money(RESERVE_CNY), 'reserved_at': now.isoformat(),
               'max_seconds': math.ceil(max_seconds)}
        if intent is not None:
            require(not self.legacy_project_gate, 'runner transaction requires an incremental period')
            self._check_runner_intent(intent_id, intent)
            require(not any(existing.get('intent', {}).get('stage_sha256') == intent['stage_sha256']
                            and existing['intent']['payload_sha256'] == intent['payload_sha256']
                            for existing in state['runner_intents'].values()), 'runner payload has a prior intent')
            row['intent'] = intent
        if parallel_claim is not None:
            row['parallel_claim'] = deepcopy(parallel_claim)
        state['runner_intents'][intent_id] = row
        write_state(self.state_path, state)

    @exclusive_update
    def mark_runner_sending(self, intent_id, *, parallel_claim=None):
        state = self._state(RUNNER_OWNER)
        row = state['runner_intents'].get(intent_id, {})
        if row.get('parallel_claim') is not None:
            require(parallel_claim == row['parallel_claim'], 'parallel sending claim changed')
            claim = self._checked_parallel_claim(state,parallel_claim,worker=True)
            self.require_account_ready(parallel_claim=parallel_claim)
            require(row['intent']['stage_sha256'] == claim['request_sha256'], 'parallel sending stage changed')
            require(self.snapshot()['parallel_dispatch_allowed'], 'parallel sending accounting remains unresolved')
        else:
            require(parallel_claim is None, 'serial intent cannot borrow a parallel claim')
        now = aware(self.clock())
        require(row.get('status') == 'reserved' and row.get('intent')
                and 0 <= (now - aware(row['reserved_at'])).total_seconds() < row['max_seconds']
                and offpeak_interval(now, row['max_seconds']), 'runner sending requires an open valley reservation')
        row.update(status='sending', sent_at=now.isoformat())
        write_state(self.state_path, state)

    @exclusive_update
    def cancel_runner(self, intent_id):
        state = self._state(RUNNER_OWNER, allow_stop=True)
        row = state['runner_intents'].get(intent_id, {})
        self._parallel_row_owner(state,row)
        require(row.get('status') == 'reserved' and row.get('intent') and 'sent_at' not in row,
                'only a runner reservation without a send intent can be canceled')
        row.update(status='canceled', canceled_at=aware(self.clock()).isoformat())
        write_state(self.state_path, state)

    @exclusive_update
    def settle_runner(self, intent_id, *, usage, response_sha256):
        state = self._state(RUNNER_OWNER, allow_stop=True)
        row = state['runner_intents'].get(intent_id, {})
        self._parallel_row_owner(state,row)
        intent = row.get('intent')
        require(row.get('status') == ('sending' if intent else 'reserved') and isinstance(response_sha256, str)
                and SHA256.fullmatch(response_sha256), 'runner intent or response identity invalid')
        self._settle_runner_row(state, row, usage, response_sha256,
                                aware(row.get('sent_at', row['reserved_at'])), aware(self.clock()))

    def _settle_runner_row(self, state, row, usage, response_sha256, start, now, *, write=True):
        elapsed = (now - start).total_seconds()
        require(0 <= elapsed <= row['max_seconds'] and offpeak_interval(start, math.ceil(elapsed)),
                'runner settlement tariff unconfirmed; preserve reservation')
        intent = row.get('intent')
        usage = valid_usage(usage, intent['output_token_limit'] if intent else 16000)
        require(not intent or usage['prompt_tokens'] <= intent['input_token_upper_bound'],
                'runner response exceeds reserved input token envelope')
        charge = _charge(usage, 'off_peak')
        require(charge <= RESERVE_CNY, 'runner charge exceeds reserved ceiling')
        row.update(status='settled', actual_cny=money(charge), usage=usage, response_sha256=response_sha256)
        if write:write_state(self.state_path, state)

    @exclusive_update
    def mark_runner_unknown(self, intent_id):
        state = self._state(RUNNER_OWNER, allow_stop=True)
        row = state['runner_intents'].get(intent_id, {})
        self._parallel_row_owner(state,row)
        require(row.get('status') in ('reserved', 'sending'), 'runner reservation is not open')
        row['status'] = 'unknown'
        write_state(self.state_path, state)

    @exclusive_update
    def recover_runner(self, intent_id, *, response_receipt, expected_sha256):
        state = self._state(RUNNER_OWNER, allow_stop=True)
        row = state['runner_intents'].get(intent_id, {})
        self._parallel_row_owner(state,row)
        path = plain(response_receipt)
        require(path.is_relative_to(self.root) and self._safe_owner(path.lstat(), stat.S_ISREG),
                'runner recovery receipt is not a private authority file')
        raw, receipt = read_json(path)
        require(row.get('status') in ('sending', 'unknown') and row.get('intent') and row.get('sent_at')
                and sha(raw) == expected_sha256 and isinstance(receipt, dict)
                and receipt.get('schema') == 'evidence-release-runner-response-v1'
                and receipt.get('intent_id') == intent_id and receipt.get('sent_at') == row['sent_at']
                and receipt.get('payload_sha256') == row['intent']['payload_sha256']
                and isinstance(receipt.get('response_sha256'), str) and SHA256.fullmatch(receipt['response_sha256']),
                'runner recovery receipt does not match the native send intent')
        end = aware(receipt.get('completed_at'))
        require(end <= aware(self.clock()), 'runner recovery receipt time is in the future')
        self._settle_runner_row(state, row, receipt.get('usage'), receipt['response_sha256'], aware(row['sent_at']), end)
