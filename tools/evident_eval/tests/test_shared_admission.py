"""No network, models, production files or real ledger are used here."""
import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

from tools.evident_eval import shared_admission as m


class SharedAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = datetime(2026, 11, 7, 5, tzinfo=timezone.utc)
        self.journal = m.SharedAdmission(Path(self.tmp.name), clock=lambda: self.now)

    def transient(self):
        return dict(allowed=False, reason='runner_account_network_unavailable',
                    code='runner_account_network_unavailable', retryable=True,
                    wait_scope='shared_account', retry_after_seconds=60)

    def test_wait_stops_whole_roster_without_case_mutation(self):
        rows = [dict(case_id=str(i), rounds=[], state='ready') for i in range(200)]
        before = copy.deepcopy(rows)
        calls = []
        base = SimpleNamespace(admit_agent=lambda cfg, cid: calls.append(cid) or self.transient())
        guarded = self.journal.guard(base)
        for row in rows:
            try:
                guarded.admit_agent({}, row['case_id'])
            except m.SharedAdmissionPause:
                break
        self.assertEqual(calls, ['0'])
        self.assertEqual(rows, before)
        self.assertEqual(self.journal.current()['status'], 'waiting_for_account')

    def test_restart_backoff_prevents_busy_poll_then_success_resumes(self):
        self.journal.pause(self.transient())
        restored = m.SharedAdmission(Path(self.tmp.name), clock=lambda: self.now)
        calls = []
        guarded = restored.guard(SimpleNamespace(admit_agent=lambda cfg, cid: calls.append(cid) or dict(allowed=True)))
        with self.assertRaises(m.SharedAdmissionPause): guarded.admit_agent({}, 'same')
        self.assertEqual(calls, [])
        self.now += timedelta(seconds=60)
        self.assertTrue(guarded.admit_agent({}, 'same')['allowed'])
        self.assertEqual(calls, ['same'])
        self.assertEqual(restored.current()['status'], 'ready')
        self.assertEqual(len(list((Path(self.tmp.name)/'events').glob('*.json'))), 2)

    def test_auth_and_insufficient_do_not_retry_or_allow(self):
        for code in ('runner_account_authentication_failed', 'runner_unreflected_account_commitments_exceed_cash'):
            with self.subTest(code=code):
                journal = m.SharedAdmission(Path(self.tmp.name)/code, clock=lambda: self.now)
                gate = dict(allowed=False, reason=code, wait_scope='shared_account', retryable=False)
                with self.assertRaises(m.SharedAdmissionPause): journal.guard(SimpleNamespace(admit_agent=lambda *_: gate)).admit_agent({}, 'x')
                self.assertEqual(journal.current()['status'], 'account_blocked')
                self.now += timedelta(days=1)
                with self.assertRaises(m.SharedAdmissionPause): journal.require_due()

    def test_stage_race_preserves_prepared_case_and_structured_error(self):
        class BalanceError(ValueError):
            def __init__(self):
                super().__init__('runner_account_network_unavailable')
                self.retryable = True
                self.wait_scope = 'shared_account'
                self.retry_after_seconds = 60
                self.diagnostic_ref = dict(path='/fixture/redacted.json', sha256='a'*64, bytes=12)
        def fail(*args): raise BalanceError()
        base = SimpleNamespace(perform_agent=fail)
        with self.assertRaises(m.SharedAdmissionPause):
            self.journal.guard(base).perform_agent(dict(case_id='same', task_id='original'), Path(self.tmp.name))
        self.assertEqual(self.journal.current()['gate']['diagnostic_ref']['bytes'], 12)

    def test_unrelated_case_error_propagates_and_gates_are_delegated(self):
        def fail(*args): raise ValueError('input_identity_changed')
        base = SimpleNamespace(perform_agent=fail, config={'budget': 'frozen'}, simulation=True,
                               admit_agent=lambda *_: dict(allowed=False, reason='STOP_preserved'))
        guarded = self.journal.guard(base)
        self.assertEqual(guarded.config, base.config)
        self.assertEqual(guarded.admit_agent({}, 'x')['reason'], 'STOP_preserved')
        with self.assertRaisesRegex(ValueError, 'input_identity_changed'): guarded.perform_agent({}, Path(self.tmp.name))
        self.assertIsNone(self.journal.current())

    def test_shared_budget_exhaustion_stops_without_automatic_new_period(self):
        with self.assertRaises(m.SharedAdmissionPause):
            self.journal.guard(SimpleNamespace(admit_agent=lambda *_: dict(allowed=False, reason='incremental_period_exhausted'))).admit_agent({}, 'x')
        self.assertFalse(self.journal.current()['gate']['retryable'])

    def test_wait_delays_grow_and_never_drop_old_evidence(self):
        for expected in (60, 120, 300, 300):
            self.journal.pause(self.transient())
            current = self.journal.current()
            self.assertEqual((datetime.fromisoformat(current['next_retry_at'])-self.now).total_seconds(), expected)
            self.now += timedelta(seconds=expected)
        self.assertEqual(len(list((Path(self.tmp.name)/'events').glob('*.json'))), 4)

    def test_provider_retry_after_is_never_shortened_to_local_backoff(self):
        gate = dict(self.transient(), retry_after_seconds=1800)
        self.journal.pause(gate)
        self.now += timedelta(seconds=300)
        with self.assertRaises(m.SharedAdmissionPause): self.journal.require_due()
        self.now += timedelta(seconds=1500)
        self.journal.require_due()

    def test_last_start_gate_preserves_shared_denial_instead_of_generic_failure(self):
        from tools.evident_eval import validation_rounds_vm as vm
        runtime = object.__new__(vm.Runtime)
        runtime.simulation = False
        runtime.config = {}
        runtime._production_admission = lambda *_: None
        runtime.backend = SimpleNamespace(admit_agent=lambda *_: self.transient())
        with self.assertRaises(ValueError) as raised:
            runtime._start_gate('agent', dict(case_id='same'))
        self.assertEqual(m.admission_failure(raised.exception)['code'], self.transient()['code'])

    def test_task_layer_does_not_swallow_shared_stage_pause_or_advance_other_cases(self):
        from tools.evident_eval import validation_rounds as rounds
        from tools.evident_eval.tests.test_validation_rounds import config
        root = Path(self.tmp.name)
        batch = rounds.RoundBatch.create(root/'batch', config(root, n=3), simulation=True)
        base = rounds.SimulatedRuntime(root/'service')
        def fail(*args):
            error = ValueError('runner_same_account_balance_unavailable')
            raise error
        base.perform_agent = fail
        with self.assertRaises(m.SharedAdmissionPause): batch.run(self.journal.guard(base), passes=1)
        self.assertEqual(batch.case('case-00')['state'], 'agent')
        self.assertEqual(len(batch.case('case-00')['rounds']), 1)
        self.assertEqual(batch.case('case-01')['rounds'], [])
        self.assertEqual(batch.case('case-02')['rounds'], [])
        self.assertEqual(base.calls, [])


if __name__ == '__main__': unittest.main()
