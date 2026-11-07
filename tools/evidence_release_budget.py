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
ISOLATION_TARGET = {
    'intent_id': '78d62054353172e665dc2b73aaf20c2c64c1b28262a0bcf1b8fcf4a44184f5aa',
    'task_id': '4b62be7a3c13eb0f4b841ad51e14a635',
    'case_id': 'launchpad-mantic-arm64-amd64-spirv-llvm-translator-15-3b9504cc9bc6',
    'freeze_sha256': '70df06aaf41fddc75c43560c18ad093c3d941c8d5e2a880065e29dd0aa221ee6',
    'request_sha256': '7d043d535e9c07b3c36c584c2bbe9f628bbae94ad2c575c7eafb696a56557330',
}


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


def file_reference(path):
    path = plain(path)
    raw = path.read_bytes()
    return {'path': str(path), 'bytes': len(raw), 'sha256': sha(raw)}


def checked_reference(reference):
    require(isinstance(reference, dict) and set(reference) == {'path', 'bytes', 'sha256'},
            'budget amendment evidence reference invalid')
    path = plain(reference['path'])
    require(path.is_file() and file_reference(path) == reference, 'budget amendment evidence identity changed')
    return path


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
            require(not self._reconcile_only or method.__name__ in
                    ('cancel_runner', 'recover_runner', 'mark_runner_unknown', 'amend_combined_cap',
                     'isolate_runner_unknown'),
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
        self._observe_only = self._reconcile_only = False
        self._lease_guard = Lock()
        self._state_guard = RLock()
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
              observe_only=False, reconcile_only=False):
        import fcntl

        require(owner in (RELEASE_OWNER, RUNNER_OWNER), 'budget owner is invalid')
        require(not (observe_only and reconcile_only) and (not reconcile_only or owner == RUNNER_OWNER),
                'budget lease mode is invalid')
        require(self._lease_guard.acquire(blocking=False), 'budget owner already holds a lease')
        fd = None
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
                require(not observe_only and not reconcile_only, 'budget authority has no state to inspect')
                require(not os.path.lexists(self.release_ledger), 'release ledger exists before authority claim')
                write_state(self.state_path, {**self.identity, 'lock': binding, 'owner': RELEASE_OWNER,
                            'release_claimed': False, 'handoff': None, 'runner_intents': {}})
            self._fd, self._owner = fd, owner
            self._observe_only, self._reconcile_only = observe_only, reconcile_only
            state = self._state()
            if owner == RUNNER_OWNER:
                require(state['handoff']['successor_authorization_sha256'] == successor_authorization_sha256,
                        'successor authorization identity mismatch')
            if self.legacy_project_gate:
                self._project_remaining()
            yield self
        finally:
            with self._state_guard:
                self._fd = self._owner = None
                self._observe_only = self._reconcile_only = False
                if fd is not None:
                    os.close(fd)
            self._lease_guard.release()

    def _state(self, expected_owner=None, *, allow_stop=False):
        require(self._fd is not None and (expected_owner is None or self._owner == expected_owner),
                'budget owner has no matching lease')
        require(allow_stop or self._observe_only or self._reconcile_only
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
        return result

    def _isolation_authorization(self, reference, state):
        _, authorization = read_json(checked_reference(reference))
        expected = {'schema': ISOLATION_AUTH_SCHEMA, 'scope': 'isolate_unknown_case_preserve_reservation',
                    'authority_id': AUTHORITY_ID, 'period_id': INCREMENTAL_PERIOD,
                    'authority_lock': str(self.lock_path), 'reservation_cny': money(RESERVE_CNY),
                    'successor_grant_sha256': state['handoff']['successor_authorization_sha256'], **ISOLATION_TARGET}
        require(authorization.get('explicit_human_authorization') is True
                and all(authorization.get(key) == value for key, value in expected.items())
                and isinstance(authorization.get('prior_state_sha256'), str)
                and SHA256.fullmatch(authorization['prior_state_sha256'])
                and self.issued_at <= aware(authorization.get('issued_at')) <= aware(self.clock()),
                'runner unknown isolation authorization invalid')
        require(checked_reference(authorization['native_writer']) == Path(__file__).resolve(),
                'runner unknown isolation writer changed')
        for key in ('authorization_evidence', 'effective_gateway', 'runner_review'):
            checked_reference(authorization[key])
        return authorization

    def _validated_runner_isolations(self, state):
        isolations = state.get('runner_unknown_isolations', {})
        require(isinstance(isolations, dict), 'runner unknown isolation registry invalid')
        for key, record in isolations.items():
            require(key == ISOLATION_TARGET['intent_id'] and isinstance(record, dict),
                    'runner unknown isolation is outside authorized intent')
            authorization = self._isolation_authorization(record['authorization'], state)
            _, receipt = read_json(checked_reference(record['receipt']))
            require(receipt == {name: value for name, value in record.items() if name != 'receipt'}
                    and receipt.get('schema') == ISOLATION_RECEIPT_SCHEMA
                    and all(receipt.get(name) == value for name, value in ISOLATION_TARGET.items())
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
    def isolate_runner_unknown(self, authorization_path, *, expected_authorization_sha256, expected_state_sha256):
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

    def _cap_authorization(self, reference, state):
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
        require(checked_reference(authorization['native_writer']) == Path(__file__).resolve(),
                'budget cap amendment native writer changed')
        for key in ('authorization_evidence', 'effective_gateway', 'runner_review'):
            checked_reference(authorization[key])
        return authorization

    def _effective_combined_cap(self, state):
        amendment = state.get('budget_cap_amendment')
        if amendment is None:
            return COMBINED_CAP
        require(isinstance(amendment, dict), 'budget cap amendment receipt invalid')
        authorization = self._cap_authorization(amendment['authorization'], state)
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
                       unreflected_commitments_cny=None, intent=None, stage_request=None):
        state = self._state(RUNNER_OWNER)
        require(isinstance(intent_id, str) and SHA256.fullmatch(intent_id)
                and intent_id not in state['runner_intents'], 'runner request identity invalid or already reserved')
        now = aware(self.clock())
        require(type(max_seconds) in (int, float) and 0 < max_seconds <= 600
                and offpeak_interval(now, math.ceil(max_seconds)), 'runner request requires full offpeak window')
        remaining = self.snapshot()
        require(not remaining['halted'], 'a prior intent remains unresolved')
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
        commitments = minimum_commitments if unreflected_commitments_cny is None else amount(unreflected_commitments_cny)
        require(commitments >= minimum_commitments, 'cash snapshot omitted unresolved legacy commitments')
        limits = [amount(remaining['combined_remaining_cny']), amount(account_balance_cny) - commitments]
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
        state['runner_intents'][intent_id] = row
        write_state(self.state_path, state)

    @exclusive_update
    def mark_runner_sending(self, intent_id):
        state = self._state(RUNNER_OWNER)
        row = state['runner_intents'].get(intent_id, {})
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
        require(row.get('status') == 'reserved' and row.get('intent') and 'sent_at' not in row,
                'only a runner reservation without a send intent can be canceled')
        row.update(status='canceled', canceled_at=aware(self.clock()).isoformat())
        write_state(self.state_path, state)

    @exclusive_update
    def settle_runner(self, intent_id, *, usage, response_sha256):
        state = self._state(RUNNER_OWNER, allow_stop=True)
        row = state['runner_intents'].get(intent_id, {})
        intent = row.get('intent')
        require(row.get('status') == ('sending' if intent else 'reserved') and isinstance(response_sha256, str)
                and SHA256.fullmatch(response_sha256), 'runner intent or response identity invalid')
        self._settle_runner_row(state, row, usage, response_sha256,
                                aware(row.get('sent_at', row['reserved_at'])), aware(self.clock()))

    def _settle_runner_row(self, state, row, usage, response_sha256, start, now):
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
        write_state(self.state_path, state)

    @exclusive_update
    def mark_runner_unknown(self, intent_id):
        state = self._state(RUNNER_OWNER, allow_stop=True)
        row = state['runner_intents'].get(intent_id, {})
        require(row.get('status') in ('reserved', 'sending'), 'runner reservation is not open')
        row['status'] = 'unknown'
        write_state(self.state_path, state)

    @exclusive_update
    def recover_runner(self, intent_id, *, response_receipt, expected_sha256):
        state = self._state(RUNNER_OWNER, allow_stop=True)
        row = state['runner_intents'].get(intent_id, {})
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
