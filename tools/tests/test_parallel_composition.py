"""Full synthetic native/proof/Runner-gate/gateway composition; no network or Agent."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import json
import os
import subprocess
import sys
from types import ModuleType
REAL_POPEN=subprocess.Popen
from pathlib import Path
from types import SimpleNamespace
import unittest
import time
from importlib.util import spec_from_file_location,module_from_spec
from unittest.mock import patch
from tools import evidence_release_budget as native, evidence_release_runner_gateway as gateway
# Optional explicit source under review; only this standalone fixture honors it.
if os.environ.get('BB_COMPOSITION_GATEWAY_SOURCE'):
    spec=spec_from_file_location('_composition_gateway_under_review',os.environ['BB_COMPOSITION_GATEWAY_SOURCE'])
    gateway=module_from_spec(spec);spec.loader.exec_module(gateway)
from tools.tests import test_budget_cap_amendment as cap_fixtures
from tools.evident_eval import case_batch as b, case_catalog as c
from tools.evident_eval import central_coordinator as central, hosted_budget_period as period_module
from tools.evident_eval import hosted_budget_amendment as amendment_module
from tools.evident_eval.tests.test_hosted_budget_period import MODEL
from tools.evident_eval import production_parallel_worker as production_worker
from tools.evident_eval import parallel_hosted_executor as process_module
from tools.evident_eval.shared_admission import SharedAdmission


@unittest.skipUnless(os.name=='posix' and os.uname().sysname=='Linux','synthetic Linux native authority')
class FullCompositionTests(unittest.TestCase):
    def write(self,path,value):
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(native.encoded(value));return b.ref(path)
    def setUp(self):
        self.f=cap_fixtures.CapAmendmentTests();self.f.setUp();self.addCleanup(self.f.doCleanups);self.f.prepare_cap()
        self.n=self.f.current;self.root=self.f.root;self.now=[self.f.clock()];self.n.clock=lambda:self.now[0]
        self.package=Path(central.__file__).resolve().parent;self.repo=self.package.parent.parent
        self.roots=[str(self.root),str(self.repo),str(Path(gateway.__file__).resolve().parent.parent)];self.ids=['case-%03d'%i for i in range(200)]
        self.model=deepcopy(MODEL);self.account=gateway.account_identity('fixture-key')
        self.agent=self.write(self.root/'synthetic-agent.json',dict(inert=True))
        oldgateway=self.root/'old_gateway.py';oldgateway.write_text('# previous synthetic gateway\n')
        self.period=dict(schema=period_module.PERIOD_SCHEMA,authority_id=native.AUTHORITY_ID,period_id=native.INCREMENTAL_PERIOD,
            authority_lock=str(self.n.lock_path),successor_grant_sha256='b'*64,aggregate_limit_cny='120',release_limit_cny='5',
            runner_experiment_id='runner200-evidence061-resource-correction-20261107',account_identity_sha256=self.account,
            offpeak_only=True,legacy_external_committed_cny='0')
        period_ref=self.write(self.root/'period.json',self.period)
        cap=json.loads(self.f.amendment.read_bytes());freezes=[];configs=[]
        for index,old in enumerate(cap['freeze_set']):
            path=Path(old['path']);cases=self.ids if index==0 else self.ids[:81] if index==1 else self.ids[81:]
            config=dict(experiment_id=path.parent.parent.name,model=self.model,allowed_roots=self.roots,
                cases=[dict(case_id=x,original_sha256='1'*64) for x in cases],agent=dict(zip=self.agent),
                budget=dict(period_id=native.INCREMENTAL_PERIOD,limit_cny='120',period_authorization=period_ref),
                model_time_gate=dict(timezone='Asia/Shanghai',case_margin_seconds=120,calendar=dict(source_url='synthetic',ordinary_weekday_ranges=[['2026-11-06','2026-11-06']])),
                hosted_rounds=dict(batch_root=str(path.parent),agent_env={},incremental_gateway=dict(authority_authorization=b.ref(self.n.authorization_path))))
            freezes.append(self.write(path,dict(config=config,simulation=False)));configs.append(config)
        self.config=configs[1];self.freeze=freezes[1]
        # These are fresh synthetic fixture records, never production recovery.
        state=json.loads(self.f.before);state['runner_intents']={};native.write_state(self.n.state_path,state)
        self.f.before=self.n.state_path.read_bytes()
        review=self.write(self.root/'runner-review.json',dict(schema='buildbench-budget-cap-runtime-review-v1',
            native_writer=b.ref(Path(native.__file__).resolve()),effective_gateway=b.ref(oldgateway),
            runner_modules=[b.ref(self.package/name) for name in ('hosted_budget_amendment.py','hosted_budget_period.py','hosted_cohort_successor.py')]))
        cap.update(freeze_set=freezes,native_writer=b.ref(Path(native.__file__).resolve()),effective_gateway=b.ref(oldgateway),runner_review=review,prior_state_sha256=native.sha(self.f.before))
        self.write(self.f.amendment,cap);self.f.amend()
        collection=self.write(self.root/'collection.json',dict(fixed_denominator=200,fixed_case_ids=self.ids,single_dispatcher_lock=str(self.root/'dispatcher.lock'),partitions=[
            dict(root=str(Path(freezes[i]['path']).parent),case_ids=self.ids[:81] if i==1 else self.ids[81:],freeze=freezes[i]) for i in (1,2)]))
        proof=dict(schema=central.PARALLEL_SCHEMA,scope=central.PARALLEL_SCOPE,explicit_human_authorization=True,max_slots=2,
            effective_combined_cap_cny='200',agent_total_seconds=1200,owner_recovery_allowed=True,
            budget_amendment=b.ref(self.f.amendment),model=self.model,agent_zip_sha256=self.agent['sha256'],
            account_identity_sha256=self.account,native_authorization_sha256=self.n.identity['authorization_sha256'],
            native_writer=b.ref(Path(native.__file__).resolve()),gateway=b.ref(Path(gateway.__file__).resolve()),
            predecessor_native_writer=cap['native_writer'],predecessor_gateway=cap['effective_gateway'],
            scheduler_module=b.ref(Path(central.__file__).resolve()),worker_module=b.ref(self.package/'production_parallel_worker.py'),
            worker_callable='run_worker',cleanup_callable='cleanup_case',
            runner_module=b.ref(Path(amendment_module.__file__).resolve()),collection=collection,freeze_set=freezes[1:],
            code_review=cap['authorization_evidence'],authorization_evidence=cap['authorization_evidence'],issued_at=self.now[0].isoformat(),
            **{key:self.period[key] for key in ('authority_id','period_id','authority_lock','successor_grant_sha256')})
        self.proof=self.write(self.root/'parallel.json',proof)
        self.authorization=dict(issued_at=(self.now[0]-timedelta(hours=1)).isoformat(),expires_at=(self.now[0]+timedelta(hours=2)).isoformat(),budget_amendment=b.ref(self.f.amendment),parallel_admission=self.proof)
        self.scheduler=dict(pid=101,proc_start_ticks=10,boot_id='synthetic-boot')
        self.scheduler['scheduler_id']=c.digest(dict(authorization_sha256=self.proof['sha256'],**self.scheduler))
        self.worker=dict(pid=201,proc_start_ticks=20,boot_id='synthetic-boot');self.actor=self.scheduler
        self.live={x['pid']:{key:x[key] for key in ('pid','proc_start_ticks','boot_id')} for x in (self.scheduler,self.worker)}
        def resolve(pid=None):return deepcopy(self.live[self.actor['pid'] if pid is None else pid])
        self.resolve=resolve
        guard=patch.object(native,'process_identity',resolve);guard.start();self.addCleanup(guard.stop)
        for name in ('socket.create_connection','subprocess.Popen'):
            guard=patch(name,side_effect=AssertionError('real external operation forbidden'));guard.start();self.addCleanup(guard.stop)
        if self._testMethodName!='test_actual_central_first_owner_registers_without_existing_registry':
            with self.lease():self.n.bind_parallel_claims(self.proof,self.scheduler)
        amendment=amendment_module.BudgetAmendment(self.config,self.authorization,self.period)
        self.assertEqual(amendment.registered_gateway,cap['effective_gateway'])
        self.assertEqual(amendment.effective_gateway,proof['gateway'])
        self.policy=central.ParallelAdmission(self.config,self.authorization,self.period,process_resolver=resolve)
        with self.lease(observe_only=True):
            closing=[dict(id=k,period_id=native.INCREMENTAL_PERIOD,scope='release061',status=v['status'],reservation_cny=v['reserve_cny'],cost_cny=v.get('actual_cny')) for k,v in self.n.release_records().items() if v['status']!='canceled']
        self.gate=period_module.IncrementalRequestGate(self.config,self.authorization,self.period,json.loads(self.f.project.read_bytes()),
            dict(schema='buildbench-joint-incremental-release-close-v1',period_id=native.INCREMENTAL_PERIOD,authority_id=native.AUTHORITY_ID,requests=closing),
            clock=lambda:self.now[0],budget_amendment=amendment,parallel_admission=self.policy)
        self.posts=[];self.gets=[]
        self.bridge=SimpleNamespace(_json_bytes=gateway.encoded,_parse_json=json.loads,ChatProxy=SimpleNamespace(_map_request=lambda owner,payload:dict(payload),_normalize_response=lambda response:response,_real_send=self.send))
    @contextmanager
    def lease(self,**kwargs):
        with self.n.lease('runner200',successor_authorization_sha256='b'*64,**kwargs):yield self.n
    def balance(self,owner,key):
        self.assertIsNone(self.n._fd);self.gets.append(1);return '100'
    def send(self,owner,payload,key,timeout):
        self.assertIsNone(self.n._fd);self.posts.append(1)
        usage=dict(prompt_tokens=20,completion_tokens=1,total_tokens=21,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=20)
        return SimpleNamespace(status=200,body=gateway.encoded(dict(id='synthetic-response',model='deepseek-flash',usage=usage)),headers={})
    @contextmanager
    def loopback(self,owner):
        owner._accepting=True;owner._token='ephemeral';owner.base_url='http://127.0.0.1:1'
        try:yield
        finally:owner._accepting=False
    def make(self,claim=None,probe=False):
        return gateway.RunnerGateway(self.config,self.gate,{},self.n,self.bridge,lambda:'fixture-key',lambda:self.now[0]+timedelta(hours=1),
            freeze_sha256=self.freeze['sha256'],clock=lambda:self.now[0],loopback=self.loopback,balance_getter=self.balance,account_sleep=lambda seconds:None,
            parallel_claim=claim,parallel_scheduler=self.scheduler,probe_only=probe)
    def request(self):
        req=dict(schema='buildbench-validation-stage-request-v1',experiment_id=self.config['experiment_id'],freeze_sha256=self.freeze['sha256'],
            case_id=self.ids[0],round=1,stage='agent',original_sha256='1'*64,input_candidate_sha256='1'*64,previous_candidate=None,
            feedback=None,history=[],agent_total_seconds=1200)
        return dict(req,task_id=c.digest(req)[:32])
    def test_actual_gate_native_gateway_dispatch_and_no_replay(self):
        request=self.request()
        with self.lease():claim=self.n.claim_runner_stage(0,request,self.worker,scheduler_id=self.scheduler['scheduler_id'])
        self.actor=self.worker;obj=self.make(claim)
        payload=dict(model='deepseek-flash',messages=[dict(role='user',content='synthetic')],max_tokens=16)
        with obj.session(request):
            self.assertEqual(obj.handle_request(payload).status,200)
            with self.assertRaisesRegex(ValueError,'replay'):obj.handle_request(payload)
        self.assertEqual(self.posts,[1])
        with self.lease(observe_only=True):
            self.assertEqual([x['status'] for x in self.n.runner_records().values()],['settled'])
        self.assertTrue(obj.request_states(request)['closed'])
    def lock_rotation_fixture(self,seconds,*,near_deadline=False):
        request=self.request()
        with self.lease():claim=self.n.claim_runner_stage(0,request,self.worker,scheduler_id=self.scheduler['scheduler_id'])
        self.actor=self.worker;obj=self.make(claim)
        payload=dict(model='deepseek-flash',messages=[dict(role='user',content='one inert payload')],max_tokens=16)
        with obj.session(request):
            if near_deadline:obj._monotonic=time.monotonic()-1199.0
            code=("import fcntl,hashlib,sys,time\nfrom pathlib import Path\n"
                  "with open(sys.argv[1],'r+') as lock:\n fcntl.flock(lock,fcntl.LOCK_EX)\n print('held',flush=True)\n end=time.monotonic()+float(sys.argv[2])\n"
                  " while time.monotonic()<end:\n  hashlib.sha256(Path(sys.argv[3]).read_bytes()).digest()\n  time.sleep(.005)\n")
            process=REAL_POPEN([sys.executable,'-c',code,str(self.n.lock_path),str(seconds),self.proof['path']],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                self.assertEqual(process.stdout.readline().strip(),'held')
                if near_deadline:
                    with self.assertRaisesRegex(ValueError,'deadline_elapsed'):obj.handle_request(payload)
                    self.assertEqual(self.posts,[])
                    with obj._lease(observe=True):self.assertEqual(self.n.runner_records(),{})
                else:
                    self.assertEqual(obj.handle_request(payload).status,200)
                    with self.assertRaisesRegex(ValueError,'replay'):obj.handle_request(payload)
                    self.assertEqual(self.posts,[1])
                process.wait(timeout=3);self.assertEqual(process.returncode,0)
                event=obj.last_native_lease_wait
                self.assertGreaterEqual(event['wait_seconds'],seconds-.2)
                self.assertEqual(event['outcome'],'acquired');self.assertLess(event['wait_seconds'],30)
                self.assertTrue(Path(event['diagnostic_ref']['path']).is_file())
            finally:
                if process.poll() is None:process.kill();process.wait(timeout=3)
                process.stdout.close();process.stderr.close()

    def test_two_process_metadata_lock_rotates_after_point8_seconds(self):self.lock_rotation_fixture(.8)
    def test_two_process_metadata_lock_rotates_after_1point5_seconds(self):self.lock_rotation_fixture(1.5)
    def test_native_lock_wait_consumes_original_agent1200_remaining(self):self.lock_rotation_fixture(1.5,near_deadline=True)

    def test_dead_parent_or_stop_never_creates_a_new_request(self):
        request=self.request()
        with self.lease():claim=self.n.claim_runner_stage(0,request,self.worker,scheduler_id=self.scheduler['scheduler_id'])
        self.actor=self.worker;obj=self.make(claim);sleeps=[];obj._native_lease_sleep=sleeps.append
        payload=dict(model='deepseek-flash',messages=[dict(role='user',content='must never send')],max_tokens=16)
        with obj.session(request):
            before=self.n.state_path.read_bytes();resolve=self.resolve
            def parent_gone(pid=None):
                if pid==self.scheduler['pid']:raise native.ReleaseBudgetBlocked('parallel process identity unavailable')
                return resolve(pid)
            with patch.object(native,'process_identity',parent_gone):
                with self.assertRaises((ValueError,native.ReleaseBudgetBlocked)):obj.handle_request(payload)
            self.assertEqual(self.n.state_path.read_bytes(),before)
            (self.n.root/'STOP').write_text('temporary local fixture only')
            with self.assertRaises((ValueError,native.ReleaseBudgetBlocked)):obj.handle_request(payload)
            self.assertEqual(self.n.state_path.read_bytes(),before)
            self.assertEqual(self.posts,[]);self.assertEqual(sleeps,[])

    def test_send_ticket_posts_while_other_slot_metadata_lock_is_held(self):
        request=self.request();peer=dict(request,case_id=self.ids[1]);peer.pop('task_id');peer['task_id']=c.digest(peer)[:32]
        other=dict(pid=202,proc_start_ticks=30,boot_id='synthetic-boot');self.live[202]=other
        with self.lease():
            claim=self.n.claim_runner_stage(0,request,self.worker,scheduler_id=self.scheduler['scheduler_id'])
            self.n.claim_runner_stage(1,peer,other,scheduler_id=self.scheduler['scheduler_id'])
        self.actor=self.worker;obj=self.make(claim);original=self.gate.dispatch;sender=self.bridge.ChatProxy._real_send
        payload=dict(model='deepseek-flash',messages=[dict(role='user',content='fresh funded ticket')],max_tokens=16)
        held_process=[]
        code="import fcntl,sys,time\nwith open(sys.argv[1],'r+') as f:\n fcntl.flock(f,fcntl.LOCK_EX)\n print('held',flush=True)\n time.sleep(1.5)\n"
        def wrapped(request,key,payload_sha,tx,send_once,**kwargs):
            def boundary():
                process=REAL_POPEN([sys.executable,'-c',code,str(self.n.lock_path)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                held_process.append(process);self.assertEqual(process.stdout.readline().strip(),'held')
                def network(owner,*args):
                    self.assertIsNone(process.poll(),'POST waited for a second native lease')
                    self.assertIsNone(self.n._fd,'network entered with native lock')
                    return sender(owner,*args)
                self.bridge.ChatProxy._real_send=network
                try:return send_once()
                finally:
                    self.bridge.ChatProxy._real_send=sender
                    if process.poll() is None:process.wait(timeout=5)
                    process.stdout.close();process.stderr.close()
            return original(request,key,payload_sha,tx,boundary,**kwargs)
        self.gate.dispatch=wrapped
        with obj.session(request):
            self.assertEqual(obj.handle_request(payload).status,200)
            with self.assertRaisesRegex(ValueError,'replay'):obj.handle_request(payload)
        self.assertEqual(self.posts,[1]);self.assertEqual(len(held_process),1)
        with self.lease(observe_only=True):self.assertEqual([r['status'] for r in self.n.runner_records().values()],['settled'])

    def test_real_native_network_error_keeps_ticket_boundary_and_full_unknown(self):
        request=self.request()
        with self.lease():claim=self.n.claim_runner_stage(0,request,self.worker,scheduler_id=self.scheduler['scheduler_id'])
        self.actor=self.worker;obj=self.make(claim)
        def failed(owner,*args):self.posts.append(1);raise TimeoutError('fixture-key unknown upstream response')
        self.bridge.ChatProxy._real_send=failed
        with obj.session(request):
            with self.assertRaises(gateway.DispatchUncertain) as caught:
                obj.handle_request(dict(model='deepseek-flash',messages=[dict(role='user',content='inert failure')],max_tokens=16))
            self.assertIsInstance(caught.exception.original_error,TimeoutError)
        with self.lease(observe_only=True):
            rows=self.n.runner_records();self.assertEqual(len(rows),1);identity,row=next(iter(rows.items()))
            self.assertEqual(row['status'],'unknown');self.assertEqual(row['reserve_cny'],str(gateway.RESERVE))
        directory=self.n.root/'runner-stages'/request['task_id']/identity
        self.assertTrue((directory/'send-ticket-v1.json').is_file());self.assertTrue((directory/'transport-entry-v1.json').is_file())
        self.assertFalse((directory/'response-receipt.json').exists());self.assertEqual(self.posts,[1])
        errors=[c.read(path) for path in directory.glob('send-failure-v1-*.json')]
        self.assertEqual(errors[0]['phase'],'transport');self.assertNotIn('fixture-key',json.dumps(errors))

    def test_real_gate_final_freshness_failure_cannot_issue_ticket(self):
        request=self.request()
        with self.lease():claim=self.n.claim_runner_stage(0,request,self.worker,scheduler_id=self.scheduler['scheduler_id'])
        self.actor=self.worker;obj=self.make(claim);mark=self.n.mark_runner_sending;write=gateway._private_write
        def aged(*args,**kwargs):mark(*args,**kwargs);self.now[0]+=timedelta(seconds=61)
        self.n.mark_runner_sending=aged
        def evidence(path,raw):
            if path.name.startswith('send-failure-v1-'):self.assertIsNone(self.n._fd,'error diagnostics held native lease')
            return write(path,raw)
        with obj.session(request),patch.object(gateway,'_private_write',side_effect=evidence):
            with self.assertRaisesRegex(ValueError,'incremental_account_observation_expired_before_send'):
                obj.handle_request(dict(model='deepseek-flash',messages=[dict(role='user',content='inert final gate')],max_tokens=16))
        self.assertEqual(self.posts,[])
        with self.lease(observe_only=True):
            identity,row=next(iter(self.n.runner_records().items()));self.assertEqual(row['status'],'unknown')
        directory=self.n.root/'runner-stages'/request['task_id']/identity
        self.assertFalse((directory/'send-ticket-v1.json').exists());self.assertFalse((directory/'transport-entry-v1.json').exists())
        errors=[c.read(path) for path in directory.glob('send-failure-v1-*.json')]
        self.assertEqual(errors[0]['phase'],'authorization_transaction')

    def stop_post_fixture(self,*,fail=False):
        request=self.request()
        with self.lease():claim=self.n.claim_runner_stage(0,request,self.worker,scheduler_id=self.scheduler['scheduler_id'])
        self.actor=self.worker;obj=self.make(claim);send=self.send
        def stop_then_response(owner,payload,key,timeout):
            response=send(owner,payload,key,timeout)
            (self.n.root/'STOP').write_text('temporary fixture only')
            if fail:raise TimeoutError('synthetic unconfirmed response')
            return response
        self.bridge.ChatProxy._real_send=stop_then_response
        payload=dict(model='deepseek-flash',messages=[dict(role='user',content='synthetic STOP')],max_tokens=16)
        with obj.session(request):
            if fail:
                with self.assertRaises(gateway.DispatchUncertain):obj.handle_request(payload)
            else:self.assertEqual(obj.handle_request(payload).status,200)
            with obj._lease(drain=True):
                rows=self.n.runner_records();self.assertEqual(len(rows),1)
                row=next(iter(rows.values()))
                self.assertEqual(row['status'],'unknown' if fail else 'settled')
                if fail:self.assertEqual(row['reserve_cny'],str(gateway.RESERVE))
            if not fail:
                directory=self.n.root/'runner-stages'/request['task_id']/row['intent']['id']
                raw=(directory/'upstream-response.raw').read_bytes();receipt=c.read(directory/'response-receipt.json')
                self.assertEqual(receipt['response_sha256'],gateway.sha(raw))
                self.assertEqual(receipt['intent_id'],row['intent']['id'])
                self.assertEqual(row['response_sha256'],gateway.sha(raw))
            with self.assertRaises((ValueError,RuntimeError)):
                obj.handle_request(dict(payload,messages=[dict(role='user',content='must not send')]))
            self.assertEqual(self.posts,[1])
        self.assertTrue(obj.request_states(request)['closed'])

    def test_stop_during_post_true_response_drains_settlement_once(self):self.stop_post_fixture()
    def test_stop_during_post_error_drains_unknown_full_hold(self):self.stop_post_fixture(fail=True)

    def test_actual_zero_slot_central_epoch_recovery(self):
        obj=self.make(probe=True)
        obj._balance_getter=lambda owner,key:(_ for _ in ()).throw(TimeoutError('synthetic outage'))
        with self.assertRaises(gateway.BalanceAdmissionError):obj.probe_account_ready()
        obj=self.make(probe=True);before=len(self.gets)
        with self.assertRaises(native.ParallelAccountWait):obj.probe_account_ready()
        self.assertEqual(len(self.gets),before)
        self.now[0]+=timedelta(seconds=31);result=obj.probe_account_ready()
        self.assertTrue(result['ready']);self.assertEqual(result['account_wait']['epoch'],1)
        self.assertNotIn('fixture-key',json.dumps(result));self.assertEqual(self.posts,[])
        with self.lease(observe_only=True):self.assertEqual(self.n.runner_records(),{})

    def test_actual_central_first_owner_registers_without_existing_registry(self):
        proof=json.loads(Path(self.proof['path']).read_bytes())
        coordinator=central.CentralCoordinator(self.root/'coordinator',proof['collection'],self.proof,self.roots,
            self.lease,production_worker.run_worker,journal=SharedAdmission(self.root/'shared'),process_resolver=self.resolve,
            clock=lambda:self.now[0],cleanup=production_worker.cleanup_case)
        with coordinator.owner():
            self.assertEqual(coordinator.mode,'dispatch')
            with self.lease(observe_only=True):
                self.assertEqual(self.n.snapshot()['parallel_scheduler'],coordinator.scheduler)

    def test_changed_predecessor_native_pair_rejected_before_ledger_mutation(self):
        before=self.n.state_path.read_bytes()
        changed=json.loads(Path(self.proof['path']).read_bytes());changed['predecessor_native_writer']=self.agent
        self.authorization['parallel_admission']=self.write(Path(self.proof['path']),changed)
        with self.assertRaisesRegex(ValueError,'parallel_source_authorization_changed'):
            amendment_module.BudgetAmendment(self.config,self.authorization,self.period)
        self.assertEqual(self.n.state_path.read_bytes(),before);self.assertEqual(self.posts,[])

    def test_hash_bootstrap_production_wrapper_with_real_gateway_and_bound_cleanup(self):
        request=self.request()
        with self.lease():claim=self.n.claim_runner_stage(0,request,self.worker,scheduler_id=self.scheduler['scheduler_id'])
        self.actor=self.worker
        task=Path(self.config['hosted_rounds']['batch_root'])/'cases'/c.digest(request['case_id'])[:16]/'tasks'/request['task_id']
        task.mkdir(parents=True)
        base=self.write(self.root/'worker-auth.json',self.authorization)
        batch=SimpleNamespace(config=self.config,freeze=dict(simulation=False),sha=self.freeze['sha256'],
            case=lambda cid:dict(rounds=[dict(agent_request=request)]),task_directory=lambda req:task)
        seen={}
        driver=SimpleNamespace(executor=None)
        def load_runtime(config,authorization):
            self.assertEqual(config,self.config)
            self.assertEqual(authorization['parallel_claim'],claim)
            self.assertEqual(authorization['parallel_scheduler'],self.scheduler)
            amendment=amendment_module.BudgetAmendment(config,authorization,self.period)
            self.assertEqual(amendment.effective_gateway,b.ref(Path(gateway.__file__).resolve()))
            authority=self.make(authorization['parallel_claim']);seen['authority']=authority
            driver.executor=SimpleNamespace(authority=authority)
            def perform(req,directory):
                self.assertEqual(req,request);self.assertEqual(directory,task)
                self.assertEqual(driver.executor.process_timeout,1200)
                with authority.session(req):
                    authority.handle_request(dict(model='deepseek-flash',messages=[dict(role='user',content='inert runtime adapter')],max_tokens=16))
                return dict(state='completed',task_id=req['task_id'],binding=c.digest(req),delivery_status='agent_error',
                    actual_Agent_executed=False,model_request_states=[],candidate=None)
            return SimpleNamespace(backend=SimpleNamespace(backend=SimpleNamespace(validate_binding=lambda operation:driver)),perform_agent=perform)
        fixture=ModuleType('_composition_runtime_fixture');fixture.c=c;fixture.b=b
        fixture.rounds=SimpleNamespace(RoundBatch=lambda root:batch,load_runtime=load_runtime)
        with patch.dict(sys.modules,{'_composition_runtime_fixture':fixture}):
            operator=self.root/'sealed-operator.py'
            operator.write_text("import sys\ndef load_bound_runner(path,sha):\n f=sys.modules['_composition_runtime_fixture']\n return None,f.c,f.b,f.rounds,None,None\n")
            review=self.write(self.root/'sealed-review.json',dict(schema='buildbench-runner200-isolation-runtime-source-v2',operator=b.ref(operator)))
            job=dict(simulation=False,allowed_roots=self.roots,batch_root=self.config['hosted_rounds']['batch_root'],task_directory=str(task),
                request=request,claim_ref=claim,scheduler=self.scheduler,options=dict(runtime_review=review,authorization=base))
            config_before=c.digest(self.config);freeze_before=Path(self.freeze['path']).read_bytes();auth_before=Path(base['path']).read_bytes()
            def inert_executor(config,authority,*,simulation):
                self.assertIs(simulation,False)
                return SimpleNamespace(authority=authority,process_timeout=1200)
            with patch.object(process_module,'ParallelHostedExecutor',side_effect=inert_executor):
                result=production_worker.run_worker(job)
            self.assertEqual(result['delivery_status'],'agent_error');self.assertFalse(result['actual_Agent_executed'])
            self.assertEqual(config_before,c.digest(self.config));self.assertEqual(Path(self.freeze['path']).read_bytes(),freeze_before)
            self.assertEqual(Path(base['path']).read_bytes(),auth_before)
            self.assertEqual(self.posts,[1]);self.assertTrue((task/'runner-execution-diagnosis-v1.json').is_file())
            # The cleanup callback touches a real inert local group, never Agent code.
            process=REAL_POPEN(['/bin/sleep','30'],start_new_session=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                identity=process_module.process_identity(process.pid);self.assertIsNotNone(identity)
                folder=task/'workspace/output';folder.mkdir(parents=True)
                b.once(folder/'process-start-v2.json',dict(schema='buildbench-hosted-process-start-v2',task_id=request['task_id'],request_sha256=c.digest(request),agent_total_seconds=1200,agent_zip_sha256=self.agent['sha256'],**identity))
                cleaned=production_worker.cleanup_case(job,self.worker)
                self.assertEqual(cleaned['state'],'closed');process.wait(timeout=3)
            finally:
                if process.poll() is None:process.kill();process.wait(timeout=3)
            operator.write_text('# tampered source must not execute\n')
            with self.assertRaisesRegex(ValueError,'worker_reference_hash_changed'):production_worker._bootstrap(job)

if __name__=='__main__':unittest.main(verbosity=2)
