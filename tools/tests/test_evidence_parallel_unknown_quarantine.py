"""Exact finished-unknown quarantine in temporary authorities; never a model call."""
from contextlib import ExitStack
from copy import deepcopy
from datetime import timedelta
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tools import evidence_release_budget as budget
from tools.tests import test_evidence_parallel_source_recovery as source


@unittest.skipUnless(os.name=='posix','native administrative quarantine')
class ParallelUnknownQuarantineTests(unittest.TestCase):
    def setUp(self):
        self.f=source.SourceRecoveryTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.f.recover();self.p=self.f.p;self.gate=self.f.gate
        self.old_policy=self.f.new_policy;self.old_body=deepcopy(self.f.new_body);self.old_source=self.f.new_source
        self.old_scheduler=deepcopy(self.f.new_scheduler)
        self.workers=[dict(pid=401,proc_start_ticks=80,boot_id='fixture-boot'),dict(pid=402,proc_start_ticks=90,boot_id='fixture-boot')]
        for w in self.workers:self.p.live[w['pid']]=deepcopy(w)
        self.requests=[self.p.request(4),self.p.request(5)]
        with patch.object(budget,'__file__',str(self.old_source)),self.p.lease(self.old_scheduler):
            self.claims=[self.gate.claim_runner_stage(i,r,self.workers[i],scheduler_id=self.old_scheduler['scheduler_id']) for i,r in enumerate(self.requests)]
            for request in self.requests:self.stage(request)
            peer=json.loads(Path(self.claims[1]['path']).read_bytes())
            terminal=self.p.write('peer-terminal.json',dict(schema='buildbench-central-worker-result-v1',claim_ref=self.claims[1],
                **{k:peer[k] for k in ('case_id','task_id','request_sha256')},result={'state':'completed'}))
            self.gate.close_runner_stage(peer['claim_id'],terminal)
        self.request=self.requests[0];self.claim=json.loads(Path(self.claims[0]['path']).read_bytes())
        self.intent=self.p.intent(self.request)
        state=json.loads(self.gate.state_path.read_bytes())
        state['runner_intents'][self.intent['id']]=dict(intent=self.intent,status='unknown',reserve_cny='2.225152',
            max_seconds=600,parallel_claim=self.claims[0],reserved_at=self.p.fixture.clock().isoformat(),sent_at=self.p.fixture.clock().isoformat())
        budget.write_state(self.gate.state_path,state)
        batch=Path(self.p.freeze['path']).parent
        self.task=batch/'cases'/budget.sha(budget.encoded(self.request['case_id']))[:16]/'tasks'/self.request['task_id']
        self.task.mkdir(parents=True);self.refs={}
        process=dict(task_id=self.request['task_id'],request_sha256=self.claim['request_sha256'])
        self.Agent=dict(pid=501,proc_start_ticks=100,boot_id='fixture-boot')
        records={'stage_request':('intent.json',self.request),'process_intent':('workspace/output/process-intent.json',process),
            'process_start':('workspace/output/process-start-v2.json',dict(schema='buildbench-hosted-process-start-v2',**process,
                **self.Agent,pgid=501,sid=501,agent_total_seconds=1200,agent_zip_sha256=self.old_body['agent_zip_sha256'])),
            'process_exit':('workspace/output/process-exit.json',dict(**process,exit_code=1,timed_out=False)),
            'process_cleanup':('workspace/output/process-cleanup-v1.json',dict(**process,state='closed',signals=[])),
            'agent_result':('workspace/output/agent-result.json',dict(schema_version='0.1',status='failed',modified_paths=[],message='transport_error; model_requests=1'))}
        for k,(name,body) in records.items():
            path=self.task/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(budget.encoded(body));self.refs[k]=self.p.ref(path)
        stage_dir=self.gate.root/'runner-stages'/self.request['task_id']
        self.refs.update(stage=self.p.ref(stage_dir/'stage.json'),closed_stage=self.p.ref(stage_dir/'closed.json'))
        wire=stage_dir/self.intent['id']/'upstream-request.json';wire.parent.mkdir();wire.write_bytes(budget.encoded({'fixture':'original upstream wire'}))
        self.intent['payload_sha256']=self.p.ref(wire)['sha256']
        state=json.loads(self.gate.state_path.read_bytes());state['runner_intents'][self.intent['id']]['intent']=self.intent
        budget.write_state(self.gate.state_path,state);self.refs['upstream_request']=self.p.ref(wire)
        self.job=self.p.write('central-job.json',dict(schema='buildbench-central-job-v1',task_id=self.request['task_id'],case_id=self.request['case_id'],
            request=self.request,claim_ref=self.claims[0],worker=self.workers[0],scheduler=self.old_scheduler,authorization=self.old_policy,
            terminal_result_path=str(self.p.fixture.root/'central-results'/(self.request['task_id']+'.json')),status='unknown'))
        self.before=self.gate.state_path.read_bytes();self.oldreg=deepcopy(json.loads(self.before)['parallel_admission'])
        self.original_isolations=deepcopy(json.loads(self.before)['runner_unknown_isolations'])
        self.old_files={v['path']:Path(v['path']).read_bytes() for r in self.original_isolations.values() for v in (r['receipt'],r['before_state'],r['authorization'])}
        self.new_source=self.p.fixture.root/'quarantine-reviewed-native.py';self.new_source.write_bytes(Path(budget.__file__).read_bytes())
        self.target={k:self.claim[k] for k in ('case_id','task_id','freeze_sha256','request_sha256','claim_id')}
        self.target.update(intent_id=self.intent['id'],reservation_cny='2.225152')
        self.new_body=deepcopy(self.old_body)
        self.new_body.update(native_writer=self.p.ref(self.new_source),historical_parallel_authorizations=[self.f.old_policy,self.old_policy],
            execution_mode='serial',max_active_cases=1,
            explicit_unknown_isolation_targets=[*self.old_body['explicit_unknown_isolation_targets'],{k:self.target[k] for k in budget.ISOLATION_TARGET}])
        self.new_policy=self.p.write('quarantine-policy.json',self.new_body)
        self.new_scheduler=dict(pid=601,proc_start_ticks=110,boot_id='fixture-boot');self.p.live[601]=deepcopy(self.new_scheduler)
        self.new_scheduler['scheduler_id']=budget.sha(budget.encoded(dict(authorization_sha256=self.new_policy['sha256'],**self.new_scheduler)))
        for pid in (301,401,402):self.p.live.pop(pid)
        group=patch.object(budget,'_parallel_process_groups_finished',lambda identities:all(i['pid'] not in self.p.live for i in identities),create=True)
        group.start();self.addCleanup(group.stop)
        isolation_auth=deepcopy(self.f.f.authorization)
        isolation_auth.update(**{k:self.target[k] for k in budget.ISOLATION_TARGET},prior_state_sha256=budget.sha(self.before),
            native_writer=self.new_body['native_writer'],effective_gateway=self.new_body['gateway'],runner_review=self.new_body['code_review'],
            **{k:self.refs[k] for k in ('stage_request','process_intent','process_exit','stage','closed_stage')})
        self.isolation_auth=self.p.write('exact-unknown-isolation.json',isolation_auth)
        self.proof=dict(schema='buildbench-parallel-unknown-case-recovery-v1',scope='quarantine_finished_unknown_case_preserve_full_reservation',
            explicit_human_authorization=True,old_authorization=self.old_policy,new_authorization=self.new_policy,
            prior_state_sha256=budget.sha(self.before),old_scheduler=self.old_scheduler,new_scheduler=self.new_scheduler,
            global_lock=self.f.global_lock,writer_locks=self.f.writer_locks,target=self.target,claim_ref=self.claims[0],
            central_job=self.job,model_intent_ids=[self.intent['id']],isolation_authorization=self.isolation_auth,
            expected_absent_paths=[str(self.task/'hosted-result.json'),str(self.task/'receipt.json'),json.loads(Path(self.job['path']).read_bytes())['terminal_result_path']],
            **self.refs,**{k:self.new_body[k] for k in ('native_writer','scheduler_module','gateway','code_review','authorization_evidence')},issued_at=self.p.fixture.clock().isoformat())
        self.proof_ref=self.p.write('unknown-quarantine-recovery.json',self.proof)

    def stage(self,request):
        path=self.gate.root/'runner-stages'/request['task_id'];path.mkdir(parents=True)
        body=dict(schema='evidence-release-runner-stage-v1',round=1,successor_grant_sha256='b'*64,
            case_id=request['case_id'],task_id=request['task_id'],request_sha256=budget.sha(budget.encoded(request)))
        for name in ('stage.json','closed.json'):(path/name).write_bytes(budget.encoded(body))

    def quarantine(self,*,locked=True,actor=None):
        with ExitStack() as stack:
            stack.enter_context(patch.object(budget,'__file__',str(self.new_source)))
            if locked:stack.enter_context(self.f.locks())
            stack.enter_context(self.p.lease(actor or self.new_scheduler,reconcile_only=True))
            return self.gate.quarantine_parallel_unknown_case(self.proof_ref)

    def test_exact_unknown_appends_isolation_and_archives_claim_without_changing_any_funding(self):
        writes=[];original=budget.write_state
        def counted(path,value):
            if Path(path)==self.gate.state_path:writes.append(1)
            return original(path,value)
        with patch.object(budget,'write_state',counted):result=self.quarantine()
        self.assertEqual(len(writes),1)
        after=self.gate.state_path.read_bytes();state=json.loads(after);before=json.loads(self.before)
        self.assertEqual({k:v for k,v in state.items() if k not in ('parallel_admission','runner_unknown_isolations')},
                         {k:v for k,v in before.items() if k not in ('parallel_admission','runner_unknown_isolations')})
        self.assertEqual(state['runner_intents'],before['runner_intents'])
        for k,v in self.original_isolations.items():self.assertEqual(state['runner_unknown_isolations'][k],v)
        for path,raw in self.old_files.items():self.assertEqual(Path(path).read_bytes(),raw)
        self.assertEqual(result['snapshot']['quarantined_unknown_cny'],'6.675456')
        self.assertEqual(result['snapshot']['effective_combined_cap_cny'],'200')
        self.assertEqual(state['parallel_admission']['claims'],{})
        receipt=json.loads(Path(result['receipt']['path']).read_bytes())
        self.assertEqual(receipt['schema'],'buildbench-parallel-source-recovery-receipt-v2')
        self.assertEqual(receipt['disposition'],'quarantined_unknown');self.assertEqual(receipt['target'],self.target)
        self.assertEqual(receipt['old_registration'],self.oldreg)
        self.assertEqual(receipt['quarantined_unknown'][self.claim['claim_id']]['original'],self.oldreg['claims'][self.claim['claim_id']])
        standard=json.loads(Path(receipt['standard_isolation_receipt']['path']).read_bytes())
        self.assertEqual(standard['schema'],budget.ISOLATION_RECEIPT_SCHEMA)
        self.assertEqual(standard['authorization'],self.isolation_auth)
        self.assertFalse(any(Path(path).exists() for path in self.proof['expected_absent_paths']))
        self.assertEqual(self.quarantine()['receipt'],result['receipt']);self.assertEqual(self.gate.state_path.read_bytes(),after)
        with patch.object(budget,'__file__',str(self.new_source)),self.p.lease(self.new_scheduler):
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'retired'):
                self.gate.claim_runner_stage(0,self.request,self.workers[0],scheduler_id=self.new_scheduler['scheduler_id'])
            worker=dict(pid=701,proc_start_ticks=120,boot_id='fixture-boot');self.p.live[701]=worker
            self.assertTrue(self.gate.claim_runner_stage(0,self.p.request(6),worker,scheduler_id=self.new_scheduler['scheduler_id'])['sha256'])

    def test_alive_missing_lock_cleanup_or_unclosed_stage_refuses_without_state_change(self):
        self.p.live[401]=self.workers[0]
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.quarantine()
        self.p.live.pop(401)
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.quarantine(locked=False)
        path=Path(self.refs['process_cleanup']['path']);raw=path.read_bytes();path.unlink()
        with self.assertRaises((budget.ReleaseBudgetBlocked,OSError)):self.quarantine()
        path.write_bytes(raw)
        path=Path(self.refs['closed_stage']['path']);raw=path.read_bytes();path.unlink()
        with self.assertRaises((budget.ReleaseBudgetBlocked,OSError)):self.quarantine()
        path.write_bytes(raw)
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)

    def test_extra_active_reserved_unknown_rows_or_wrong_target_proof_are_rejected(self):
        original=self.proof_ref
        for change in ('target','modelset','absent'):
            data=deepcopy(self.proof)
            if change=='target':data['target']['intent_id']='f'*64
            elif change=='modelset':data['model_intent_ids']=[]
            else:data['expected_absent_paths']=['/wrong/absent']
            self.proof_ref=self.p.write('wrong-'+change+'.json',data)
            with self.assertRaises(budget.ReleaseBudgetBlocked):self.quarantine()
        self.proof_ref=original
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)

    def test_after_commit_new_parent_returns_same_receipt_without_rebinding(self):
        first=self.quarantine();after=self.gate.state_path.read_bytes();self.p.live.pop(601)
        actor=dict(pid=701,proc_start_ticks=120,boot_id='fixture-boot');self.p.live[701]=actor
        result=self.quarantine(actor=actor)
        self.assertEqual(result['state'],'already_recovered');self.assertEqual(result['receipt'],first['receipt'])
        self.assertEqual(self.gate.state_path.read_bytes(),after)

    def test_crash_before_authority_commit_preserves_original_state_and_allows_new_content_addressed_approval(self):
        original=budget.write_state
        def crash(path,value):
            if Path(path)==self.gate.state_path:raise OSError('injected before commit')
            return original(path,value)
        with patch.object(budget,'write_state',crash),self.assertRaises(OSError):self.quarantine()
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)
        old_ref=self.proof_ref;old_bytes=Path(old_ref['path']).read_bytes();self.p.live.pop(601)
        actor=dict(pid=701,proc_start_ticks=120,boot_id='fixture-boot');self.p.live[701]=deepcopy(actor)
        with self.assertRaises((budget.ReleaseBudgetBlocked,KeyError)):self.quarantine(actor=actor)
        actor['scheduler_id']=budget.sha(budget.encoded(dict(authorization_sha256=self.new_policy['sha256'],**actor)))
        self.proof['new_scheduler']=actor;self.proof_ref=self.p.write('new-parent-quarantine.json',self.proof)
        self.assertEqual(self.quarantine(actor=actor)['state'],'recovered')
        self.assertEqual(Path(old_ref['path']).read_bytes(),old_bytes)

    def test_valid_future_pinned_response_can_settle_once_only_under_current_reconcile_owner(self):
        self.quarantine();before=self.gate.state_path.read_bytes()
        now=self.p.fixture.clock();self.gate.clock=lambda:now+timedelta(seconds=2)
        path=self.gate.root/'runner-stages'/self.request['task_id']/self.intent['id']/'response-receipt.json'
        usage=dict(prompt_tokens=10,completion_tokens=0,total_tokens=10,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=10)
        response=path.with_name('upstream-response.raw');response.write_bytes(budget.encoded(dict(id='fixture-authenticated-response',model='deepseek-flash',usage=usage)))
        body=dict(schema='evidence-release-runner-response-v1',intent_id=self.intent['id'],payload_sha256=self.intent['payload_sha256'],
            response_sha256=self.p.ref(response)['sha256'],sent_at=json.loads(before)['runner_intents'][self.intent['id']]['sent_at'],
            completed_at=(now+timedelta(seconds=1)).isoformat(),usage=usage)
        path.write_bytes(budget.encoded(body));path.chmod(0o600)
        receipt=self.p.ref(path)
        with patch.object(budget,'__file__',str(self.new_source)),self.p.lease(self.new_scheduler,reconcile_only=True):
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                self.gate.recover_runner(self.intent['id'],response_receipt=path,expected_sha256='f'*64)
            self.assertEqual(self.gate.state_path.read_bytes(),before)
            self.gate.recover_runner(self.intent['id'],response_receipt=path,expected_sha256=receipt['sha256'])
            self.assertEqual(self.gate.runner_records()[self.intent['id']]['status'],'settled')
            self.assertEqual(self.gate.snapshot()['quarantined_unknown_cny'],'4.450304')
            self.assertIn(self.request['case_id'],self.gate.snapshot()['quarantined_case_ids'])
            after=self.gate.state_path.read_bytes()
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                self.gate.recover_runner(self.intent['id'],response_receipt=path,expected_sha256=receipt['sha256'])
            self.assertEqual(self.gate.state_path.read_bytes(),after)

    def test_archived_fee_requires_real_receipt_and_current_reconcile_owner(self):
        self.quarantine();before=self.gate.state_path.read_bytes()
        path=self.gate.root/'runner-stages'/self.request['task_id']/self.intent['id']/'response-receipt.json'
        actor=dict(pid=701,proc_start_ticks=120,boot_id='fixture-boot');self.p.live[701]=actor
        with patch.object(budget,'__file__',str(self.new_source)):
            with self.p.lease(actor,reconcile_only=True),self.assertRaises(budget.ReleaseBudgetBlocked):
                self.gate.recover_runner(self.intent['id'],response_receipt=path,expected_sha256='f'*64)
            with self.p.lease(self.new_scheduler,reconcile_only=True),self.assertRaises((budget.ReleaseBudgetBlocked,OSError)):
                self.gate.recover_runner(self.intent['id'],response_receipt=path,expected_sha256='f'*64)
            with self.p.lease(self.new_scheduler,drain_only=True),self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'drain'):
                self.gate.recover_runner(self.intent['id'],response_receipt=path,expected_sha256='f'*64)
        self.assertEqual(self.gate.state_path.read_bytes(),before)

    def test_orphan_group_other_active_claim_or_open_native_send_blocks_atomic_transition(self):
        with patch.object(budget,'_parallel_process_groups_finished',return_value=False),self.assertRaises(budget.ReleaseBudgetBlocked):self.quarantine()
        baseline=self.before;original_proof=deepcopy(self.proof)
        for change in ('peer_active','sending','reserved','extra_stage_intent'):
            state=json.loads(baseline)
            if change=='peer_active':
                peer=next(k for k in state['parallel_admission']['claims'] if k!=self.claim['claim_id'])
                state['parallel_admission']['claims'][peer]['status']='active'
            elif change=='extra_stage_intent':
                extra=self.p.intent(self.request,2)
                state['runner_intents'][extra['id']]=dict(intent=extra,status='unknown',reserve_cny='2.225152',max_seconds=600,
                    parallel_claim=self.claims[0],reserved_at=self.p.fixture.clock().isoformat(),sent_at=self.p.fixture.clock().isoformat())
            else:state['runner_intents'][self.intent['id']]['status']=change
            budget.write_state(self.gate.state_path,state);raw=self.gate.state_path.read_bytes()
            self.proof=deepcopy(original_proof);self.proof['prior_state_sha256']=budget.sha(raw)
            iso=json.loads(Path(self.isolation_auth['path']).read_bytes());iso['prior_state_sha256']=budget.sha(raw)
            self.proof['isolation_authorization']=self.p.write('bad-state-iso-'+change+'.json',iso)
            self.proof_ref=self.p.write('bad-state-'+change+'.json',self.proof)
            with self.subTest(change=change),self.assertRaises(budget.ReleaseBudgetBlocked):self.quarantine()
            self.assertEqual(self.gate.state_path.read_bytes(),raw)

    def test_serial_policy_refuses_slot1_and_a_second_active_case_without_native_writes(self):
        self.quarantine();before=self.gate.state_path.read_bytes()
        workers=[dict(pid=701,proc_start_ticks=120,boot_id='fixture-boot'),dict(pid=702,proc_start_ticks=130,boot_id='fixture-boot')]
        for w in workers:self.p.live[w['pid']]=w
        with patch.object(budget,'__file__',str(self.new_source)),self.p.lease(self.new_scheduler):
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'serial'):
                self.gate.claim_runner_stage(1,self.p.request(6),workers[0],scheduler_id=self.new_scheduler['scheduler_id'])
            self.assertEqual(self.gate.state_path.read_bytes(),before)
            self.gate.claim_runner_stage(0,self.p.request(6),workers[0],scheduler_id=self.new_scheduler['scheduler_id'])
            claimed=self.gate.state_path.read_bytes()
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'serial'):
                self.gate.claim_runner_stage(0,self.p.request(7),workers[1],scheduler_id=self.new_scheduler['scheduler_id'])
            self.assertEqual(self.gate.state_path.read_bytes(),claimed)

    def test_current_serial_registration_rejects_a_fully_bound_slot1_claim(self):
        self.quarantine();worker=dict(pid=701,proc_start_ticks=120,boot_id='fixture-boot');self.p.live[701]=worker
        with patch.object(budget,'__file__',str(self.new_source)),self.p.lease(self.new_scheduler):
            claim_ref=self.gate.claim_runner_stage(0,self.p.request(6),worker,scheduler_id=self.new_scheduler['scheduler_id'])
            state=json.loads(self.gate.state_path.read_bytes());old=json.loads(Path(claim_ref['path']).read_bytes())
            changed=dict(old,slot=1);changed.pop('claim_id');changed['claim_id']=budget.sha(budget.encoded(changed))
            new_ref=self.p.write('forged-bound-slot1.json',changed)
            entry=state['parallel_admission']['claims'].pop(old['claim_id']);entry.update(claim=changed,claim_ref=new_ref)
            state['parallel_admission']['claims'][changed['claim_id']]=entry
            budget.write_state(self.gate.state_path,state)
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'serial'):self.gate._parallel_registration(state)

    def test_serial_first_healthy_terminal_closes_before_next_case_can_claim(self):
        self.quarantine();history=json.loads(self.gate.state_path.read_bytes())['parallel_admission']['source_history']
        workers=[dict(pid=701,proc_start_ticks=120,boot_id='fixture-boot'),dict(pid=702,proc_start_ticks=130,boot_id='fixture-boot')]
        for w in workers:self.p.live[w['pid']]=w
        first=self.p.request(6);second=self.p.request(7)
        with patch.object(budget,'__file__',str(self.new_source)),self.p.lease(self.new_scheduler):
            claim_ref=self.gate.claim_runner_stage(0,first,workers[0],scheduler_id=self.new_scheduler['scheduler_id'])
            claim=json.loads(Path(claim_ref['path']).read_bytes());self.stage(first)
            terminal=self.p.write('serial-first-terminal.json',dict(schema='buildbench-central-worker-result-v1',claim_ref=claim_ref,
                **{k:claim[k] for k in ('case_id','task_id','request_sha256')},result={'state':'completed'}))
            self.gate.close_runner_stage(claim['claim_id'],terminal)
            self.assertTrue(self.gate.claim_runner_stage(0,second,workers[1],scheduler_id=self.new_scheduler['scheduler_id'])['sha256'])
            after=json.loads(self.gate.state_path.read_bytes())
            self.assertEqual(after['parallel_admission']['source_history'],history)
            self.assertEqual(after['runner_intents'],json.loads(self.before)['runner_intents'])


if __name__=='__main__':unittest.main()
