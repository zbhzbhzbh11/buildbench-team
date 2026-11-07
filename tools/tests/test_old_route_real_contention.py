"""Four real fork processes and /tmp Native locks; no network or Agent.

Reuse the existing fixture's explicit opaque-Agent/source-pin/process resolver
substitutions. Real PIDs/start ticks, file flock, financial validation, durable
Native writes, Gateway and receipt settlement remain real. No delay injection.
"""
from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal
import fcntl
import json
import multiprocessing
import os
from pathlib import Path
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import old_route_gateway as gateway
from tools.tests.test_old_route_authority import Fixture
from tools.tests.test_old_route_gateway import Legacy

USAGE=dict(prompt_tokens=1,completion_tokens=1,total_tokens=2,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1)


def _worker(f,connection,barrier,mode):
    try:
        packet=connection.recv();worker=packet['worker'];f.p.live.update(packet['live'])
        f.actor=worker;f.p.actor=worker;f.a=f.mod.Authority(f.budget,f.group,process_resolver=f.process)
        request,claim=packet['request'],packet['claim'];intent=f.p.intent(request)
        started=time.monotonic();result=dict(pid=os.getpid(),admitted=False,posts=0,lock_probe=False)
        if mode=='http':
            @contextmanager
            def lease(authority,drain=False):
                with f.lease(worker,drain=drain):yield authority
            def account(key):
                assert f.budget._fd is None,'GET inside Native lease'
                return f.account()
            obj=gateway.OldRouteGateway(group_ref=f.group,claim_ref=claim,stage_request=request,
                authority_factory=lambda:f.a,lease_factory=lease,legacy_proxy=Legacy,
                credential_provider=lambda:'inert-fixture-key',account_getter=account,
                tariff=lambda:json.loads(Path(f.body['pricing']['path']).read_bytes()),remaining_seconds=lambda:1200,
                storage_root=f.budget.root/('http-'+str(worker['pid'])),period_id=f.body['period_id'],
                model=f.body['model'],account_identity_sha256='e'*64,clock=f.p.fixture.clock)
            def send(payload,key,timeout):
                assert f.budget._fd is None,'POST inside Native lease'
                result['posts']+=1;barrier.wait(timeout=30)
                if packet['ordinal']==0:
                    # All four are inside fake transport. An independent fd must
                    # acquire the very same Native lock before any response ends.
                    fd=os.open(f.budget.lock_path,os.O_RDWR)
                    try:
                        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);result['lock_probe']=True
                    finally:os.close(fd)
                barrier.wait(timeout=30)
                return SimpleNamespace(status=200,headers={},body=gateway.encoded(dict(id='inert-http',model='deepseek-flash',usage=USAGE)))
            obj.test_sender=send
            obj.handle_request(dict(model='deepseek-flash',messages=[dict(role='user',content='inert')],max_tokens=10))
            result['admitted']=True
        else:
            barrier.wait(timeout=30)
            entered=None
            try:
                with f.lease(worker):
                    entered=time.monotonic();history=f.a.request_history(f.group,claim,request)
                    assert history=={}
                    with patch.object(f.a,'_facts',wraps=f.a._facts) as audits:
                        row=f.a.prepare_send(f.group,claim,request,intent,f.account(packet['cash']),600)
                        result['full_audits']=audits.call_count
                    assert row['status']=='sending'
                    result['admitted']=True
                # Body time after __enter__ validation, not total kernel flock
                # lifetime. wait_seconds includes the initial four-way barrier
                # and verified entry, not just time blocked in flock.
                result['hold_seconds']=time.monotonic()-entered
            except RuntimeError as error:
                result['blocked_code']=getattr(error,'code',str(error))
            result['wait_seconds']=(entered or time.monotonic())-started
            # Do not free any successful hold before all four compete against
            # the identical stale cash/cap observation.
            barrier.wait(timeout=30)
            if result['admitted']:
                with f.lease(worker,drain=True):
                    f.a.settle(f.group,claim,intent['id'],USAGE,'a'*64)
        result.update(ok=True,wall_seconds=time.monotonic()-started)
        connection.send(result)
    except BaseException as error:
        connection.send(dict(ok=False,pid=os.getpid(),type=type(error).__name__,code=str(error)))
    finally:connection.close()


