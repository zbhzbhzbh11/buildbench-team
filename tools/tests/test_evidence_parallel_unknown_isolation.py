"""Second exact-target isolation in temporary authorities; no provider or production calls."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import evidence_release_budget as budget
from tools.tests import test_evidence_parallel_budget as fixtures
from tools.tests.test_runner_unknown_isolation import IsolationTests


@unittest.skipUnless(os.name == 'posix', 'native temporary authority locking')
class ParallelUnknownIsolationTests(unittest.TestCase):
    def setUp(self):
        directory=TemporaryDirectory();self.addCleanup(directory.cleanup)
        self.current_source=Path(budget.__file__).resolve()
        self.prior=Path(directory.name)/'prior-native.py';self.prior.write_bytes(self.current_source.read_bytes())
        self.p=fixtures.ParallelBudgetTests();self.p.include_isolated=True
        self.addCleanup(self.p.doCleanups)
        # Reuse the existing historical fixture's isolated target, without changing
        # its whitelist for the second target or mutating any production module.
        with patch.object(budget,'__file__',str(self.prior)):
            self.p.setUp();f=self.p.fixture
            with patch.object(f,'prepare_cap',lambda:None),patch.object(f,'amend',lambda:None):
                IsolationTests.prepare_isolation(f);IsolationTests.isolate(f)
        self.gate=self.p.gate;self.old_id=f.intent_id
        old=json.loads(self.gate.state_path.read_bytes())['runner_unknown_isolations'][self.old_id]
        self.old_record=deepcopy(old)
        self.old_bytes={key:Path(old[key]['path']).read_bytes() for key in ('receipt','before_state','authorization')}
        self.prior_bytes=self.prior.read_bytes()
        self.request=self.p.request(1);self.intent=self.p.intent(self.request,9)
        self.target=dict(intent_id=self.intent['id'],case_id=self.request['case_id'],task_id=self.request['task_id'],
                         freeze_sha256=self.request['freeze_sha256'],request_sha256=budget.sha(budget.encoded(self.request)))
        state=json.loads(self.gate.state_path.read_bytes())
        state['runner_intents'][self.intent['id']]=dict(status='unknown',reserve_cny='2.225152',intent=self.intent,
            max_seconds=600,reserved_at=f.clock().isoformat(),sent_at=f.clock().isoformat())
        budget.write_state(self.gate.state_path,state)
        batch=Path(self.p.freeze['path']).parent
        task=batch/'cases'/budget.sha(budget.encoded(self.request['case_id']))[:16]/'tasks'/self.request['task_id']
        metadata={
            'stage_request':(task/'intent.json',self.request),
            'process_intent':(task/'workspace/output/process-intent.json',dict(task_id=self.request['task_id'],request_sha256=self.target['request_sha256'])),
            'process_exit':(task/'workspace/output/process-exit.json',dict(task_id=self.request['task_id'],request_sha256=self.target['request_sha256'],exit_code=1,timed_out=False))}
        stage=self.gate.root/'runner-stages'/self.request['task_id']
        body=dict(schema='evidence-release-runner-stage-v1',round=1,successor_grant_sha256='b'*64,
                  **{k:self.target[k] for k in ('case_id','task_id','request_sha256')})
        metadata.update(stage=(stage/'stage.json',body),closed_stage=(stage/'closed.json',body))
        refs={}
        for key,(path,value) in metadata.items():
            path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(budget.encoded(value));refs[key]=self.p.ref(path)
        self.policy_body=json.loads(Path(self.p.policy['path']).read_bytes())
        self.policy_body.update(native_writer=self.p.ref(self.current_source),predecessor_native_writer=self.p.ref(self.prior),
                                explicit_unknown_isolation_targets=[self.target])
        self.policy=self.p.write('second-target-policy.json',self.policy_body)
        self.before=self.gate.state_path.read_bytes()
        self.authorization=dict(schema=budget.ISOLATION_AUTH_SCHEMA,scope='isolate_unknown_case_preserve_reservation',
            explicit_human_authorization=True,authority_id=budget.AUTHORITY_ID,period_id=budget.INCREMENTAL_PERIOD,
            authority_lock=str(self.gate.lock_path),successor_grant_sha256='b'*64,reservation_cny='2.225152',
            prior_state_sha256=budget.sha(self.before),**self.target,**refs,native_writer=self.p.ref(self.current_source),
            effective_gateway=self.policy_body['gateway'],authorization_evidence=self.policy_body['authorization_evidence'],
            runner_review=self.policy_body['code_review'],issued_at=f.clock().isoformat())
        self.authorization_ref=self.p.write('second-target-isolation.json',self.authorization)

    def isolate(self,policy=None):
        with self.p.lease(reconcile_only=True):
            return self.gate.isolate_runner_unknown(self.authorization_ref['path'],
                expected_authorization_sha256=self.authorization_ref['sha256'],expected_state_sha256=budget.sha(self.before),
                parallel_authorization=self.policy if policy is None else policy)

    def test_exact_second_target_appends_registry_without_accounting_or_old_receipt_changes(self):
        first=self.isolate();after=self.gate.state_path.read_bytes();state=json.loads(after)
        self.assertEqual(set(state['runner_unknown_isolations']),{self.old_id,self.intent['id']})
        self.assertEqual(state['runner_unknown_isolations'][self.old_id],self.old_record)
        self.assertEqual({k:v for k,v in state.items() if k!='runner_unknown_isolations'},
                         {k:v for k,v in json.loads(self.before).items() if k!='runner_unknown_isolations'})
        for key,raw in self.old_bytes.items():self.assertEqual(Path(self.old_record[key]['path']).read_bytes(),raw)
        self.assertEqual(self.prior.read_bytes(),self.prior_bytes)
        self.assertEqual(first['snapshot']['quarantined_unknown_cny'],'4.450304')
        self.assertEqual(first['snapshot']['runner_reserved_cny'],'4.450304')
        self.assertEqual(first['snapshot']['effective_combined_cap_cny'],'200')
        self.assertNotIn('parallel_admission',state)  # Admin context grants no scheduler or dispatch slot.
        self.assertEqual(self.isolate()['isolation'],first['isolation'])
        self.assertEqual(self.gate.state_path.read_bytes(),after)
        with self.p.lease(observe_only=True):self.assertEqual(self.gate.snapshot()['quarantined_unknown_cny'],'4.450304')
        scheduler=dict(self.p.scheduler)
        scheduler['scheduler_id']=budget.sha(budget.encoded(dict(authorization_sha256=self.policy['sha256'],
            **{k:scheduler[k] for k in ('pid','proc_start_ticks','boot_id')})))
        with self.p.lease():
            self.gate.bind_parallel_claims(self.policy,scheduler)
            self.assertEqual(self.gate.snapshot()['parallel_claims'],{})

    def test_unlisted_or_changed_exact_identity_is_refused_and_restores_context(self):
        for key in (None,'case_id','task_id','intent_id','freeze_sha256','request_sha256'):
            with self.subTest(field=key):
                data=deepcopy(self.policy_body)
                if key is None:data.pop('explicit_unknown_isolation_targets')
                else:data['explicit_unknown_isolation_targets'][0][key]='f'*32 if key=='task_id' else 'f'*64
                bad=self.p.write('bad-'+str(key)+'.json',data)
                with self.assertRaises(budget.ReleaseBudgetBlocked):self.isolate(bad)
                self.assertEqual(self.gate.state_path.read_bytes(),self.before)
                self.assertIsNone(self.gate._parallel_authorization)

    def test_new_registration_cannot_use_predecessor_writer(self):
        self.authorization['native_writer']=self.p.ref(self.prior)
        self.authorization_ref=self.p.write('wrong-writer-isolation.json',self.authorization)
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'writer changed'):self.isolate()
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)

    def test_duplicate_targets_or_unbound_source_mutation_are_refused(self):
        data=deepcopy(self.policy_body);data['explicit_unknown_isolation_targets']*=2
        duplicate=self.p.write('duplicate-targets.json',data)
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.isolate(duplicate)
        Path(self.policy['path']).write_bytes(budget.encoded(dict(self.policy_body,max_slots=3)))
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.isolate()
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)

    def test_first_owner_observation_without_registry_is_readonly_then_bind_succeeds(self):
        with self.p.lease(observe_only=True):
            observed=self.gate.observe_parallel_registration(self.policy)
            self.assertIsNone(observed['parallel_scheduler'])
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)
        self.isolate()
        scheduler=dict(self.p.scheduler)
        scheduler['scheduler_id']=budget.sha(budget.encoded(dict(authorization_sha256=self.policy['sha256'],
            **{k:scheduler[k] for k in ('pid','proc_start_ticks','boot_id')})))
        with self.p.lease():
            self.gate.bind_parallel_claims(self.policy,scheduler)
            self.assertEqual(self.gate.snapshot()['parallel_scheduler'],scheduler)

    def test_missing_process_exit_or_active_send_still_blocks(self):
        path=Path(self.authorization['process_exit']['path']);raw=path.read_bytes();path.unlink()
        with self.assertRaises((budget.ReleaseBudgetBlocked,OSError)):self.isolate()
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)
        path.write_bytes(raw)
        state=json.loads(self.before);state['runner_intents'][self.intent['id']]['status']='sending'
        budget.write_state(self.gate.state_path,state);self.before=self.gate.state_path.read_bytes()
        self.authorization['prior_state_sha256']=budget.sha(self.before)
        self.authorization_ref=self.p.write('active-send-isolation.json',self.authorization)
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'active writes'):self.isolate()
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)


if __name__=='__main__':unittest.main()
