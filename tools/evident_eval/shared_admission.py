"""Durable shared admission waits. Never execute, unlock, settle or fund a task."""
from datetime import datetime, timedelta, timezone
import copy
import math
from pathlib import Path

from . import case_catalog as c, case_batch as b
from .source import save


SHARED_CODES = frozenset(('runner_same_account_balance_unavailable',
    'runner_unreflected_account_commitments_exceed_cash', 'live_account_balance_insufficient',
    'incremental_period_exhausted'))


def admission_failure(value):
    """Accept explicit structured account failures; do not infer from arbitrary text."""
    if isinstance(value, BaseException):
        formatter = getattr(value, 'as_dict', None)
        if callable(formatter): value = formatter()
        else:
            value = dict(reason=str(value), **{key:getattr(value, key) for key in
                ('code', 'retryable', 'retry_after_seconds', 'wait_scope', 'diagnostic_ref', 'operation', 'attempts') if hasattr(value, key)})
    if not isinstance(value, dict) or value.get('allowed') is True: return None
    code = value.get('code', value.get('reason', ''))
    if value.get('wait_scope') != 'shared_account' and code not in SHARED_CODES: return None
    result = {key:copy.deepcopy(value[key]) for key in ('reason', 'code', 'retryable',
        'retry_after_seconds', 'wait_scope', 'diagnostic_ref', 'operation', 'attempts') if key in value}
    result.update(code=code, wait_scope='shared_account')
    result.setdefault('reason', code)
    # A legacy unavailable observation has no preserved root cause. Wait safely.
    result.setdefault('retryable', code == 'runner_same_account_balance_unavailable')
    result['retryable'] = result['retryable'] is True
    return result


class SharedAdmissionPause(RuntimeError):
    def __init__(self, record):
        self.record = copy.deepcopy(record)
        super().__init__(record['gate']['reason'])


class SharedAdmission:
    def __init__(self, directory, *, clock=None):
        self.root = c.plain(Path(directory).absolute())
        self.root.mkdir(parents=True, exist_ok=True)
        self.events = self.root/'events'
        self.events.mkdir(exist_ok=True)
        c.plain(self.events)
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def current(self):
        target = self.root/'active.json'
        if not target.exists(): return None
        pointer = c.read(c.plain(target))
        path = c.check_ref(pointer['record'], [str(self.root)])
        record = c.read(path)
        c.need(record.get('schema') == 'buildbench-shared-admission-state-v1', 'shared_admission_schema_changed')
        return record

    def _publish(self, record):
        path = self.events/(c.digest(record)+'.json')
        b.once(path, record)
        save(self.root/'active.json', dict(schema='buildbench-shared-admission-pointer-v1', record=b.ref(path)))
        return record

    def pause(self, value, *, context=None):
        gate = admission_failure(value)
        c.need(gate is not None, 'structured_shared_admission_required')
        previous = self.current()
        count = (previous or {}).get('consecutive_waits', 0)+1
        now = self.clock()
        delay = (60, 120, 300)[min(count-1, 2)]
        suggested = gate.get('retry_after_seconds', 0)
        if type(suggested) in (int, float) and math.isfinite(suggested) and 0 <= suggested <= 31536000:
            delay = max(delay, suggested)
        return self._publish(dict(schema='buildbench-shared-admission-state-v1',
            status='waiting_for_account' if gate['retryable'] else 'account_blocked',
            gate=gate, observed_at=now.isoformat(), consecutive_waits=count,
            next_retry_at=(now+timedelta(seconds=delay)).isoformat() if gate['retryable'] else None,
            context=copy.deepcopy(context or {}),
            previous_sha256=c.digest(previous) if previous else None, model_requests_by_journal=0))

    def require_due(self):
        current = self.current()
        if not current or current['status'] == 'ready': return
        if current['status'] == 'account_blocked' or self.clock() < datetime.fromisoformat(current['next_retry_at']):
            raise SharedAdmissionPause(current)

    def admitted(self):
        previous = self.current()
        if previous and previous['status'] != 'ready':
            self._publish(dict(schema='buildbench-shared-admission-state-v1', status='ready',
                observed_at=self.clock().isoformat(), consecutive_waits=0,
                previous_sha256=c.digest(previous), model_requests_by_journal=0))

    def guard(self, runtime):
        journal = self
        class GuardedRuntime:
            def __getattr__(self, name): return getattr(runtime, name)
            def admit_agent(self, config, case_id):
                journal.require_due()
                value = runtime.admit_agent(config, case_id)
                if admission_failure(value): raise SharedAdmissionPause(journal.pause(value, context=dict(case_id=case_id)))
                if value.get('allowed') is True: journal.admitted()
                return value
            def perform_agent(self, request, directory):
                try: return runtime.perform_agent(request, directory)
                except (ValueError, OSError) as error:
                    if admission_failure(error):
                        raise SharedAdmissionPause(journal.pause(error, context=dict(case_id=request['case_id'],
                            task_id=request['task_id'], request_sha256=c.digest(request)))) from error
                    raise
        return GuardedRuntime()
