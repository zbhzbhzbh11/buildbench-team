from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch
import unittest

from tools import evidence_release_budget as budget
from tools.tests.test_budget_cap_amendment import CapAmendmentTests, ref
from tools.tests.test_evidence_release_budget import encoded


@unittest.skipUnless(os.name=='posix','native authority locking')
class IsolationTests(CapAmendmentTests):
    def prepare_isolation(self):
        self.prepare_cap()
        self.amend()
        cap_auth = json.loads(self.amendment.read_bytes())
        freeze_ref = next(item for item in cap_auth['freeze_set'] if
            json.loads(Path(item['path']).read_bytes())['config']['experiment_id']=='runner200-evidence061-resource-correction-20261107')
        batch = Path(freeze_ref['path']).parent
        request = dict(experiment_id='runner200-evidence061-resource-correction-20261107',case_id='fixture-isolated',
                       freeze_sha256=freeze_ref['sha256'],round=1,agent_total_seconds=1200)
        request['task_id'] = budget.sha(encoded(request))[:32]
        digest = budget.sha(encoded(request))
        self.request = request
        intent = dict(period_id=budget.INCREMENTAL_PERIOD,scope='runner200',status='reserved',stage_sha256=digest,
            request_key=23,payload_sha256='d'*64,input_token_upper_bound=1000,output_token_limit=16000,
            reservation_cny='2.225152',cost_cny=None)
        intent['id'] = budget.sha(encoded({key:intent[key] for key in ('period_id','stage_sha256','request_key')}))
        self.intent_id = intent['id']
        state = json.loads(self.current.state_path.read_bytes())
        state['runner_intents'] = {self.intent_id:dict(status='unknown',reserve_cny='2.225152',intent=intent,
            max_seconds=600,reserved_at=self.clock().isoformat(),sent_at=self.clock().isoformat())}
        budget.write_state(self.current.state_path,state)
        patcher = patch.object(budget,'ISOLATION_TARGET',dict(intent_id=self.intent_id,case_id=request['case_id'],
            task_id=request['task_id'],freeze_sha256=request['freeze_sha256'],request_sha256=digest))
        patcher.start()
        self.addCleanup(patcher.stop)
        proof_dir = batch/'cases'/budget.sha(encoded(request['case_id']))[:16]/'tasks'/request['task_id']
        proof_dir.mkdir(parents=True)
        records = {'stage_request':('intent.json',request),
                   'process_intent':('workspace/output/process-intent.json',dict(task_id=request['task_id'],request_sha256=digest)),
                   'process_exit':('workspace/output/process-exit.json',dict(task_id=request['task_id'],request_sha256=digest,exit_code=1,timed_out=False))}
        refs = {}
        for key,(name,value) in records.items():
            path = proof_dir/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(encoded(value));refs[key]=ref(path)
        stage_dir = self.current.root/'runner-stages'/request['task_id']
        stage_dir.mkdir(parents=True)
        stage = dict(schema='evidence-release-runner-stage-v1',case_id=request['case_id'],task_id=request['task_id'],
                     round=1,request_sha256=digest,successor_grant_sha256='b'*64)
        for key,name in (('stage','stage.json'),('closed_stage','closed.json')):
            path=stage_dir/name;path.write_bytes(encoded(stage));refs[key]=ref(path)
        source = self.root/'isolation-human.json';source.write_bytes(encoded({'instruction':'isolate only fixture'}))
        self.isolation_auth = self.root/'isolation.json'
        before = self.current.state_path.read_bytes()
        self.isolation_before = before
        self.original_rows = deepcopy(state['runner_intents'])
        authorization = dict(schema='buildbench-runner-unknown-isolation-authorization-v1',
            scope='isolate_unknown_case_preserve_reservation',explicit_human_authorization=True,
            authority_id=budget.AUTHORITY_ID,period_id=budget.INCREMENTAL_PERIOD,authority_lock=str(self.current.lock_path),
            successor_grant_sha256='b'*64,reservation_cny='2.225152',prior_state_sha256=budget.sha(before),
            **budget.ISOLATION_TARGET,**refs,authorization_evidence=ref(source),
            native_writer=ref(Path(budget.__file__).resolve()),effective_gateway=ref(source),runner_review=ref(source),
            issued_at=self.clock().isoformat())
        self.isolation_auth.write_bytes(encoded(authorization))

    def isolate(self):
        with self.current.lease('runner200',successor_authorization_sha256='b'*64,reconcile_only=True):
            return self.current.isolate_runner_unknown(self.isolation_auth,
                expected_authorization_sha256=ref(self.isolation_auth)['sha256'],
                expected_state_sha256=budget.sha(self.isolation_before))

    def new_intent(self, case):
        request = dict(self.request,case_id=case)
        request.pop('task_id')
        request['task_id'] = budget.sha(encoded(request))[:32]
        row = deepcopy(self.original_rows[self.intent_id]['intent'])
        row.update(stage_sha256=budget.sha(encoded(request)),request_key=1)
        row['id'] = budget.sha(encoded({key:row[key] for key in ('period_id','stage_sha256','request_key')}))
        return request,row

    def test_isolation_retains_reserve_and_blocks_same_case_but_admits_other_case(self):
        self.prepare_isolation()
        self.isolate()
        with self.current.lease('runner200',successor_authorization_sha256='b'*64):
            snapshot = self.current.snapshot()
            self.assertEqual(self.current.runner_records(),self.original_rows)
            self.assertEqual(snapshot['quarantined_unknown_cny'],'2.225152')
            self.assertEqual(snapshot['blocking_unresolved_cny'],'0')
            self.assertFalse(snapshot['halted'])
            self.assertEqual(snapshot['runner_reserved_cny'],'2.225152')
            self.assertEqual(snapshot['quarantined_unknown_intent_ids'],[self.intent_id])
            request,intent=self.new_intent('another-case')
            self.current.reserve_runner(intent['id'],account_balance_cny='100',max_seconds=600,
                unreflected_commitments_cny='41.126344',intent=intent,stage_request=request)
            self.assertEqual(self.current.snapshot()['runner_reserved_cny'],'4.450304')

    def test_same_case_cannot_send_even_with_a_new_intent_or_freeze(self):
        self.prepare_isolation();self.isolate()
        request,intent=self.new_intent(self.request['case_id'])
        request['freeze_sha256']='e'*64
        request['task_id']=budget.sha(encoded({key:value for key,value in request.items() if key!='task_id'}))[:32]
        intent['stage_sha256']=budget.sha(encoded(request))
        intent['id']=budget.sha(encoded({key:intent[key] for key in ('period_id','stage_sha256','request_key')}))
        self.assertNotEqual(request['task_id'],self.request['task_id'])
        with self.current.lease('runner200',successor_authorization_sha256='b'*64):
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'isolated case'):
                self.current.reserve_runner(intent['id'],account_balance_cny='100',max_seconds=600,
                    unreflected_commitments_cny='41.126344',intent=intent,stage_request=request)

    def test_restart_idempotence_does_not_change_records_or_remaining(self):
        self.prepare_isolation()
        result=self.isolate()
        raw=self.current.state_path.read_bytes()
        self.assertEqual(self.isolate()['isolation'],result['isolation'])
        self.assertEqual(self.current.state_path.read_bytes(),raw)

    def test_unclosed_stage_and_active_send_cannot_be_isolated(self):
        self.prepare_isolation()
        stage=self.current.root/'runner-stages'/self.request['task_id']/'closed.json'
        stage.unlink()
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.isolate()
        self.assertEqual(self.current.state_path.read_bytes(),self.isolation_before)

    def test_active_send_refuses_isolation(self):
        self.prepare_isolation()
        state=json.loads(self.current.state_path.read_bytes())
        state['runner_intents'][self.intent_id]['status']='sending'
        budget.write_state(self.current.state_path,state)
        self.isolation_before=self.current.state_path.read_bytes()
        authorization=json.loads(self.isolation_auth.read_bytes())
        authorization['prior_state_sha256']=budget.sha(self.isolation_before)
        self.isolation_auth.write_bytes(encoded(authorization))
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'active writes'):self.isolate()
        self.assertEqual(self.current.state_path.read_bytes(),self.isolation_before)

    def test_other_process_holding_original_flock_refuses_isolation(self):
        self.prepare_isolation()
        code='import fcntl,sys; f=open(sys.argv[1],"r+b"); fcntl.flock(f,fcntl.LOCK_EX); print("locked",flush=True); sys.stdin.read()'
        child=subprocess.Popen([sys.executable,'-B','-c',code,str(self.current.lock_path)],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
        try:
            self.assertEqual(child.stdout.readline().strip(),b'locked')
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'held by another writer'):self.isolate()
        finally:
            child.communicate(timeout=10)
        self.assertEqual(self.current.state_path.read_bytes(),self.isolation_before)

    def test_isolation_keeps_cash_valley_and_effective200_boundaries(self):
        self.prepare_isolation();self.isolate()
        request,intent=self.new_intent('another-case')
        with self.current.lease('runner200',successor_authorization_sha256='b'*64):
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'insufficient'):
                self.current.reserve_runner(intent['id'],account_balance_cny='43.351495',max_seconds=600,
                    intent=intent,stage_request=request)
            with patch.object(self.current,'clock',return_value=self.clock().replace(hour=2)):
                with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'offpeak'):
                    self.current.reserve_runner(intent['id'],account_balance_cny='100',max_seconds=600,
                        intent=intent,stage_request=request)
            with patch.object(self.current,'_runner_totals',return_value=(Decimal('199.9'),Decimal('2.225152'))):
                with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'combined budget exceeded'):
                    self.current.snapshot()

    def test_later_receipt_settles_once_and_keeps_case_blocked(self):
        self.prepare_isolation();self.isolate()
        path=self.current.root/'runner-stages'/self.request['task_id']/self.intent_id/'response-receipt.json'
        path.parent.mkdir()
        sent=self.clock()
        usage=dict(prompt_tokens=10,completion_tokens=0,total_tokens=10,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=10)
        row=self.original_rows[self.intent_id]
        path.write_bytes(encoded(dict(schema='evidence-release-runner-response-v1',intent_id=self.intent_id,
            payload_sha256=row['intent']['payload_sha256'],response_sha256='a'*64,sent_at=row['sent_at'],
            completed_at=(sent+timedelta(seconds=1)).isoformat(),usage=usage)))
        path.chmod(0o600)
        self.current.clock=lambda:sent+timedelta(seconds=2)
        with self.current.lease('runner200',successor_authorization_sha256='b'*64,reconcile_only=True):
            self.current.recover_runner(self.intent_id,response_receipt=path,expected_sha256=ref(path)['sha256'])
            self.assertEqual(self.current.snapshot()['runner_reserved_cny'],'0')
            self.assertEqual(self.current.snapshot()['quarantined_case_ids'],[self.request['case_id']])
            raw=self.current.state_path.read_bytes()
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                self.current.recover_runner(self.intent_id,response_receipt=path,expected_sha256=ref(path)['sha256'])
            self.assertEqual(self.current.state_path.read_bytes(),raw)
