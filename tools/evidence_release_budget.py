"""One native budget authority for the 0.6.1 release and a later Runner200 handoff."""

from contextlib import contextmanager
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
RELEASE_WINDOW_SECONDS = 1205


class ReleaseBudgetBlocked(TrialProxyBlocked):
    """Decline a launch or reservation without carrying credentials or raw responses."""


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
    path = plain(path)
    require(path.is_file(), 'budget evidence file is missing')

    def unique(pairs):
        mapping = dict(pairs)
        require(len(mapping) == len(pairs), 'duplicate budget JSON field')
        return mapping

    try:
        raw = path.read_bytes()
        return raw, json.loads(raw, object_pairs_hook=unique)
    except (ValueError, OSError):
        raise ReleaseBudgetBlocked('budget evidence cannot be read') from None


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
        require(os.name == 'posix' and self.root == AUTHORITY_ROOT and self.output == RELEASE_OUTPUT_ROOT,
                'budget authority and release output require canonical native roots')
        self.state_path = self.root / 'authority.json'
        self.lock_path = self.root / 'authority.lock'
        self.release_ledger = self.output / 'model-proxy/trial-ledger.json'
        self._fd = self._owner = None
        self._lease_guard = Lock()
        self._state_guard = RLock()
        raw, authorization = read_json(self.authorization_path)
        expected = {
            'schema': 'evidence-release-budget-authorization-v1', 'authority_id': AUTHORITY_ID,
            'release_scope': RELEASE_SCOPE, 'combined_cap_cny': '120', 'release_cap_cny': '5',
            'legacy_cap_cny': '200', 'offpeak_only': True, 'authority_root': str(self.root),
            'release_runtime': str(self.output), 'project_ledger': str(PROJECT_LEDGER),
            'external_project_committed_cny': money(EXTERNAL_COMMITTED),
        }
        require(isinstance(authorization, dict) and all(authorization.get(key) == value
                for key, value in expected.items()) and authorization.get('offpeak_only') is True
                and isinstance(authorization.get('source_thread'), str) and authorization['source_thread'].strip()
                and aware(authorization.get('issued_at')) <= aware(self.clock()),
                'budget authorization identity invalid')
        self.identity = {
            'schema': 'evidence-release-budget-state-v1', 'authority_id': AUTHORITY_ID,
            'authorization_sha256': sha(raw), 'release_ledger': str(self.release_ledger),
            'combined_cap_cny': '120', 'release_cap_cny': '5', 'project_cap_cny': '200',
        }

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
    def lease(self, owner=RELEASE_OWNER, *, successor_authorization_sha256=None):
        import fcntl

        require(owner in (RELEASE_OWNER, RUNNER_OWNER), 'budget owner is invalid')
        require(self._lease_guard.acquire(blocking=False), 'budget owner already holds a lease')
        fd = None
        try:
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
                require(not os.path.lexists(self.release_ledger), 'release ledger exists before authority claim')
                write_state(self.state_path, {**self.identity, 'lock': binding, 'owner': RELEASE_OWNER,
                            'release_claimed': False, 'handoff': None, 'runner_intents': {}})
            self._fd, self._owner = fd, owner
            state = self._state()
            if owner == RUNNER_OWNER:
                require(state['handoff']['successor_authorization_sha256'] == successor_authorization_sha256,
                        'successor authorization identity mismatch')
            self._project_remaining()
            yield self
        finally:
            with self._state_guard:
                self._fd = self._owner = None
                if fd is not None:
                    os.close(fd)
            self._lease_guard.release()

    def _state(self, expected_owner=None):
        require(self._fd is not None and (expected_owner is None or self._owner == expected_owner),
                'budget owner has no matching lease')
        require(not os.path.lexists(self.root / 'STOP'), 'shared budget STOP is present')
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
        return state

    def _project_remaining(self):
        _, data = read_json(PROJECT_LEDGER)
        require(isinstance(data, dict) and data.get('schema') == 'evident.budget.v1'
                and data.get('run_id') == PROJECT_RUN_ID and data.get('limit_cny') == 200
                and isinstance(data.get('records'), list), 'old project budget identity changed')
        records = data['records']
        require(len(records) >= PROJECT_BASELINE_COUNT
                and sha(encoded(records[:PROJECT_BASELINE_COUNT])) == PROJECT_BASELINE_SHA256,
                'historical project charges or unknown reserves changed')
        consumed = EXTERNAL_COMMITTED
        identities = set()
        for row in records:
            require(isinstance(row, dict) and isinstance(row.get('id'), str) and row['id'] not in identities
                    and row.get('status') in ('settled', 'unsettled', 'reserved', 'unknown'),
                    'old project reservation record invalid')
            identities.add(row['id'])
            key = 'cost_cny' if row['status'] == 'settled' else 'reservation_cny'
            consumed += amount(row.get(key))
        return max(Decimal(0), PROJECT_CAP - consumed)

    def project_remaining(self):
        """Return gross release headroom. TrialProxy subtracts its own ledger once."""
        self._state(RELEASE_OWNER)
        return min(RELEASE_CAP, COMBINED_CAP, self._project_remaining())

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
                          peak_allowed=False, check_dispatch=dispatch_guard, clock=self.clock)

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
                    and row.get('status') in ('reserved', 'unknown', 'settled')
                    and amount(row.get('reserve_cny')) == RESERVE_CNY, 'release intent invalid')
            if row['status'] == 'settled':
                tier = row.get('settlement_tier')
                charge = amount(row.get('actual_cny'))
                require(tier in ('peak', 'off_peak') and charge <= RESERVE_CNY
                        and charge == _charge(valid_usage(row.get('usage'), 16000), tier),
                        'release settlement invalid')
                spent += charge
                stopped |= tier != 'off_peak'
            else:
                held += RESERVE_CNY
        require(spent + held <= RELEASE_CAP, 'release subcap exceeded')
        return spent, held, digest, stopped

    @staticmethod
    def _runner_totals(state):
        spent = held = Decimal(0)
        for key, row in state['runner_intents'].items():
            require(SHA256.fullmatch(key) and row.get('status') in ('reserved', 'unknown', 'settled')
                    and amount(row.get('reserve_cny')) == RESERVE_CNY, 'runner intent invalid')
            if row['status'] == 'settled':
                charge = amount(row.get('actual_cny'))
                require(charge <= RESERVE_CNY and isinstance(row.get('response_sha256'), str)
                        and SHA256.fullmatch(row['response_sha256'])
                        and charge == _charge(valid_usage(row.get('usage'), 16000), 'off_peak'),
                        'runner settlement invalid')
                spent += charge
            else:
                held += RESERVE_CNY
        return spent, held

    def snapshot(self):
        state = self._state()
        release_spent, release_held, digest, stopped = self._release_totals(state)
        runner_spent, runner_held = self._runner_totals(state)
        total = release_spent + release_held + runner_spent + runner_held
        require(total <= COMBINED_CAP, 'combined budget exceeded')
        return {
            'authority_id': AUTHORITY_ID, 'owner': state['owner'], 'release_ledger_sha256': digest,
            'release_spent_cny': money(release_spent), 'release_reserved_cny': money(release_held),
            'runner_spent_cny': money(runner_spent), 'runner_reserved_cny': money(runner_held),
            'combined_remaining_cny': money(COMBINED_CAP - total),
            'project_remaining_cny': money(max(Decimal(0), self._project_remaining() - total)),
            'halted': bool(stopped or release_held or runner_held),
        }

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
    def reserve_runner(self, intent_id, *, account_balance_cny, max_seconds):
        state = self._state(RUNNER_OWNER)
        require(isinstance(intent_id, str) and SHA256.fullmatch(intent_id)
                and intent_id not in state['runner_intents'], 'runner request identity invalid or already reserved')
        now = aware(self.clock())
        require(type(max_seconds) in (int, float) and 0 < max_seconds <= 600
                and offpeak_interval(now, math.ceil(max_seconds)), 'runner request requires full offpeak window')
        remaining = self.snapshot()
        require(not remaining['halted'], 'a prior intent remains unresolved')
        require(min(amount(remaining['combined_remaining_cny']), amount(remaining['project_remaining_cny']),
                    amount(account_balance_cny)) >= RESERVE_CNY, 'insufficient shared CNY reservation')
        state['runner_intents'][intent_id] = {'status': 'reserved', 'reserve_cny': money(RESERVE_CNY),
                                             'reserved_at': now.isoformat(),
                                             'max_seconds': math.ceil(max_seconds)}
        write_state(self.state_path, state)

    @exclusive_update
    def settle_runner(self, intent_id, *, usage, response_sha256):
        state = self._state(RUNNER_OWNER)
        row = state['runner_intents'].get(intent_id, {})
        require(row.get('status') == 'reserved' and isinstance(response_sha256, str)
                and SHA256.fullmatch(response_sha256), 'runner intent or response identity invalid')
        start = aware(row['reserved_at'])
        now = aware(self.clock())
        elapsed = (now - start).total_seconds()
        require(0 <= elapsed <= row['max_seconds'] and offpeak_interval(start, math.ceil(elapsed)),
                'runner settlement tariff unconfirmed; preserve reservation')
        usage = valid_usage(usage, 16000)
        charge = _charge(usage, 'off_peak')
        require(charge <= RESERVE_CNY, 'runner charge exceeds reserved ceiling')
        row.update(status='settled', actual_cny=money(charge), usage=usage, response_sha256=response_sha256)
        write_state(self.state_path, state)

    @exclusive_update
    def mark_runner_unknown(self, intent_id):
        state = self._state(RUNNER_OWNER)
        row = state['runner_intents'].get(intent_id, {})
        require(row.get('status') == 'reserved', 'runner reservation is not open')
        row['status'] = 'unknown'
        write_state(self.state_path, state)
