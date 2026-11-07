from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tools import evidence_release_budget as budget
from tools.tests.test_evidence_release_budget import ReleaseBudgetTests, encoded


def ref(path):
    raw = path.read_bytes()
    return {'path':str(path),'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}


@unittest.skipUnless(os.name=='posix','native authority locking')
class CapAmendmentTests(ReleaseBudgetTests):
    def prepare_cap(self):
        new_auth = self.new_period_authorization()
        old = self.gate()
        with old.lease():
            with patch.object(budget,'TrialProxy'):
                old.trial_proxy(object(),lambda:self.fail('credential'))
            self.ledger = self.release_ledger()
            terminal, digest = self.terminal(self.ledger)
            old.handoff(terminal,expected_sha256=digest,successor_authorization_sha256='b'*64)
        with old.lease('runner200',successor_authorization_sha256='b'*64):
            self.migrate(old,new_auth)
        self.current = self.gate(new_auth)
        with self.current.lease('runner200',successor_authorization_sha256='b'*64):
            self.current.reserve_runner('c'*64,account_balance_cny='100',max_seconds=600)
            self.current.mark_runner_unknown('c'*64)
        self.before = self.current.state_path.read_bytes()
        period = self.root/'period.json'
        period.write_bytes(encoded(dict(authority_id=budget.AUTHORITY_ID,period_id='evidence-release061-runner200-20261106-incremental-v2',
            authority_lock=str(self.current.lock_path),successor_grant_sha256='b'*64,aggregate_limit_cny='120',release_limit_cny='5')))
        freezes = []
        for name in ('runner200-evidence061-incremental-20261106','runner200-evidence061-resource-correction-20261107',
                     'runner200-evidence061-resource-extension119-20261107'):
            path = self.root/name/'batch/freeze.json'
            path.parent.mkdir(parents=True)
            path.write_bytes(encoded(dict(simulation=False,config=dict(experiment_id=name,
                hosted_rounds={'batch_root':str(path.parent)},budget={'period_authorization':ref(period)}))))
            freezes.append(ref(path))
        source = self.root/'human.json'
        source.write_bytes(encoded({'instruction':'raise only this period by 80'}))
        self.amendment = self.root/'cap200.json'
        self.amendment.write_bytes(encoded(dict(schema='buildbench-incremental-budget-cap-amendment-v1',
            scope='shared_incremental_release_runner_period',explicit_human_authorization=True,
            authority_id=budget.AUTHORITY_ID,period_id='evidence-release061-runner200-20261106-incremental-v2',
            authority_lock=str(self.current.lock_path),successor_grant_sha256='b'*64,
            native_authorization_sha256=self.current.identity['authorization_sha256'],prior_state_sha256=hashlib.sha256(self.before).hexdigest(),
            previous_combined_cap_cny='120',effective_combined_cap_cny='200',additional_cap_cny='80',
            freeze_set=freezes,authorization_evidence=ref(source),native_writer=ref(Path(budget.__file__).resolve()),
            effective_gateway=ref(source),runner_review=ref(source),issued_at=self.clock().isoformat())))

    def amend(self):
        with self.current.lease('runner200',successor_authorization_sha256='b'*64,reconcile_only=True):
            return self.current.amend_combined_cap(self.amendment,
                expected_authorization_sha256=ref(self.amendment)['sha256'],
                expected_state_sha256=hashlib.sha256(self.before).hexdigest())

    def test_cap_amendment_preserves_every_record_and_unknown_hold(self):
        self.prepare_cap()
        ledger_before = self.ledger.read_bytes()
        result = self.amend()
        after = json.loads(self.current.state_path.read_bytes())
        before = json.loads(self.before)
        self.assertEqual({key:value for key,value in after.items() if key!='budget_cap_amendment'},before)
        self.assertEqual(self.ledger.read_bytes(),ledger_before)
        self.assertEqual(after['combined_cap_cny'],'120')
        self.assertEqual(after['budget_cap_amendment']['effective_combined_cap_cny'],'200')
        with self.current.lease('runner200',successor_authorization_sha256='b'*64,observe_only=True):
            snap = self.current.snapshot()
            self.assertEqual(snap['effective_combined_cap_cny'],'200')
            self.assertEqual(snap['runner_reserved_cny'],'2.225152')
            self.assertTrue(snap['halted'])
            self.assertEqual(snap['legacy_opening'],before['legacy_opening'])
        raw = self.current.state_path.read_bytes()
        self.assertEqual(self.amend()['amendment'],result['amendment'])
        self.assertEqual(self.current.state_path.read_bytes(),raw)

    def test_amended_cap_200_is_enforced_and_unknown_still_blocks_dispatch(self):
        self.prepare_cap()
        self.amend()
        with self.current.lease('runner200',successor_authorization_sha256='b'*64):
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'unresolved'):
                self.current.reserve_runner('d'*64,account_balance_cny='200',max_seconds=600)
            with patch.object(self.current,'_runner_totals',return_value=(Decimal('125'),Decimal(0))):
                self.assertEqual(self.current.snapshot()['combined_remaining_cny'],'74.9')
            with patch.object(self.current,'_runner_totals',return_value=(Decimal('200'),Decimal(0))):
                with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'combined budget exceeded'):
                    self.current.snapshot()

    def test_wrong_increment_is_rejected_without_writing(self):
        self.prepare_cap()
        data = json.loads(self.amendment.read_bytes())
        data['effective_combined_cap_cny'] = '201'
        self.amendment.write_bytes(encoded(data))
        with self.assertRaises(budget.ReleaseBudgetBlocked):
            self.amend()
        self.assertEqual(self.current.state_path.read_bytes(),self.before)
