"""Actual temporary Native accounting + Authority + Gateway, with fake HTTP.

Run with the old-route-authority worktree on PYTHONPATH. Its fixture explicitly
stubs opaque Agent bytes, virtual process identities and authority source pin;
this verifies real native monetary methods/locks, not production source approval.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import importlib.util
import json
import multiprocessing
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tools import old_route_gateway as g
from tools.tests.test_old_route_gateway import Legacy

AVAILABLE=os.name=='posix' and importlib.util.find_spec('tools.old_route_authority') is not None


def _four_worker(f, connection, barrier):
    """Inert fork worker. No Agent command or external transport exists here."""
    try:
        packet=connection.recv();worker=packet['worker'];f.p.live.update(packet['live'])
        f.actor=worker;f.p.actor=worker
        f.a=f.mod.Authority(f.budget,f.group,process_resolver=f.process)
        @contextmanager
        def lease(authority,drain=False):
            with f.lease(worker,drain=drain):yield authority
        def account(key):
            assert f.budget._fd is None
            return f.account()
        obj=g.OldRouteGateway(group_ref=f.group,claim_ref=packet['claim'],stage_request=packet['request'],
            authority_factory=lambda:f.a,lease_factory=lease,legacy_proxy=Legacy,
            credential_provider=lambda:'inert-fixture-key',account_getter=account,
            tariff=lambda:json.loads(Path(f.body['pricing']['path']).read_bytes()),
            remaining_seconds=lambda:1200,storage_root=f.budget.root/('fork-proxy-'+str(worker['pid'])),
            period_id=f.body['period_id'],model=f.body['model'],account_identity_sha256='e'*64,clock=f.p.fixture.clock)
        calls=[]
        def sender(payload,key,timeout):
            assert f.budget._fd is None
            calls.append('POST');barrier.wait(timeout=20)
            from types import SimpleNamespace
            return SimpleNamespace(status=200,headers={},body=g.encoded(dict(id='inert-fork',model='deepseek-flash',
                usage=dict(prompt_tokens=1,completion_tokens=1,total_tokens=2,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1))))
        obj.test_sender=sender
        obj.handle_request(dict(model='deepseek-flash',messages=[{'role':'user','content':'inert'}],max_tokens=10))
        connection.send(dict(ok=True,pid=os.getpid(),POSTs=len(calls)))
    except BaseException as error:
        connection.send(dict(ok=False,type=type(error).__name__,code=str(error)))
    finally:connection.close()


@unittest.skipUnless(AVAILABLE,'Linux temporary Native authority fixture required')
class NativeCombinationTests(unittest.TestCase):
    def setUp(self):
        from tools.tests.test_old_route_authority import Fixture
        self.f=Fixture(self)
        f=self.f
        f.body['gateway_module']=g.file_reference(Path(g.__file__).resolve())
        f.group=f.write('group-real-gateway.json',f.body)
        f.a=f.mod.Authority(f.budget,f.group,process_resolver=f.process)
        worker=dict(f.workers[0],pid=os.getpid())
        f.workers[0]=worker;f.p.live[worker['pid']]=deepcopy(worker)
        f.register();self.request,self.claim=f.claim(0)
        self.posts=[]
        # Existing fee fixtures deliberately use e*64, not a personal credential.
        identity=patch.object(g,'account_identity',lambda key:'e'*64)
        identity.start();self.addCleanup(identity.stop)

    def gateway(self):
        f=self.f
        @contextmanager
        def lease(authority,drain=False):
            with f.lease(f.workers[0],drain=drain):yield authority
        def account(key):
            self.assertIsNone(f.budget._fd,'balance GET must be outside native file lease')
            return f.account()
        obj=g.OldRouteGateway(group_ref=f.group,claim_ref=self.claim,stage_request=self.request,
            authority_factory=lambda:f.a,lease_factory=lease,legacy_proxy=Legacy,
            credential_provider=lambda:'inert-fixture-key',account_getter=account,
            tariff=lambda:json.loads(Path(f.body['pricing']['path']).read_bytes()),
            remaining_seconds=lambda:1200,storage_root=f.budget.root/'proxy',period_id=f.body['period_id'],
            model=f.body['model'],account_identity_sha256='e'*64,clock=f.p.fixture.clock)
        def sender(payload,key,timeout):
            self.assertIsNone(f.budget._fd,'POST must be outside native file lease')
            self.posts.append(payload)
            return dict(id='inert',model='deepseek-flash',usage=dict(prompt_tokens=1,completion_tokens=1,
                total_tokens=2,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1))
        # Preserve the actual Gateway normalization boundary with a fixture response.
        from types import SimpleNamespace
        obj.test_sender=lambda *args:SimpleNamespace(status=200,body=g.encoded(sender(*args)),headers={})
        return obj

    def assert_old_unknowns_unchanged(self):
        f=self.f;state=json.loads(f.budget.state_path.read_bytes())
        for target in f.body['old_unknowns']:
            key=target['intent_id'];self.assertEqual(state['runner_intents'][key],f.before['runner_intents'][key])
        return state

    def test_real_temp_native_success_one_POST_and_original_unknowns_unchanged(self):
        obj=self.gateway();obj.handle_request(dict(model='deepseek-flash',messages=[{'role':'user','content':'inert'}],max_tokens=10))
        state=self.assert_old_unknowns_unchanged()
        rows=[r for r in state['runner_intents'].values() if r.get('old_route_claim')==self.claim]
        self.assertEqual(len(self.posts),1);self.assertEqual(len(rows),1);self.assertEqual(rows[0]['status'],'settled')

    def test_real_temp_native_STOP_during_POST_settles_once(self):
        obj=self.gateway();sender=obj.test_sender
        def stop(*args):
            (self.f.budget.root/'STOP').write_text('fixture STOP only')
            return sender(*args)
        obj.test_sender=stop
        obj.handle_request(dict(model='deepseek-flash',messages=[{'role':'user','content':'inert'}],max_tokens=10))
        state=self.assert_old_unknowns_unchanged()
        rows=[r for r in state['runner_intents'].values() if r.get('old_route_claim')==self.claim]
        self.assertEqual(len(self.posts),1);self.assertEqual(rows[0]['status'],'settled')

    def test_real_temp_native_transport_error_preserves_fullhold(self):
        obj=self.gateway()
        def fail(*args):self.posts.append('entered');raise OSError('inert HTTP failure')
        obj.test_sender=fail
        with self.assertRaises(g.OldRouteUncertain):
            obj.handle_request(dict(model='deepseek-flash',messages=[{'role':'user','content':'inert'}],max_tokens=10))
        state=self.assert_old_unknowns_unchanged()
        rows=[r for r in state['runner_intents'].values() if r.get('old_route_claim')==self.claim]
        self.assertEqual(len(self.posts),1);self.assertEqual(rows[0]['status'],'unknown')
        self.assertEqual(rows[0]['reserve_cny'],'2.225152')

    def test_response_completed_in_600s_not_invalidated_by_later_settlement_lock(self):
        f=self.f;obj=self.gateway();base=f.p.fixture.clock();now=[base]
        obj._clock=lambda:now[0]
        obj._remaining_seconds=lambda:1200-(now[0]-base).total_seconds()
        sender=obj.test_sender
        def slow_response(*args):
            now[0]=base+timedelta(seconds=599)
            return sender(*args)
        obj.test_sender=slow_response;write=obj._write
        def after_receipt(path,value):
            write(path,value)
            if path.name=='response-receipt.json':now[0]+=timedelta(seconds=2)
        obj._write=after_receipt
        with patch.object(f.a,'clock',lambda:now[0]),patch.object(f.budget,'clock',lambda:now[0]):
            obj.handle_request(dict(model='deepseek-flash',messages=[{'role':'user','content':'inert'}],max_tokens=10))
        state=self.assert_old_unknowns_unchanged()
        rows=[r for r in state['runner_intents'].values() if r.get('old_route_claim')==self.claim]
        self.assertEqual(rows[0]['status'],'settled')


@unittest.skipUnless(AVAILABLE and 'fork' in multiprocessing.get_all_start_methods(),'Linux fork with temporary Native fixture required')
class FourProcessNativeCombination(unittest.TestCase):
    def test_four_inert_processes_overlap_HTTP_with_one_native_authority(self):
        from tools.tests.test_old_route_authority import Fixture
        f=Fixture(self)
        f.body['gateway_module']=g.file_reference(Path(g.__file__).resolve())
        f.group=f.write('group-four-real-gateway.json',f.body)
        f.a=f.mod.Authority(f.budget,f.group,process_resolver=f.process)
        f.register()
        context=multiprocessing.get_context('fork');barrier=context.Barrier(4);children=[]
        with patch.object(g,'account_identity',lambda key:'e'*64):
            try:
                for i in range(4):
                    parent,child=context.Pipe()
                    process=context.Process(target=_four_worker,args=(f,child,barrier));process.start();child.close()
                    words=Path('/proc',str(process.pid),'stat').read_text().rsplit(')',1)[1].split()
                    worker=dict(pid=process.pid,proc_start_ticks=int(words[19]),boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())
                    f.workers[i]=worker;f.p.live[worker['pid']]=deepcopy(worker)
                    children.append((process,parent,worker))
                for i,(process,connection,worker) in enumerate(children):
                    request,claim=f.claim(i)
                    connection.send(dict(worker=worker,live=f.p.live,request=request,claim=claim))
                results=[]
                for process,connection,worker in children:
                    self.assertTrue(connection.poll(45),'inert fork did not finish')
                    results.append(connection.recv());process.join(5)
                    self.assertEqual(process.exitcode,0)
                self.assertTrue(all(r['ok'] for r in results),results)
                self.assertEqual(sum(r['POSTs'] for r in results),4)
                self.assertEqual(len({r['pid'] for r in results}),4)
                state=json.loads(f.budget.state_path.read_bytes())
                current=[r for r in state['runner_intents'].values() if r.get('old_route_group')==f.group]
                self.assertEqual(len(current),4);self.assertTrue(all(r['status']=='settled' for r in current))
                for target in f.body['old_unknowns']:
                    key=target['intent_id'];self.assertEqual(state['runner_intents'][key],f.before['runner_intents'][key])
            finally:
                for process,connection,worker in children:
                    if process.is_alive():process.terminate();process.join(3)
                    connection.close()


if __name__=='__main__':unittest.main()
