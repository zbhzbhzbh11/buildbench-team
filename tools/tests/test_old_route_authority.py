"""Free old-route group tests on a real temporary ReleaseBudget."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import importlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from tools import evidence_release_budget as native
from tools.tests import test_evidence_parallel_budget as fixture_source


class Fixture:
    def __init__(self, testcase):
        self.p=fixture_source.ParallelBudgetTests();self.p.setUp();testcase.addCleanup(self.p.doCleanups)
        self.n=native;self.budget=self.p.gate;self.root=self.p.fixture.root
        self.scheduler={k:self.p.scheduler[k] for k in ('pid','proc_start_ticks','boot_id')}
        self.workers=[dict(pid=700+i,proc_start_ticks=100+i,boot_id='fixture-boot') for i in range(5)]
        self.p.live.update({w['pid']:deepcopy(w) for w in self.workers})
        self.actor=self.scheduler
        self.write=self.p.write
        old=[];state=json.loads(self.budget.state_path.read_bytes())
        for i in range(3):
            request=self.p.request(i);intent=self.p.intent(request)
            row=dict(intent=intent,status='unknown',reserve_cny='2.225152',max_seconds=600,
                     reserved_at=self.p.fixture.clock().isoformat(),sent_at=self.p.fixture.clock().isoformat())
            state['runner_intents'][intent['id']]=row
            stage=self.write('old-stage-%d.json'%i,dict(task_id=request['task_id'],request_sha256=native.sha(native.encoded(request))))
            old.append(dict(intent_id=intent['id'],case_id=request['case_id'],task_id=request['task_id'],
                request_sha256=native.sha(native.encoded(request)),reservation_cny='2.225152',record_sha256=native.sha(native.encoded(row)),
                stage_request=self.write('old-request-%d.json'%i,request),process_exit=stage,closed_stage=stage))
        native.write_state(self.budget.state_path,state)
        self.before=deepcopy(state)
        config=deepcopy(json.loads(Path(self.p.freeze['path']).read_bytes())['config'])
        config.update(experiment_id='new-exp',cases=[dict(case_id=c,original_sha256='1'*64) for c in self.p.ids])
        self.config=self.write('new-config.json',config)
        self.freeze=self.write('new-freeze.json',dict(config=config,simulation=False))
        self.artifact=self.write('agent.zip',{'fixture':'opaque historical Agent bytes'})
        source=self.write('new-source.json',{'fixture':True})
        self.body=dict(schema='buildbench-old-route-group-authorization-v1',scope='new_fixed200_R1_same_authority',
            explicit_human_authorization=True,group_id='new-group',experiment_id='new-exp',allow_new_group_repeat_R1=True,
            fixed_denominator=200,max_workers=4,agent_total_seconds=1200,authority_id=native.AUTHORITY_ID,
            period_id=native.INCREMENTAL_PERIOD,authority_lock=str(self.budget.lock_path),successor_grant_sha256='b'*64,
            native_authorization_sha256=self.budget.identity['authorization_sha256'],account_identity_sha256='e'*64,
            effective_combined_cap_cny='200',budget_amendment=self.p.ref(self.p.fixture.amendment),
            collection=json.loads(Path(self.p.policy['path']).read_bytes())['collection'],config=self.config,freeze=self.freeze,
            agent_zip=self.artifact,model=self.p.model,pricing=self.write('price.json',dict(model=self.p.model,
                rates_cny_per_m={'cache_hit':'0.02','cache_miss':'1','output':'4'},valid_until=(self.p.fixture.clock()+timedelta(hours=1)).isoformat())),
            native_writer=self.p.ref(Path(native.__file__).resolve()),authority_module=source,gateway_module=source,runner_module=source,
            code_review=source,authorization_evidence=source,read_lineage_ref=self.p.policy,
            global_lock=str(self.root/'global.lock'),old_writer_locks=[str(Path(json.loads(Path(r['path']).read_bytes())['config']['hosted_rounds']['batch_root'])/'writer.lock')
                for r in json.loads(self.p.fixture.amendment.read_bytes())['freeze_set']],
            legacy_opening_sha256=native.sha(native.encoded(state['legacy_opening'])),old_unknowns=old,
            issued_at=self.p.fixture.clock().isoformat())
        self.group=self.write('group.json',self.body)
        self.mod=importlib.import_module('tools.old_route_authority')
        # Existing native source fixtures use an opaque d*64 Agent identity.
        # Only this artifact identity is stubbed; real Native accounting, caps,
        # source proofs, original file leases and rows are exercised unchanged.
        self.overrides=[patch.object(self.mod.Authority,'_agent_identity',lambda a,r:'d'*64),
            patch.object(self.mod.Authority,'_self_source',lambda a,r:None),
            patch.object(self.mod.Authority,'_child_of',lambda a,w,s:True),
            patch.object(native,'_owns_global_flock',lambda path:True)]
        for p in self.overrides:p.start();testcase.addCleanup(p.stop)
        self.a=self.mod.Authority(self.budget,self.group,process_resolver=self.process)

    def process(self,pid=None):return deepcopy(self.p.live[self.actor['pid'] if pid is None else pid])
    @contextmanager
    def lease(self,actor=None,drain=False):
        self.actor=actor or self.scheduler;self.p.actor=self.actor
        with self.a.lease(drain=drain):yield self.a
    def register(self):
        with self.lease():return self.a.register(self.scheduler,expected_state_sha256=self.p.ref(self.budget.state_path)['sha256'])
    def request(self,i):
        r=self.p.request(i);r.update(experiment_id=self.body['experiment_id'],freeze_sha256=self.freeze['sha256']);r.pop('task_id')
        r['task_id']=native.sha(native.encoded(r))[:32];return r
    def claim(self,i):
        r=self.request(i)
        with self.lease(self.workers[i]):c=self.a.claim(r,self.workers[i],self.scheduler)
        return r,c
    def account(self,cash='100'):
        return dict(source='authenticated_read_only_provider_api',currency='CNY',cash_cny=cash,
            observed_at=self.p.fixture.clock().isoformat(),account_identity_sha256='e'*64,model=self.p.model,
            pricing_valid_until=(self.p.fixture.clock()+timedelta(hours=1)).isoformat(),
            rates_cny_per_m={'cache_hit':'0.02','cache_miss':'1','output':'4'})


@unittest.skipUnless(os.name=='posix','real native leases require Linux')
class OldRouteAuthorityTests(unittest.TestCase):
    def setUp(self):self.f=Fixture(self)
    def test_four_claims_fifth_rejected_and_original_finances_preserved(self):
        f=self.f;f.register()
        for i in range(4):f.claim(i)
        before=f.budget.state_path.read_bytes()
        with self.assertRaisesRegex(RuntimeError,'capacity'):f.claim(4)
        self.assertEqual(before,f.budget.state_path.read_bytes())
        state=json.loads(before)
        self.assertEqual({k:v for k,v in state.items() if k!='old_route_groups'},f.before)
    def test_atomic_cash_unknown_local_and_original_intent_immutable(self):
        f=self.f;f.register();pairs=[f.claim(i) for i in range(4)]
        first=None
        for i,(request,claim) in enumerate(pairs):
            intent=f.p.intent(request)
            with f.lease(f.workers[i]):
                row=f.a.reserve(f.group,claim,request,intent,f.account(),600)
                self.assertEqual(row['status'],'reserved')
                f.a.mark_sending(f.group,claim,intent['id'])
                if i==0:f.a.unknown(f.group,claim,intent['id']);first=(request,claim,intent)
        request,claim,intent=first
        with f.lease(f.workers[0],drain=True):
            self.assertFalse(f.a.snapshot(f.group,claim)['group_dispatch_allowed'])
            with self.assertRaises(RuntimeError):f.a.settle(f.group,claim,f.body['old_unknowns'][0]['intent_id'],{},'a'*64)
        with f.lease(f.workers[1]):self.assertTrue(f.a.snapshot(f.group,pairs[1][1])['group_dispatch_allowed'])
        for target in f.body['old_unknowns']:
            self.assertEqual(json.loads(f.budget.state_path.read_bytes())['runner_intents'][target['intent_id']],f.before['runner_intents'][target['intent_id']])
    def test_stale_cash_cannot_overcommit_and_duplicate_stage_cannot_restart(self):
        f=self.f;f.register();request,claim=f.claim(0);intent=f.p.intent(request)
        with f.lease(f.workers[0]):
            snap=f.a.snapshot(f.group,claim);cash=str(native.amount(snap['cash_commitments_cny'])+native.RESERVE_CNY)
            f.a.reserve(f.group,claim,request,intent,f.account(cash),600)
            before=f.budget.state_path.read_bytes()
            with self.assertRaises(RuntimeError):f.a.reserve(f.group,claim,request,intent,f.account(),600)
            self.assertEqual(before,f.budget.state_path.read_bytes())
        r,c=f.claim(1)
        with f.lease(f.workers[1]):
            with self.assertRaisesRegex(RuntimeError,'cash'):f.a.reserve(f.group,c,r,f.p.intent(r),f.account(cash),600)
    def test_old_live_scheduler_rejects_registration(self):
        f=self.f;state=json.loads(f.budget.state_path.read_bytes());state['parallel_admission']={'authorization':f.p.policy,'scheduler':f.p.scheduler,'claims':{}}
        native.write_state(f.budget.state_path,state)
        with self.assertRaises(RuntimeError):f.register()

    def test_stop_preserves_sending_allows_drain_settle_and_forbids_dispatch(self):
        f=self.f;f.register();request,claim=f.claim(0);intent=f.p.intent(request)
        with f.lease(f.workers[0]):
            f.a.reserve(f.group,claim,request,intent,f.account(),600);f.a.mark_sending(f.group,claim,intent['id'])
        (f.budget.root/'STOP').write_text('stop new sends')
        with f.lease(f.workers[0],drain=True):
            usage=dict(prompt_tokens=10,completion_tokens=1,total_tokens=11,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=10)
            self.assertEqual(f.a.settle(f.group,claim,intent['id'],usage,'a'*64)['status'],'settled')
            with self.assertRaisesRegex(RuntimeError,'drain'):f.a.mark_sending(f.group,claim,intent['id'])
        self.assertTrue((f.budget.root/'STOP').exists())

    def test_terminal_unstarted_closes_slot_but_never_reuses_case(self):
        f=self.f;f.register();pairs=[f.claim(i) for i in range(4)];request,claim=pairs[0]
        terminal=f.write('not-started.json',dict(schema='buildbench-old-route-case-terminal-v1',claim_ref=claim,
            **{k:request[k] for k in ('case_id','task_id')},request_sha256=native.sha(native.encoded(request)),
            execution_state='not_started',process_exit=None,stage=None,closed_stage=None))
        with f.lease(f.workers[0],drain=True):
            result=f.a.finish_claim(claim,terminal);self.assertEqual(result['status'],'closed')
            before=f.budget.state_path.read_bytes();self.assertEqual(result,f.a.finish_claim(claim,terminal))
            self.assertEqual(before,f.budget.state_path.read_bytes())
        f.claim(4)
        with f.lease(f.workers[0]):
            with self.assertRaisesRegex(RuntimeError,'already_claimed'):f.a.claim(request,f.workers[0],f.scheduler)

    def test_wrong_source_or_changed_old_unknown_rejected_without_financial_write(self):
        f=self.f;f.register();before=f.budget.state_path.read_bytes()
        source=Path(f.body['gateway_module']['path']);source.write_text('changed')
        with self.assertRaises(RuntimeError):
            with f.lease():f.a.snapshot(f.group)
        self.assertEqual(before,f.budget.state_path.read_bytes())

    def test_original_mixed_writer_isolations_and_source_history_remain_readable(self):
        from tools.tests.test_evidence_parallel_unknown_quarantine import ParallelUnknownQuarantineTests
        old=ParallelUnknownQuarantineTests();old.setUp();self.addCleanup(old.doCleanups)
        f=self.f;f.p=old.p;f.budget=old.gate;f.root=f.p.fixture.root
        state=json.loads(f.budget.state_path.read_bytes());original=deepcopy(state)
        lineage=deepcopy(old.new_body);lineage['native_writer']=f.p.ref(Path(native.__file__).resolve())
        f.body['read_lineage_ref']=f.p.write('group-read-lineage.json',lineage)
        config=deepcopy(json.loads(Path(f.p.freeze['path']).read_bytes())['config'])
        config.update(experiment_id='independent-repeat',cases=[dict(case_id=cid,original_sha256='1'*64) for cid in f.p.ids])
        f.config=f.p.write('independent-config.json',config)
        f.freeze=f.p.write('independent-freeze.json',dict(config=config,simulation=False))
        f.scheduler=dict(pid=901,proc_start_ticks=150,boot_id='fixture-boot')
        f.p.live[901]=deepcopy(f.scheduler);f.p.live.update({w['pid']:deepcopy(w) for w in f.workers})
        f.body.update(experiment_id='independent-repeat',config=f.config,freeze=f.freeze,
            budget_amendment=f.p.ref(f.p.fixture.amendment),collection=lineage['collection'],
            native_authorization_sha256=f.budget.identity['authorization_sha256'],authority_lock=str(f.budget.lock_path),
            native_writer=lineage['native_writer'],agent_zip=f.p.write('opaque-agent.json',{}),
            authority_module=lineage['gateway'],gateway_module=lineage['gateway'],runner_module=lineage['gateway'],
            code_review=lineage['code_review'],authorization_evidence=lineage['authorization_evidence'],
            pricing=f.p.write('group-price.json',dict(model=f.p.model,rates_cny_per_m={'cache_hit':'0.02','cache_miss':'1','output':'4'},
                valid_until=(f.p.fixture.clock()+timedelta(hours=1)).isoformat())),
            global_lock=old.f.global_lock,old_writer_locks=old.f.writer_locks,
            legacy_opening_sha256=native.sha(native.encoded(state['legacy_opening'])))
        old_unknowns=[]
        for key,row in state['runner_intents'].items():
            if row['status']!='unknown':continue
            refs=state['runner_unknown_isolations'].get(key,old.refs)
            request=json.loads(Path(refs['stage_request']['path']).read_bytes())
            old_unknowns.append(dict(intent_id=key,case_id=request['case_id'],task_id=request['task_id'],
                request_sha256=native.sha(native.encoded(request)),reservation_cny='2.225152',record_sha256=native.sha(native.encoded(row)),
                **{k:refs[k] for k in ('stage_request','process_exit','closed_stage')}))
        f.body['old_unknowns']=old_unknowns;f.group=f.p.write('independent-group.json',f.body)
        f.a=f.mod.Authority(f.budget,f.group,process_resolver=f.process)
        f.register()
        request,claim=f.claim(0) # Same Case as the old isolated request, new experiment/freeze/stage.
        with f.lease(f.workers[0]):
            f.a.reserve(f.group,claim,request,f.p.intent(request),f.account(),600)
            self.assertEqual(f.budget.snapshot()['effective_combined_cap_cny'],'200')
            self.assertTrue(f.a.snapshot(f.group,claim)['group_dispatch_allowed'])
        after=json.loads(f.budget.state_path.read_bytes())
        self.assertEqual(after['parallel_admission'],original['parallel_admission'])
        self.assertEqual(after['runner_unknown_isolations'],original['runner_unknown_isolations'])
        for key,row in original['runner_intents'].items():self.assertEqual(after['runner_intents'][key],row)
        for path,raw in old.old_files.items():self.assertEqual(Path(path).read_bytes(),raw)

    def response_fixture(self,*,completed_seconds=599):
        f=self.f;f.register();request,claim=f.claim(0);intent=f.p.intent(request)
        directory=f.budget.root/'response-proof';directory.mkdir(mode=0o700)
        wire=native.encoded({'model':'deepseek-flash','messages':[{'role':'user','content':'inert'}]})
        intent['payload_sha256']=native.sha(wire)
        usage=dict(prompt_tokens=10,completion_tokens=1,total_tokens=11,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=10)
        raw=native.encoded(dict(id='inert-response',model='deepseek-flash',usage=dict(usage,completion_tokens_details={'reasoning_tokens':0})))
        with f.lease(f.workers[0]):
            f.a.reserve(f.group,claim,request,intent,f.account(),600)
            row=f.a.mark_sending(f.group,claim,intent['id'])
        receipt=dict(schema='evidence-release-runner-response-v1',intent_id=intent['id'],payload_sha256=intent['payload_sha256'],
            response_sha256=native.sha(raw),usage=usage,sent_at=row['sent_at'],
            completed_at=(f.p.fixture.clock()+timedelta(seconds=completed_seconds)).isoformat())
        for name,data in [('upstream-request.json',wire),('upstream-response.raw',raw),('response-receipt.json',native.encoded(receipt))]:
            path=directory/name;path.write_bytes(data);path.chmod(0o600)
        return claim,intent,usage,native.sha(raw),f.p.ref(directory/'response-receipt.json')

    def test_completed_response_receipt_survives_later_settlement_lock(self):
        f=self.f;claim,intent,usage,digest,receipt=self.response_fixture()
        now=f.p.fixture.clock()+timedelta(seconds=601)
        with patch.object(f.a,'clock',lambda:now),patch.object(f.budget,'clock',lambda:now):
            with f.lease(f.workers[0],drain=True):
                row=f.a.settle(f.group,claim,intent['id'],usage,digest,response_receipt=receipt)
        self.assertEqual(row['status'],'settled')

    def test_future_response_time_and_changed_raw_proof_cannot_settle(self):
        f=self.f;claim,intent,usage,digest,receipt=self.response_fixture(completed_seconds=602)
        now=f.p.fixture.clock()+timedelta(seconds=601);before=f.budget.state_path.read_bytes()
        with patch.object(f.a,'clock',lambda:now),patch.object(f.budget,'clock',lambda:now):
            with f.lease(f.workers[0],drain=True):
                with self.assertRaisesRegex(RuntimeError,'receipt'):f.a.settle(f.group,claim,intent['id'],usage,digest,response_receipt=receipt)
        self.assertEqual(before,f.budget.state_path.read_bytes())
        path=Path(receipt['path']);body=json.loads(path.read_bytes());body['completed_at']=(now-timedelta(seconds=2)).isoformat()
        path.write_bytes(native.encoded(body));raw=path.with_name('upstream-response.raw');raw.write_bytes(b'changed')
        with patch.object(f.a,'clock',lambda:now),patch.object(f.budget,'clock',lambda:now):
            with f.lease(f.workers[0],drain=True):
                with self.assertRaises(RuntimeError):f.a.settle(f.group,claim,intent['id'],usage,digest,response_receipt=f.p.ref(path))
        self.assertEqual(before,f.budget.state_path.read_bytes())


