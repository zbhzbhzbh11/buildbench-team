"""Offline admission checks for a native-authorized unknown Case quarantine."""
from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from tools.evident_eval import case_catalog as c
from tools.evident_eval.case_batch import ref
from tools.evident_eval.source import save
from tools.evident_eval.tests import test_hosted_budget_period as fixtures


class IsolationTransaction(fixtures.Transaction):
    def reserve(self, intent):
        super().reserve(intent)
        self.fixture.live['blocking_unresolved_cny'] = intent['reservation_cny']


class CaseIsolationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.IncrementalBudgetTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        f = self.fixture
        f.tx = IsolationTransaction(f)
        f.config['allowed_roots'] = [str(self.root)]
        f.stage['case_id'] = 'other-case'
        f.gate.budget_amendment = SimpleNamespace(check_snapshot=lambda _: None,
            native_writer={'sha256': 'a'*64}, effective_gateway={'sha256': 'b'*64})
        self.stage = dict(experiment_id='old-run', case_id='isolated-case', task_id='old-task',
                          freeze_sha256='c'*64)
        self.unknown = dict(fixtures.record('unknown-23', 'runner200', 'unknown', '2.225152'),
                            stage_sha256=c.digest(self.stage), request_key=23, payload_sha256='d'*64)
        f.live['requests'].append(self.unknown)
        stage_ref = self.write('request.json', self.stage)
        identity = dict(intent_id='unknown-23', case_id='isolated-case', task_id='old-task',
                        freeze_sha256='c'*64, request_sha256=c.digest(self.stage),
                        reservation_cny='2.225152', stage_request=stage_ref,
                        **{key: f.period[key] for key in ('period_id', 'authority_id',
                                                        'authority_lock', 'successor_grant_sha256')})
        self.authorization = dict(identity, schema='buildbench-runner-unknown-isolation-authorization-v1',
            scope='isolate_unknown_case_preserve_reservation', explicit_human_authorization=True,
            native_writer=f.gate.budget_amendment.native_writer,
            effective_gateway=f.gate.budget_amendment.effective_gateway)
        self.receipt = dict(identity, schema='buildbench-runner-unknown-isolation-receipt-v1',
                            authorization=self.write('authorization.json', self.authorization))
        f.live.update(quarantined_unknown_cny='2.225152', blocking_unresolved_cny='0',
            quarantined_unknown_intent_ids=['unknown-23'], quarantined_case_ids=['isolated-case'],
            runner_unknown_isolations={'unknown-23': self.write('receipt.json', self.receipt)})

    def write(self, name, value):
        target = self.root/name
        save(target, value)
        return ref(target)

    def test_other_case_can_send_and_quarantine_keeps_full_reserve(self):
        before = deepcopy(self.unknown)
        self.assertEqual(self.fixture.send(), 'response')
        self.assertEqual(self.unknown, before)
        self.assertEqual(str(self.fixture.gate.totals(self.fixture.live)['open_holds']), '4.450304')

    def test_reviewed_source_upgrade_preserves_historical_isolation_without_rebinding_it(self):
        amendment=self.fixture.gate.budget_amendment
        old_pair=dict(native_writer=deepcopy(amendment.native_writer),effective_gateway=deepcopy(amendment.effective_gateway))
        amendment.effective_gateway={'sha256':'e'*64}
        amendment.receipt_source_bindings=[old_pair,dict(native_writer=amendment.native_writer,
            effective_gateway=amendment.effective_gateway)]
        before=deepcopy(self.authorization)
        self.assertEqual(self.fixture.send(),'response')
        self.assertEqual(self.authorization,before)
        self.assertEqual(self.unknown['status'],'unknown')
        self.assertEqual(self.unknown['reservation_cny'],'2.225152')

    def test_unreviewed_mixed_gateway_writer_pair_does_not_inherit_isolation(self):
        amendment=self.fixture.gate.budget_amendment
        amendment.receipt_source_bindings=[dict(native_writer={'sha256':'c'*64},effective_gateway=amendment.effective_gateway),
            dict(native_writer=amendment.native_writer,effective_gateway={'sha256':'d'*64})]
        with self.assertRaisesRegex(ValueError,'incremental_quarantine_authorization_changed'):self.fixture.send()
        self.assertEqual(self.fixture.tx.dispatches,[])

    def test_isolated_case_cannot_start_another_intent(self):
        self.fixture.stage['case_id'] = 'isolated-case'
        with self.assertRaisesRegex(ValueError, 'incremental_case_quarantined'):
            self.fixture.send()
        self.assertEqual(self.fixture.tx.dispatches, [])

    def test_another_unresolved_request_still_blocks_every_case(self):
        self.fixture.live['requests'].append(fixtures.record('new-unknown', 'runner200', 'unknown', '1'))
        self.fixture.live['blocking_unresolved_cny'] = '1'
        with self.assertRaisesRegex(ValueError, 'incremental_runner_intent_unresolved'):
            self.fixture.send()

    def test_snapshot_cannot_claim_quarantine_without_native_receipt(self):
        self.fixture.live['runner_unknown_isolations'] = {}
        with self.assertRaisesRegex(ValueError, 'incremental_quarantine'):
            self.fixture.send()

    def test_receipt_changed_bytes_fail_closed(self):
        save(self.root/'receipt.json', dict(self.receipt, case_id='other-case'))
        with self.assertRaises(ValueError):
            self.fixture.send()

    def test_receipt_must_bind_case_request_and_native_authorization(self):
        for field, value in [('case_id', 'other-case'), ('reservation_cny', '0'),
                             ('request_sha256', 'e'*64)]:
            with self.subTest(field=field):
                self.fixture.live['runner_unknown_isolations']['unknown-23'] = self.write(
                    'receipt.json', dict(self.receipt, **{field: value}))
                with self.assertRaisesRegex(ValueError, 'incremental_quarantine'):
                    self.fixture.send()

    def test_quarantine_does_not_bypass_total_cap_or_cash(self):
        self.fixture.cash = '41'
        with self.assertRaisesRegex(ValueError, 'live_account_balance_insufficient'):
            self.fixture.send()
        self.fixture.cash = '200'
        self.fixture.live['requests'].append(fixtures.record('spent', 'runner200', 'settled', '114'))
        with self.assertRaisesRegex(ValueError, 'incremental_period_exhausted'):
            self.fixture.send()

    def test_same_isolated_intent_stays_recovery_only(self):
        self.fixture.stage = dict(self.stage)
        self.fixture.config['experiment_id'] = self.stage['experiment_id']
        with self.assertRaisesRegex(ValueError, 'incremental_case_quarantined'):
            self.fixture.send(23)

    def test_settlement_releases_hold_but_case_stays_quarantined(self):
        self.unknown.update(status='settled', cost_cny='0.5')
        self.fixture.live.update(quarantined_unknown_cny='0', quarantined_unknown_intent_ids=[])
        self.assertEqual(self.fixture.send(), 'response')
        self.fixture.stage['case_id'] = 'isolated-case'
        with self.assertRaisesRegex(ValueError, 'incremental_case_quarantined'):
            self.fixture.send(2)

    def test_missing_fields_keep_old_global_unresolved_behavior(self):
        for key in ('quarantined_unknown_cny', 'blocking_unresolved_cny',
                    'quarantined_unknown_intent_ids', 'quarantined_case_ids', 'runner_unknown_isolations'):
            self.fixture.live.pop(key)
        with self.assertRaisesRegex(ValueError, 'incremental_runner_intent_unresolved'):
            self.fixture.send()