@unittest.skipUnless(os.name=='posix' and 'fork' in multiprocessing.get_all_start_methods(),'Linux fork/flock required')
class RealContentionTests(unittest.TestCase):
    def fixture(self,history=0,cap_slots=None):
        f=Fixture(self)
        self.assertTrue(f.budget.root.is_relative_to(Path('/tmp')),'fixture must never touch production authority')
        f.body['gateway_module']=gateway.file_reference(Path(gateway.__file__).resolve())
        f.group=f.write('real-contention-group.json',f.body)
        f.a=f.mod.Authority(f.budget,f.group,process_resolver=f.process)
        state=json.loads(f.budget.state_path.read_bytes())
        zero={key:0 for key in USAGE}
        for i in range(history):
            key=f.n.sha(('inert-history-'+str(i)).encode())
            state['runner_intents'][key]=dict(status='settled',reserve_cny='2.225152',actual_cny='0',usage=zero,
                response_sha256='a'*64,fixture_metadata='x'*600)
        if cap_slots is not None:
            with f.lease():fees,_,_=f.a._facts(state,f.body)
            available=f.n.amount(fees['combined_remaining_cny']);maximum=dict(prompt_tokens=1048576,
                completion_tokens=16000,total_tokens=1064576,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1048576)
            charge=f.n._charge(maximum,'off_peak');target=f.n.RESERVE_CNY*Decimal('1.5')
            for i in range(int((available-target)//charge)):
                key=f.n.sha(('inert-cap-history-'+str(i)).encode())
                state['runner_intents'][key]=dict(status='settled',reserve_cny='2.225152',actual_cny=f.n.money(charge),
                    usage=maximum,response_sha256='b'*64)
        f.n.write_state(f.budget.state_path,state)
        f.register();return f

    def run_four(self,f,mode='admit',cash='100'):
        ctx=multiprocessing.get_context('fork');barrier=ctx.Barrier(4);children=[]
        with patch.object(gateway,'account_identity',lambda key:'e'*64):
            try:
                for i in range(4):
                    parent,child=ctx.Pipe();process=ctx.Process(target=_worker,args=(f,child,barrier,mode))
                    process.start();child.close()
                    words=Path('/proc',str(process.pid),'stat').read_text().rsplit(')',1)[1].split()
                    worker=dict(pid=process.pid,proc_start_ticks=int(words[19]),boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())
                    f.workers[i]=worker;f.p.live[worker['pid']]=deepcopy(worker);children.append((process,parent,worker))
                for i,(process,connection,worker) in enumerate(children):
                    request,claim=f.claim(i)
                    connection.send(dict(worker=worker,live=f.p.live,request=request,claim=claim,cash=cash,ordinal=i))
                results=[]
                for process,connection,worker in children:
                    self.assertTrue(connection.poll(60),'temporary worker did not complete')
                    results.append(connection.recv());process.join(5);self.assertEqual(process.exitcode,0)
                self.assertTrue(all(row['ok'] for row in results),results)
                self.assertEqual(len({row['pid'] for row in results}),4)
                state=json.loads(f.budget.state_path.read_bytes())
                for target in f.body['old_unknowns']:
                    key=target['intent_id'];self.assertEqual(state['runner_intents'][key],f.before['runner_intents'][key])
                print('CONTENTION_PROFILE '+json.dumps(dict(mode=mode,authority_bytes=f.budget.state_path.stat().st_size,
                    total_rows=len(state['runner_intents']),workers=results),sort_keys=True),flush=True)
                return results,state
            finally:
                # Only test-created inert children, never any production PID.
                for process,connection,worker in children:
                    if process.is_alive():process.terminate();process.join(3)
                    connection.close()

    def test_four_process_compact_admission_with3000_valid_settled_history_rows(self):
        f=self.fixture(history=3000);results,state=self.run_four(f)
        self.assertEqual(sum(row['admitted'] for row in results),4)
        self.assertTrue(all(row['full_audits']==1 for row in results))
        rows=[row for row in state['runner_intents'].values() if row.get('old_route_group')==f.group]
        self.assertEqual(len(rows),4);self.assertTrue(all(row['status']=='settled' for row in rows))

    def test_four_process_stale_cash_only_two_reservations_fit(self):
        f=self.fixture()
        with f.lease():snapshot=f.a.snapshot()
        cash=f.n.amount(snapshot['cash_commitments_cny'])+f.n.RESERVE_CNY*2
        results,state=self.run_four(f,cash=str(cash))
        self.assertEqual(sum(row['admitted'] for row in results),2)
        self.assertEqual([row.get('blocked_code') for row in results if not row['admitted']],['old_route_cash_reservations_wait']*2)

    def test_four_process_same200_cap_only_one_reservation_fits(self):
        f=self.fixture(cap_slots=1)
        with f.lease():snapshot=f.a.snapshot()
        remaining=f.n.amount(snapshot['combined_remaining_cny'])
        self.assertGreaterEqual(remaining,f.n.RESERVE_CNY);self.assertLess(remaining,f.n.RESERVE_CNY*2)
        results,state=self.run_four(f,cash='1000')
        self.assertEqual(sum(row['admitted'] for row in results),1)
        self.assertTrue(all(row.get('blocked_code')=='old_route_shared_cap_exhausted' for row in results if not row['admitted']))
        with f.lease():self.assertLessEqual(f.n.amount(f.a.snapshot()['fees']['total_current_period_obligations_cny']),Decimal(200))

    def test_four_http_callbacks_overlap_and_independent_native_flock_is_free(self):
        f=self.fixture();results,state=self.run_four(f,mode='http')
        self.assertEqual(sum(row['posts'] for row in results),4)
        self.assertEqual(sum(row['lock_probe'] for row in results),1)
        self.assertTrue(all(row['admitted'] for row in results))

    def test_duplicate_prepare_and_settle_never_repeat_financial_write(self):
        f=self.fixture();request,claim=f.claim(0);intent=f.p.intent(request)
        with f.lease(f.workers[0]):f.a.prepare_send(f.group,claim,request,intent,f.account(),600)
        with f.lease(f.workers[0],drain=True):f.a.settle(f.group,claim,intent['id'],USAGE,'a'*64)
        before=f.budget.state_path.read_bytes()
        for action in ('prepare','settle'):
            with self.subTest(action=action):
                with f.lease(f.workers[0],drain=action=='settle'):
                    with self.assertRaises(RuntimeError):
                        if action=='prepare':f.a.prepare_send(f.group,claim,request,intent,f.account(),600)
                        else:f.a.settle(f.group,claim,intent['id'],USAGE,'a'*64)
                self.assertEqual(f.budget.state_path.read_bytes(),before)


if __name__=='__main__':unittest.main()
