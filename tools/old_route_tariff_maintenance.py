"""Single-owner maintenance of sealed old-route controller epochs.

This module has no network, process launcher, credentials or budget writer. The
injected hooks retain those existing responsibilities and their original locks.
Use ``with controller.owner():`` around a maintenance loop. Each tick also holds
an exclusive lock. A durable launch intent is reconciled, never blindly retried.

Native75 settles only the current 0.02/1/4 price tuple. A changed price is saved
as evidence and causes a recoverable wait; it never changes historical pricing.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import os
from pathlib import Path
import secrets


SCHEMA = 'buildbench-old-route-tariff-maintenance-state-v1'
RATES = {'cache_hit': Decimal('0.02'), 'input': Decimal('1'), 'output': Decimal('4')}


class MaintenanceBusy(RuntimeError):
    """A different maintenance owner currently holds the lifecycle lock."""


def _raw(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
        allow_nan=False).encode('utf8')


def _digest(value):
    return hashlib.sha256(_raw(value)).hexdigest()


def _time(value):
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError('maintenance time must have a timezone')
    return parsed.astimezone(timezone.utc)


def _iso(value):
    return _time(value).isoformat()


def _ref(path):
    raw = path.read_bytes()
    return dict(path=str(path), bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())


def _checked(reference):
    if not isinstance(reference, dict):
        raise ValueError('plain absolute reference required')
    path = Path(reference['path'])
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError('plain absolute reference required')
    raw = path.read_bytes()
    if (type(reference.get('bytes')) is not int or len(raw) != reference['bytes']
            or hashlib.sha256(raw).hexdigest() != reference['sha256']):
        raise ValueError('maintenance reference changed')
    return raw


def _directory_sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _once(path, value):
    raw = _raw(value)
    with path.open('xb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    _directory_sync(path.parent)


def _replace(path, value):
    temporary = path.with_name(path.name + '.tmp-' + secrets.token_hex(12))
    with temporary.open('xb') as stream:
        stream.write(_raw(value))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    _directory_sync(path.parent)


class MaintenanceController:
    def __init__(self, root, *, identity, initial_child, initial_tariff,
                 refresh_ahead_seconds=1800, minimum_start_seconds=1320,
                 retry_base_seconds=30, retry_max_seconds=900):
        self.root = Path(root).absolute()
        if self.root.is_symlink():
            raise ValueError('maintenance root cannot be a symbolic link')
        self.identity = deepcopy(identity)
        self.initial_child = deepcopy(initial_child)
        self.initial_tariff = deepcopy(initial_tariff)
        self.refresh_ahead = refresh_ahead_seconds
        self.minimum_start = minimum_start_seconds
        self.retry_base = retry_base_seconds
        self.retry_max = retry_max_seconds
        if (any(type(v) is not int or v <= 0 for v in
                (refresh_ahead_seconds, minimum_start_seconds, retry_base_seconds, retry_max_seconds))
                or retry_base_seconds > retry_max_seconds):
            raise ValueError('positive bounded maintenance intervals required')
        self.binding = dict(identity=self.identity, initial_child=self.initial_child,
            initial_tariff=self.initial_tariff, refresh_ahead_seconds=refresh_ahead_seconds,
            minimum_start_seconds=minimum_start_seconds, retry_base_seconds=retry_base_seconds,
            retry_max_seconds=retry_max_seconds)
        self._owner_pid = None

    @contextmanager
    def owner(self, blocking=False):
        """Hold the sole maintenance lifecycle owner; never a native budget lock."""
        import fcntl
        if self._owner_pid == os.getpid():
            raise ValueError('maintenance owner context cannot be nested')
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / 'owner.lock'
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:
                raise MaintenanceBusy('another maintenance owner is active') from None
            self._owner_pid = os.getpid()
            yield self
        finally:
            self._owner_pid = None
            os.close(fd)

    def tick(self, now, hooks):
        """Observe/refresh, or start at most one reconciled successor epoch.

        Hook interface (all values are JSON): observe(now, child),
        refresh(now, refresh_id), prepare(now, epoch, tariff, previous_child),
        spawn(now, intent), reconcile_intent(now, intent). ``now`` is UTC ISO.
        ``spawn`` and ``reconcile_intent`` return status started/not_started/
        unknown, evidence, and child when started. A pre-existing launch intent
        is only reconciled, including a proven not_started intent.
        """
        if self._owner_pid != os.getpid():
            try:
                with self.owner():
                    return self.tick(now, hooks)
            except MaintenanceBusy:
                return dict(schema=SCHEMA, status='owner_busy')
        import fcntl
        fd = os.open(self.root / 'tick.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            return self._tick(_time(now), hooks)
        finally:
            os.close(fd)

    def _load(self, now):
        events = self.root / 'events'
        events.mkdir(exist_ok=True)
        pointer = self.root / 'current.json'
        anchor = None
        if pointer.exists():
            if pointer.is_symlink():
                raise ValueError('maintenance pointer cannot be a symbolic link')
            current = json.loads(pointer.read_bytes())
            if current.get('schema') != 'buildbench-old-route-tariff-maintenance-current-v1':
                raise ValueError('maintenance pointer schema changed')
            anchor = current['event']
            if Path(anchor['path']).parent != events:
                raise ValueError('maintenance pointer left its event directory')
            _checked(anchor)
        state = None
        previous = None
        anchor_seen = anchor is None
        for number, path in enumerate(sorted(events.glob('*.json')), 1):
            if path.name != f'{number:08d}.json' or path.is_symlink():
                raise ValueError('maintenance event history is incomplete')
            value = json.loads(path.read_bytes())
            if (value.get('schema') != SCHEMA or value.get('sequence') != number
                    or value.get('previous') != previous or value.get('binding') != self.binding):
                raise ValueError('maintenance identity or immutable history changed')
            state = value
            previous = _ref(path)
            anchor_seen = anchor_seen or previous == anchor
        if not anchor_seen:
            raise ValueError('maintenance pointer lost its immutable event')
        if state is None:
            state = dict(schema=SCHEMA, sequence=0, previous=None, binding=self.binding,
                identity_sha256=_digest(self.identity), child=self.initial_child,
                active_tariff=self.initial_tariff, tariff_history=[self.initial_tariff],
                children=[self.initial_child], epoch=0, refresh_number=0, refresh_failures=0,
                refresh_intent=None, prepare_intent=None, launch_intent=None,
                launch_history=[], retired_preparations=[], status='adopted', last_tick_at=_iso(now))
            self._tariff(state['active_tariff'])
            state = self._save(state, 'adopted', now)
        # Every price proof stays immutable, including unsupported observations.
        for tariff in state['tariff_history']:
            self._tariff(tariff)
        if now < _time(state['last_tick_at']):
            raise ValueError('maintenance clock moved backwards')
        expected = dict(schema='buildbench-old-route-tariff-maintenance-current-v1', event=previous or
            _ref(events / f"{state['sequence']:08d}.json"))
        if not pointer.exists() or json.loads(pointer.read_bytes()) != expected:
            _replace(pointer, expected)
        return deepcopy(state)

    def _save(self, state, status, now, **changes):
        state.update(changes, status=status, last_tick_at=_iso(now))
        number = state['sequence'] + 1
        previous = None if number == 1 else _ref(self.root / 'events' / f'{number - 1:08d}.json')
        state.update(sequence=number, previous=previous)
        path = self.root / 'events' / f'{number:08d}.json'
        _once(path, state)
        _replace(self.root / 'current.json', dict(
            schema='buildbench-old-route-tariff-maintenance-current-v1', event=_ref(path)))
        return deepcopy(state)

    def _tariff(self, tariff):
        _checked(tariff['reference'])
        start, end, valley = (_time(tariff[k]) for k in ('valid_from', 'valid_until', 'offpeak_until'))
        if start >= end:
            raise ValueError('tariff validity interval is empty')
        rates = tariff.get('rates')
        if not isinstance(rates, dict) or set(rates) != set(RATES):
            raise ValueError('tariff rate fields are incomplete')
        try:
            parsed = {k: Decimal(v) for k, v in rates.items()}
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError('tariff prices must be decimal values') from None
        if any(not v.is_finite() or v < 0 for v in parsed.values()):
            raise ValueError('tariff prices must be finite and nonnegative')
        return parsed == RATES

    def _result(self, state, status, now, **changes):
        changes.setdefault('next_check_at', _iso(now + timedelta(seconds=self.retry_base)))
        return self._save(state, status, now, **changes)

    def _tick(self, now, hooks):
        state = self._load(now)
        if state['launch_intent'] is not None:
            return self._reconcile(state, now, hooks)
        try:
            observation = hooks.observe(_iso(now), deepcopy(state['child']))
            self._observation(observation)
            # Observation can finish after its reported current-valley boundary.
            now = self._clock(now, hooks)
        except Exception as error:
            return self._result(state, 'observation_unknown', now, error=type(error).__name__ + ': ' + str(error))
        state['observation'] = deepcopy(observation)
        if observation['remaining_work'] is False and self._idle(observation):
            return self._result(state, 'complete', now)
        tariff = state['active_tariff']
        due = (state.get('unsupported_tariff') is not None or state['refresh_intent'] is not None
            or now + timedelta(seconds=max(self.refresh_ahead, self.minimum_start + 120)) >= _time(tariff['valid_until']))
        if due:
            if state.get('next_refresh_at') and now < _time(state['next_refresh_at']):
                if observation['child_status'] == 'alive':
                    return self._result(state, 'observing', now)
                return self._result(state, 'refresh_backoff', now, next_check_at=state['next_refresh_at'])
            state = self._refresh(state, now, hooks)
            now = _time(state['last_tick_at'])
            if state['status'] in ('refresh_backoff', 'waiting_unsupported_tariff'):
                return state
            tariff = state['active_tariff']
        if observation['child_status'] == 'alive':
            return self._result(state, 'observing', now)
        if not self._idle(observation):
            return self._result(state, 'waiting_reconciliation', now)
        boundary = observation.get('next_offpeak_at')
        if boundary is not None and now < _time(boundary):
            return self._result(state, 'waiting_offpeak', now, next_check_at=_iso(boundary))
        if observation['admission_ready'] is not True:
            return self._result(state, 'waiting_admission', now)
        if (not self._tariff(tariff) or now < _time(tariff['valid_from'])
                or now + timedelta(seconds=self.minimum_start) > _time(tariff['valid_until'])
                or now + timedelta(seconds=self.minimum_start) > _time(tariff['offpeak_until'])):
            return self._result(state, 'waiting_tariff_horizon', now)
        epoch = state['epoch'] + 1
        contract = self._preparation_contract(hooks)
        expected_preparation = dict(epoch=epoch, tariff=tariff['reference'], previous_child=state['child'],
            preparation_contract=contract)
        if state['prepare_intent'] is not None and state['prepare_intent'] != expected_preparation:
            old = state['prepare_intent']
            pure_retirement = (state['launch_intent'] is None and contract is not None
                and old.get('preparation_contract') == contract and old.get('epoch') == epoch
                and old.get('previous_child') == state['child'] and old.get('tariff') != tariff['reference'])
            if not pure_retirement:
                return self._result(state, 'waiting_preparation_identity', now,
                    limitation='unknown preparation effects or changed predecessor cannot be retired automatically')
            retired = dict(schema='buildbench-old-route-retired-preparation-v1', preparation=deepcopy(old),
                retired_at=_iso(now), reason='price_proof_replaced_before_any_launch_intent',
                replacement_tariff=tariff['reference'], no_launch_intent=True, verified_contract=contract)
            state.setdefault('retired_preparations', []).append(retired)
            state = self._save(state, 'preparation_retired', now, epoch=epoch, prepare_intent=None,
                next_prepare_at=None)
            # Consume the old preparation number; never rewrite its sealed directory.
            epoch += 1
            expected_preparation = dict(epoch=epoch, tariff=tariff['reference'], previous_child=state['child'],
                preparation_contract=contract)
        if state['prepare_intent'] is None:
            state = self._save(state, 'preparing', now, prepare_intent=expected_preparation)
        if state.get('next_prepare_at') is not None and now < _time(state['next_prepare_at']):
            return self._result(state, 'prepare_blocked', now, next_check_at=state['next_prepare_at'])
        try:
            child = hooks.prepare(_iso(now), epoch, deepcopy(tariff), deepcopy(state['child']))
            if not isinstance(child, dict) or not child:
                raise ValueError('prepared child identity is missing')
        except Exception as error:
            now = self._clock(now, hooks)
            retry_at = _iso(now + timedelta(seconds=self._retry_delay(error, 1)))
            return self._result(state, 'prepare_blocked', now, next_prepare_at=retry_at,
                next_check_at=retry_at, error=type(error).__name__ + ': ' + str(error))
        now = self._clock(now, hooks)
        if (now + timedelta(seconds=self.minimum_start) > _time(tariff['valid_until'])
                or now + timedelta(seconds=self.minimum_start) > _time(tariff['offpeak_until'])):
            return self._result(state, 'waiting_tariff_horizon', now)
        intent = dict(schema='buildbench-old-route-maintenance-spawn-intent-v1', epoch=epoch,
            created_at=_iso(now), identity_sha256=state['identity_sha256'], prepared_child=child,
            tariff=tariff['reference'])
        intent['intent_id'] = _digest(intent)
        state = self._save(state, 'launch_intent', now, epoch=epoch, prepare_intent=None,
            launch_intent=intent)
        try:
            result = hooks.spawn(_iso(now), deepcopy(intent))
            return self._launch_result(state, now, result, spawned=True)
        except Exception as error:
            return self._result(state, 'launch_unknown', now, error=type(error).__name__ + ': ' + str(error))

    def _observation(self, value):
        if not isinstance(value, dict) or value.get('child_status') not in ('alive', 'dead', 'unknown'):
            raise ValueError('child process identity is unknown')
        for key in ('workers_dead', 'claims_closed', 'fees_reconciled', 'original_lock_available',
                    'reserved_or_sending', 'unresolved_intents', 'remaining_work', 'admission_ready'):
            if type(value.get(key)) is not bool:
                raise ValueError('observation safety field missing: ' + key)
        if value.get('next_offpeak_at') is not None:
            _time(value['next_offpeak_at'])
        if not isinstance(value.get('evidence'), dict):
            raise ValueError('observation evidence is missing')

    def _idle(self, value):
        return (value['child_status'] == 'dead' and all(value[k] is True for k in
            ('workers_dead', 'claims_closed', 'fees_reconciled', 'original_lock_available'))
            and value['reserved_or_sending'] is False and value['unresolved_intents'] is False)

    def _retry_delay(self, error, failures):
        local = min(self.retry_max, self.retry_base * 2 ** min(failures - 1, 20))
        hint = getattr(error, 'retry_after_seconds', None)
        if type(hint) in (int, float) and math.isfinite(hint) and hint > 0:
            # A provider's explicit wait is a lower bound, not a local cap.
            return max(local, hint)
        return local

    def _clock(self, now, hooks):
        if not callable(getattr(hooks, 'clock', None)):
            return now
        completed = _time(hooks.clock())
        if completed < now:
            raise ValueError('maintenance completion clock moved backwards')
        return completed

    def _preparation_contract(self, hooks):
        provider = getattr(hooks, 'preparation_contract', None)
        if not callable(provider):
            return None
        try:
            value = deepcopy(provider())
            if not isinstance(value, dict) or value.get('schema') != 'buildbench-old-route-metadata-preparation-contract-v1':
                return None
            flags = dict(metadata_and_readonly_GET_only=True, claims=False, funding=False,
                model_POST=False, controller_spawn=False, retire_before_spawn_only=True)
            if any(type(value.get(k)) is not bool or value[k] is not v for k, v in flags.items()):
                return None
            _checked(value['adapter_module'])
            for key in ('adapter_module', 'authorization', 'successor_plan'):
                if key not in value:
                    return None
                if value[key] is not None:
                    _checked(value[key])
                if key in self.identity and value[key] != self.identity[key]:
                    return None
            _raw(value)
            return value
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _refresh(self, state, now, hooks):
        if state['refresh_intent'] is None:
            number = state['refresh_number'] + 1
            intent = dict(number=number, created_at=_iso(now), identity_sha256=state['identity_sha256'])
            intent['refresh_id'] = _digest(intent)
            state = self._save(state, 'refresh_intent', now, refresh_number=number, refresh_intent=intent)
        try:
            proof = hooks.refresh(_iso(now), state['refresh_intent']['refresh_id'])
            now = self._clock(now, hooks)
            compatible = self._tariff(proof)
            if not _time(proof['valid_from']) <= now < _time(proof['valid_until']):
                raise ValueError('refreshed proof is not currently valid')
        except Exception as error:
            now = self._clock(now, hooks)
            failures = state['refresh_failures'] + 1
            delay = self._retry_delay(error, failures)
            return self._result(state, 'refresh_backoff', now, refresh_intent=None,
                refresh_failures=failures, next_refresh_at=_iso(now + timedelta(seconds=delay)),
                next_check_at=_iso(now + timedelta(seconds=delay)), error=type(error).__name__ + ': ' + str(error))
        state['tariff_history'].append(deepcopy(proof))
        if not compatible:
            return self._result(state, 'waiting_unsupported_tariff', now, refresh_intent=None,
                refresh_failures=0, unsupported_tariff=proof,
                next_refresh_at=_iso(now + timedelta(seconds=self.retry_max)),
                limitation='Native75 supports only cache_hit=0.02,input=1,output=4; no successor prepare/spawn under this maintainer; existing child retains original ticket/gateway guards; dynamic repricing unsupported')
        return self._save(state, 'refreshed', now, active_tariff=proof, refresh_intent=None,
            refresh_failures=0, unsupported_tariff=None, next_refresh_at=None, error=None)

    def _reconcile(self, state, now, hooks):
        try:
            result = hooks.reconcile_intent(_iso(now), deepcopy(state['launch_intent']))
            return self._launch_result(state, now, result, spawned=False)
        except Exception as error:
            return self._result(state, 'launch_unknown', now, error=type(error).__name__ + ': ' + str(error))

    def _launch_result(self, state, now, result, *, spawned):
        if (not isinstance(result, dict) or result.get('status') not in ('started', 'not_started', 'unknown')
                or not isinstance(result.get('evidence'), dict)):
            raise ValueError('launch process facts are missing')
        if result['status'] != 'started':
            return self._result(state, 'launch_' + result['status'], now, launch_observation=result)
        child = result.get('child')
        if not isinstance(child, dict) or not child:
            raise ValueError('started process identity is missing')
        state['launch_history'].append(dict(intent=state['launch_intent'], result=result))
        state['children'].append(deepcopy(child))
        return self._result(state, 'started' if spawned else 'observing', now, child=child,
            launch_intent=None, launch_observation=result)
