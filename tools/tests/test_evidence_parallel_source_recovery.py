"""Explicitly retire dead, zero-dispatch claims; preserve all financial history."""
from contextlib import ExitStack,contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

if os.name=='posix':import fcntl

from tools import evidence_release_budget as budget
from tools.tests import test_evidence_parallel_unknown_isolation as isolation


@unittest.skipUnless(os.name=='posix','native source recovery')
class SourceRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.f=isolation.ParallelUnknownIsolationTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.p=self.f.p;self.gate=self.f.gate;self.original_source=Path(budget.__file__).resolve()
        old=self.f.policy_body
        old.update(agent_total_seconds=1200,worker_module=old['scheduler_module'],worker_callable='run_worker')
        self.f.policy=self.p.write('old-reviewed-policy.json',old);self.f.isolate()
        self.old_policy=self.f.policy;self.old_body=deepcopy(old)
        self.old_scheduler=dict(self.p.scheduler)
        self.old_scheduler['scheduler_id']=budget.sha(budget.encoded(dict(authorization_sha256=self.old_policy['sha256'],
            **{k:self.old_scheduler[k] for k in ('pid','proc_start_ticks','boot_id')})))
        self.p.scheduler=self.old_scheduler
        self.retired={}
        with self.p.lease():
            self.gate.bind_parallel_claims(self.old_policy,self.old_scheduler)
            for slot,index in enumerate((2,3)):
                req=self.p.request(index)
                claimref=self.gate.claim_runner_stage(slot,req,self.p.workers[slot],scheduler_id=self.old_scheduler['scheduler_id'])
                claim=json.loads(Path(claimref['path']).read_bytes())
                batch=Path(self.p.freeze['path']).parent
                case=batch/'cases'/budget.sha(budget.encoded(req['case_id']))[:16]
                task=case/'tasks'/req['task_id'];task.mkdir(parents=True)
                (task/'intent.json').write_bytes(budget.encoded(req))
                (case/'state.json').write_bytes(budget.encoded(dict(case_id=req['case_id'],state='agent',rounds=[dict(
                    round=1,agent_request=req,candidate=None,agent_receipt=None,validations=[])])))
                error=self.p.write('worker-error-'+str(slot)+'.json',dict(schema='buildbench-central-worker-error-v1',
                    error_type='ValueError',traceback='ValueError: Agent_admission:budget lease held by another writer\n',
                    observed_at=self.p.fixture.clock().isoformat(),observed_pid=self.p.workers[slot]['pid'],
                    **{k:req[k] for k in ('experiment_id','freeze_sha256','case_id','task_id')},
                    request_sha256=claim['request_sha256'],claim_ref=claimref,worker_module=old['worker_module'],
                    worker_callable=old['worker_callable'],scheduler_module=old['scheduler_module']))
                self.retired[claim['claim_id']]=dict(claim_ref=claimref,stage_intent=self.p.ref(task/'intent.json'),
                    case_state=self.p.ref(case/'state.json'),worker_errors=[error])
        self.before=self.gate.state_path.read_bytes()
        self.oldreg=deepcopy(json.loads(self.before)['parallel_admission'])
        self.new_source=self.p.fixture.root/'reviewed-new-native.py';self.new_source.write_bytes(self.original_source.read_bytes())
        new=deepcopy(old);new.update(native_writer=self.p.ref(self.new_source),historical_parallel_authorizations=[self.old_policy])
        self.new_policy=self.p.write('new-reviewed-policy.json',new);self.new_body=new
        self.new_scheduler=dict(pid=301,proc_start_ticks=50,boot_id='fixture-boot')
        self.p.live[301]=deepcopy(self.new_scheduler)
        self.new_scheduler['scheduler_id']=budget.sha(budget.encoded(dict(authorization_sha256=self.new_policy['sha256'],**self.new_scheduler)))
        for pid in (101,201,202):self.p.live.pop(pid)
        dead=patch.object(budget,'_process_finished',lambda identity:identity['pid'] not in self.p.live)
        dead.start();self.addCleanup(dead.stop)
        cap=json.loads(self.p.fixture.amendment.read_bytes())
        self.writer_locks=[str(Path(r['path']).parent/'writer.lock') for r in cap['freeze_set']]
        collection=json.loads(Path(new['collection']['path']).read_bytes());self.global_lock=collection['single_dispatcher_lock']
        self.proof=dict(schema='buildbench-parallel-source-recovery-v1',scope='retire_unstarted_claims_replace_reviewed_sources',
            explicit_human_authorization=True,old_authorization=self.old_policy,new_authorization=self.new_policy,
            prior_state_sha256=budget.sha(self.before),old_scheduler=self.old_scheduler,new_scheduler=self.new_scheduler,
            global_lock=self.global_lock,writer_locks=self.writer_locks,retired_claims=self.retired,
            **{k:new[k] for k in ('native_writer','scheduler_module','gateway','code_review','authorization_evidence')},
            issued_at=self.p.fixture.clock().isoformat())
        self.proof_ref=self.p.write('source-recovery.json',self.proof)
        self.unchanged={r['path']:Path(r['path']).read_bytes() for row in json.loads(self.before)['runner_unknown_isolations'].values()
                        for r in (row['receipt'],row['authorization'],row['before_state'])}

    @contextmanager
    def locks(self):
        with ExitStack() as stack:
            for name in [self.global_lock,*self.writer_locks]:
                path=Path(name);path.touch(exist_ok=True);path.chmod(0o600)
                fd=stack.enter_context(path.open('r+b'));fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            yield

    def recover(self,*,locked=True,source=None):
        with ExitStack() as stack:
            stack.enter_context(patch.object(budget,'__file__',str(source or self.new_source)))
            if locked:stack.enter_context(self.locks())
            stack.enter_context(self.p.lease(getattr(self,'calling_scheduler',self.new_scheduler),reconcile_only=True))
            return self.gate.recover_parallel_sources(self.proof_ref)

    def test_two_zero_dispatch_claims_retire_idempotently_without_money_or_old_file_changes(self):
        result=self.recover();after=self.gate.state_path.read_bytes();state=json.loads(after)
        self.assertEqual(result['state'],'recovered')
        self.assertEqual({k:v for k,v in state.items() if k!='parallel_admission'},
                         {k:v for k,v in json.loads(self.before).items() if k!='parallel_admission'})
        self.assertEqual(state['parallel_admission']['claims'],{})
        self.assertEqual(state['parallel_admission']['scheduler'],self.new_scheduler)
        self.assertEqual(state['parallel_admission']['authorization'],self.new_policy)
        self.assertEqual(result['snapshot']['quarantined_unknown_cny'],'4.450304')
        self.assertEqual(result['snapshot']['effective_combined_cap_cny'],'200')
        archive=state['parallel_admission']['source_history'][-1]
        receipt=json.loads(Path(archive['path']).read_bytes())
        self.assertEqual(receipt['old_registration'],self.oldreg)
        self.assertEqual(set(receipt['retired_unstarted']),set(self.retired))
        for key,entry in receipt['retired_unstarted'].items():self.assertEqual(entry['original'],self.oldreg['claims'][key])
        for path,raw in self.unchanged.items():self.assertEqual(Path(path).read_bytes(),raw)
        self.assertEqual(self.recover()['state'],'already_recovered')
        self.assertEqual(self.gate.state_path.read_bytes(),after)
        with patch.object(budget,'__file__',str(self.new_source)),self.p.lease(self.new_scheduler):
            for index in (2,3):
                with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'retired'):
                    self.gate.claim_runner_stage(0,self.p.request(index),self.p.workers[0],scheduler_id=self.new_scheduler['scheduler_id'])
            worker=dict(pid=401,proc_start_ticks=80,boot_id='fixture-boot');self.p.live[401]=worker
            fresh=self.gate.claim_runner_stage(0,self.p.request(4),worker,scheduler_id=self.new_scheduler['scheduler_id'])
            self.assertTrue(fresh['sha256'])

    def test_same_reviewed_sources_can_recover_owner_without_a_fake_source_upgrade(self):
        self.proof.update(new_authorization=self.old_policy,native_writer=self.old_body['native_writer'])
        self.new_scheduler['scheduler_id']=budget.sha(budget.encoded(dict(authorization_sha256=self.old_policy['sha256'],
            **{k:self.new_scheduler[k] for k in ('pid','proc_start_ticks','boot_id')})))
        self.proof['new_scheduler']=self.new_scheduler
        self.proof_ref=self.p.write('same-source-recovery.json',self.proof)
        self.assertEqual(self.recover(source=self.original_source)['state'],'recovered')

    def test_committed_approval_returns_same_receipt_to_new_parent_without_rebinding(self):
        first=self.recover();after=self.gate.state_path.read_bytes()
        self.p.live.pop(301)
        self.calling_scheduler=dict(pid=401,proc_start_ticks=60,boot_id='fixture-boot')
        self.p.live[401]=self.calling_scheduler
        repeated=self.recover()
        self.assertEqual(repeated['state'],'already_recovered')
        self.assertEqual(repeated['receipt'],first['receipt'])
        self.assertEqual(repeated['recovery_authorization'],self.proof_ref)
        self.assertEqual(self.gate.state_path.read_bytes(),after)

    def test_uncommitted_dead_approval_owner_is_refused_then_new_content_addressed_proof_can_apply(self):
        original=self.proof_ref;original_bytes=Path(original['path']).read_bytes()
        self.p.live.pop(301)
        self.calling_scheduler=dict(pid=401,proc_start_ticks=60,boot_id='fixture-boot')
        self.p.live[401]=deepcopy(self.calling_scheduler)
        with self.assertRaises((budget.ReleaseBudgetBlocked,KeyError)):self.recover()
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)
        self.calling_scheduler['scheduler_id']=budget.sha(budget.encoded(dict(
            authorization_sha256=self.new_policy['sha256'],**self.calling_scheduler)))
        self.proof['new_scheduler']=self.calling_scheduler
        self.proof_ref=self.p.write('new-parent-approval.json',self.proof)
        self.assertEqual(self.recover()['state'],'recovered')
        self.assertEqual(Path(original['path']).read_bytes(),original_bytes)

    def test_retired_source_history_cannot_be_trimmed_or_detached_from_current_authorization(self):
        self.recover();after=self.gate.state_path.read_bytes()
        for change in ('trim','wrong_authorization'):
            state=json.loads(after)
            if change=='trim':state['parallel_admission']['source_history']=[]
            else:state['parallel_admission']['authorization']=self.old_policy
            budget.write_state(self.gate.state_path,state)
            with self.subTest(change=change),self.assertRaises(budget.ReleaseBudgetBlocked):self.recover()
        budget.write_state(self.gate.state_path,json.loads(after))

    def test_live_worker_missing_locks_or_changed_state_is_refused(self):
        self.p.live[201]=self.p.workers[0]
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.recover()
        self.p.live.pop(201)
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.recover(locked=False)
        self.proof['prior_state_sha256']='f'*64;self.proof_ref=self.p.write('wrong-cas.json',self.proof)
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.recover()
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)

    def test_any_hosted_workspace_stage_or_model_evidence_blocks_retirement(self):
        entry=next(iter(self.retired.values()));task=Path(entry['stage_intent']['path']).parent
        for name in ('hosted-intent.json','workspace','hosted-preparation.json','hosted-result.json'):
            path=task/name;path.mkdir() if name=='workspace' else path.write_bytes(b'{}')
            with self.subTest(name=name),self.assertRaises(budget.ReleaseBudgetBlocked):self.recover()
            path.rmdir() if path.is_dir() else path.unlink()
        req=self.oldreg['claims'][next(iter(self.retired))]['stage_request']
        stage=self.gate.root/'runner-stages'/req['task_id'];stage.mkdir()
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.recover()
        stage.rmdir()
        state=json.loads(self.before);state['runner_intents']['f'*64]=dict(status='unknown',reserve_cny='2.225152',
            intent={'stage_sha256':budget.sha(budget.encoded(req))})
        budget.write_state(self.gate.state_path,state);self.before=self.gate.state_path.read_bytes()
        self.proof['prior_state_sha256']=budget.sha(self.before);self.proof_ref=self.p.write('model-history.json',self.proof)
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.recover()
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)

    def test_wrong_source_contract_or_unbound_worker_error_is_refused(self):
        wrong=deepcopy(self.new_body);wrong['account_identity_sha256']='a'*64
        self.proof['new_authorization']=self.p.write('wrong-contract.json',wrong)
        self.proof_ref=self.p.write('wrong-contract-recovery.json',self.proof)
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.recover()
        self.proof['new_authorization']=self.new_policy
        entry=next(iter(self.proof['retired_claims'].values()));entry['worker_errors']=[]
        self.proof_ref=self.p.write('missing-error-recovery.json',self.proof)
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.recover()
        self.assertEqual(self.gate.state_path.read_bytes(),self.before)


if __name__=='__main__':unittest.main()
