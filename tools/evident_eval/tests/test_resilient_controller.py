"""Enter-only controller waits: temporary files, inert IPC/native, no Agent or network."""
from contextlib import contextmanager, ExitStack, nullcontext
from datetime import datetime, timedelta, timezone
import ast
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace,ModuleType
import unittest
from unittest.mock import patch

from tools.evident_eval import resilient_controller as m, central_coordinator as central
from tools.evident_eval import case_batch as b,case_catalog as c
from tools.evident_eval.vm_authority import host_lock


class NativeBusy(RuntimeError):pass
class OtherBusySubclass(NativeBusy):pass
BUSY='budget lease held by another writer'
ReleaseBudgetBlocked=NativeBusy


class FixtureBudget:
    def __init__(self,root):self.root=root


class Pipe:
    def __init__(self,message=None):self.message=message;self.receives=0;self.sent=[];self.closed=False
    def poll(self):return self.message is not None
    def recv(self):
        if self.message is None:raise AssertionError('IPC replay')
        self.receives+=1;message=self.message;self.message=None;return message
    def send(self,value):self.sent.append(value)
    def close(self):self.closed=True


class ResilientControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.directory=self.root/'wait';self.sleep=[]
        for name in ('socket.create_connection','subprocess.Popen'):
            guard=patch(name,side_effect=AssertionError('no model/process/network'));guard.start();self.addCleanup(guard.stop)
    def test_failed_entrances_retry_but_yield_body_and_exit_only_once(self):
        events=[];handle=object();clock=[0.0]
        class Lease:
            def __enter__(inner):
                events.append('enter')
                if events.count('enter')<4:raise NativeBusy(BUSY)
                return handle
            def __exit__(inner,*args):
                self.assertEqual(c.read(self.directory/'active.json')['state'],'waiting')
                events.append('exit')
        def sleep(seconds):self.sleep.append(seconds);clock[0]+=seconds
        enter=m.keep_controller_alive(lambda **kwargs:Lease(),self.directory,NativeBusy,binding={'fixture':'same-owner'},sleep=sleep,monotonic=lambda:clock[0])
        with enter(reconcile=True) as acquired:self.assertIs(acquired,handle);events.append('body')
        self.assertEqual(events,['enter','enter','enter','enter','body','exit']);self.assertEqual(self.sleep,[.5]*3)
        self.assertEqual(len(list((self.directory/'events').glob('*.json'))),3)
        self.assertEqual(c.read(self.directory/'active.json')['state'],'metadata_window_finished')
    def test_body_busy_propagates_without_retry_or_duplicate_body(self):
        calls=[];failure=NativeBusy(BUSY)
        @contextmanager
        def transaction():
            calls.append('enter')
            try:yield object()
            finally:calls.append('exit')
        enter=m.keep_controller_alive(transaction,self.directory,NativeBusy,sleep=lambda seconds:self.fail('body retry'))
        with self.assertRaises(NativeBusy) as caught:
            with enter():calls.append('body');raise failure
        self.assertIs(caught.exception,failure);self.assertEqual(calls,['enter','body','exit'])
        self.assertFalse(self.directory.exists())
    def test_nonbusy_native_error_and_foreign_same_text_propagate_once(self):
        for failure in (NativeBusy('shared budget STOP is present'),NativeBusy('parallel process ownership changed'),ValueError(BUSY),OtherBusySubclass(BUSY)):
            with self.subTest(failure=repr(failure)):
                calls=[]
                @contextmanager
                def transaction():
                    calls.append('enter');raise failure
                    yield
                enter=m.keep_controller_alive(transaction,self.directory,NativeBusy,sleep=lambda seconds:self.fail('nonbusy retry'))
                with self.assertRaises(type(failure)) as caught:
                    with enter():self.fail('body entered')
                self.assertIs(caught.exception,failure);self.assertEqual(calls,['enter'])
        self.assertFalse(self.directory.exists())
    def test_actual_collect_waits_inside_last_snapshot_without_replaying_ipc_receipt_or_close(self):
        batch_root=self.root/'batch';b.once(batch_root/'freeze.json',{'simulation':True})
        request=dict(task_id='a'*32,case_id='inert-case',round=1)
        result=dict(state='completed',task_id=request['task_id'],binding=c.digest(request),actual_Agent_executed=False,
                    delivery_status='agent_error',candidate=None,model_request_states=[])
        task=batch_root/'cases'/'one'/'tasks'/request['task_id']
        batch=SimpleNamespace(root=batch_root,sha=c.sha(batch_root/'freeze.json'),freeze={'simulation':True},
            case=lambda cid:dict(rounds=[dict(agent_request=request)]),task_directory=lambda req:task)
        coordinator=central.CentralCoordinator.__new__(central.CentralCoordinator)
        coordinator.root=self.root/'coordinator';coordinator.roots=[str(self.root)];coordinator.scheduler={'fixture':'same-live-owner'}
        coordinator.authorization={'fixture':'unchanged-policy'};coordinator.monotonic=lambda:0;coordinator.worker_timeout_seconds=2400
        pipe=Pipe(dict(kind='result',value=result));other=Pipe();joins=[]
        process=SimpleNamespace(is_alive=lambda:True,join=lambda timeout:joins.append(timeout))
        record=dict(task_id=request['task_id'],case_id=request['case_id'],request=request,batch_root=str(batch_root),
            claim_id='claim-one',claim_ref={'fixture':'same-claim'},status='running')
        first=dict(process=process,connection=pipe,record=record,started=0)
        sibling=dict(process=process,connection=other,record={'fixture':'running-sibling'},started=0)
        coordinator.children={request['task_id']:first,'sibling':sibling};original_id=id(coordinator);calls=[];close=[]
        native=SimpleNamespace()
        def close_stage(claim_id,reference):
            self.assertTrue((task/'receipt.json').exists());self.assertEqual(c.read(reference['path'])['result'],result);close.append(claim_id)
        native.close_runner_stage=close_stage
        native.observe_parallel_registration=lambda authorization:dict(snapshot={'parallel_claims':{}})
        @contextmanager
        def transaction():
            calls.append('enter')
            if len(calls) in (2,3):raise NativeBusy(BUSY)
            yield native
        def sleep(seconds):
            self.assertEqual(id(coordinator),original_id);self.assertIs(coordinator.children['sibling'],sibling)
            self.assertNotIn(request['task_id'],coordinator.children)
            self.assertEqual(pipe.receives,1);self.assertEqual(close,['claim-one']);self.assertTrue((task/'receipt.json').is_file())
            self.sleep.append(seconds)
        coordinator.native_transaction=m.keep_controller_alive(transaction,self.directory,NativeBusy,sleep=sleep)
        outcomes=coordinator.collect({str(batch_root):batch})
        self.assertEqual([item['state'] for item in outcomes],['completed']);self.assertEqual(self.sleep,[.5,.5])
        receipt=(task/'receipt.json').read_bytes()
        self.assertEqual(coordinator.collect({str(batch_root):batch}),[])
        self.assertEqual(pipe.receives,1);self.assertEqual(pipe.sent,[{'action':'finish'}]);self.assertEqual(close,['claim-one'])
        self.assertEqual((task/'receipt.json').read_bytes(),receipt);self.assertIs(coordinator.children['sibling'],sibling)
    def test_standalone_explicit_module_load_has_no_relative_import_dependency(self):
        path=Path(m.__file__);raw=path.read_bytes();parsed=ast.parse(raw,filename=str(path))
        self.assertEqual([node.module for node in ast.walk(parsed) if isinstance(node,ast.ImportFrom) and node.level],[])
        module=ModuleType('_standalone_reviewed_outer_controller');module.__file__=str(path)
        self.assertIsNone(module.__package__)
        exec(compile(raw,str(path),'exec',dont_inherit=True),module.__dict__)
        self.assertTrue(callable(module.keep_controller_alive));self.assertTrue(callable(module.operate))

    @unittest.skipUnless(os.name=='posix','real OS flock handoff')
    def test_real_lock_holder_releases_while_waiting_and_success_handle_is_released(self):
        path=self.root/'authority.lock';held=threading.Event();release=threading.Event();finished=threading.Event();events=[]
        def holder():
            with host_lock(path):held.set();release.wait(5)
            finished.set()
        thread=threading.Thread(target=holder);thread.start();self.assertTrue(held.wait(2));self.addCleanup(release.set);self.addCleanup(thread.join,2)
        handle=object()
        @contextmanager
        def transaction():
            lock=host_lock(path)
            try:lock.__enter__()
            except ValueError as error:
                self.assertEqual(str(error),'host_writer_active');raise NativeBusy(BUSY) from None
            try:yield handle
            finally:
                self.assertEqual(c.read(self.directory/'active.json')['state'],'waiting')
                lock.__exit__(None,None,None);events.append('released')
        def sleep(seconds):
            self.assertEqual(c.read(self.directory/'active.json')['state'],'waiting')
            release.set();self.assertTrue(finished.wait(2));thread.join(2)
        enter=m.keep_controller_alive(transaction,self.directory,NativeBusy,sleep=sleep)
        with enter() as acquired:self.assertIs(acquired,handle);events.append('body')
        self.assertEqual(events,['body','released'])
        with host_lock(path):pass
        self.assertEqual(c.read(self.directory/'active.json')['state'],'metadata_window_finished')

    def controller_fixture(self,serial):
        """Exercise actual outer operate; only the native/worker boundaries are inert."""
        from tools.evident_eval import model_time_gate
        root=self.root/('serial' if serial else 'parallel');root.mkdir()
        old=SimpleNamespace(root=root/'old');old.root.mkdir()
        counters=dict(snapshot=0,collect=0,probe=0,projection=0)
        clock=[0.0];started=[];finished=[];ticks={};quiet=[];holder={}
        parts={}
        for name in ('adopted81','extension119'):
            folder=root/name;folder.mkdir()
            expires=datetime.now(timezone.utc)+timedelta(hours=5)
            tariff=SimpleNamespace(expires=expires,valid_until=lambda:expires,
                activate_tariff=lambda guard:guard.__enter__() or guard.__exit__(None,None,None))
            batch=SimpleNamespace(root=folder,config=dict(model_time_gate={}),specs={})
            parts[name]=dict(batch=batch,tariff=tariff,auth={},auth_ref={})
        batch=parts['adopted81']['batch'];pending=['case-A','case-B']
        proof=dict(worker_module=b.ref(Path(m.run_worker.__code__.co_filename)),cleanup_callable='cleanup_case')
        if serial:proof.update(execution_mode='serial',max_active_cases=1)
        run=dict(output_directory=str(root/'output'),collection={},parallel_authorization={},runtime_review={},
            control_roots=[str(root)],max_parallel_cases=1 if serial else 2)
        if serial:run['execution_mode']='serial'
        class Coordinator:
            def __init__(inner,*args,**kwargs):
                inner.children={};inner.mode='dispatch';inner.scheduler={'fixture':'owner'};inner.records=[]
                inner.worker_timeout_seconds=2400;inner.monotonic=lambda:clock[0]
                holder['coordinator']=inner
            @contextmanager
            def owner(inner):yield inner
            def _records(inner):return inner.records
            def refresh_account_projection(inner):counters['projection']+=1
            def start(inner,selected,cid,**kwargs):
                slot=next(i for i in (0,1) if i not in {v['record']['slot'] for v in inner.children.values()})
                record=dict(case_id=cid,slot=slot,worker={'fixture':cid},status='running')
                inner.records.append(record)
                inner.children[cid]=dict(record=record,process=SimpleNamespace(is_alive=lambda:True),
                    connection=Pipe(),started=clock[0])
                started.append((cid,slot,counters['snapshot']));pending.remove(cid)
                return dict(state='started',case_id=cid,task_id=cid)
            def collect(inner,*args,**kwargs):
                counters['collect']+=1;outcomes=[]
                for cid,item in list(inner.children.items()):
                    if item['connection'].poll():
                        item['connection'].recv();item['record']['status']='completed';del inner.children[cid]
                        finished.append(cid);outcomes.append(dict(state='completed',case_id=cid,task_id=cid))
                return outcomes
        def snapshot():
            counters['snapshot']+=1
            return dict(parallel_account_wait=dict(status='ready'),blocking_unknown_intent_ids=[],
                unowned_open_intent_ids=[],quarantined_case_ids=[],parallel_claims={})
        budget=FixtureBudget(root/'native');budget.root.mkdir()
        budget.snapshot=snapshot
        @contextmanager
        def transaction(**kwargs):yield budget
        gateway=SimpleNamespace(tariff_activation_guard=lambda:nullcontext())
        runtime=SimpleNamespace(backend=SimpleNamespace(backend=SimpleNamespace(
            validate_binding=lambda operation:SimpleNamespace(executor=SimpleNamespace(authority=gateway)))))
        def sleep(seconds):
            coordinator=holder['coordinator'];clock[0]+=seconds
            self.assertLessEqual(len(coordinator.children),1 if serial else 2)
            key=tuple(coordinator.children)
            ticks[key]=ticks.get(key,0)+1
            if serial:
                self.assertEqual([v['record']['slot'] for v in coordinator.children.values()],[0])
                current=tuple(counters.values())
                if ticks[key]==1:quiet.append(current)
                else:self.assertEqual(current,quiet[-1],'healthy Case polled native/account/collect')
            if ticks[key]>=3 if serial else ticks[key]>=1:
                for item in coordinator.children.values():item['connection'].message=dict(kind='result')
            self.assertLess(clock[0],30,'controller did not complete inert two-Case queue')
        def probe(*args):counters['probe']+=1;return dict(state='ready'),None
        with ExitStack() as patches:
            changes=dict(_fixed=lambda value:({},old,parts),_read=lambda *args:proof,
                _native=lambda value:(budget,transaction),_quarantine_unknown=lambda *args:None,
                _recover_sources=lambda *args:None,_isolate=lambda *args:None,
                CentralCoordinator=Coordinator,_probe_account=probe,
                _pending=lambda *args:iter([(cid,parts['adopted81']) for cid in pending]),_Agent_overlap=lambda obj:[])
            for name,value in changes.items():patches.enter_context(patch.object(m,name,value))
            patches.enter_context(patch.object(m.rounds,'load_runtime',return_value=runtime))
            patches.enter_context(patch.object(m.rounds,'authorize',return_value=None))
            patches.enter_context(patch.object(model_time_gate,'require_case_start',return_value=None))
            patches.enter_context(patch.object(m.os,'geteuid',return_value=1000,create=True))
            patches.enter_context(patch.object(m.time,'sleep',side_effect=sleep))
            result=m.operate(run,action='run')
        self.assertEqual(result['status'],'dispatch_roster_exhausted')
        self.assertEqual(finished,['case-A','case-B'])
        return started,counters,root

    @unittest.skipUnless(os.name=='posix','production outer requires Linux')
    def test_serial_two_cases_fill_slot_zero_only_after_terminal_collection(self):
        started,counters,root=self.controller_fixture(serial=True)
        self.assertEqual([(cid,slot) for cid,slot,_ in started],[('case-A',0),('case-B',0)])
        self.assertGreater(started[1][2],started[0][2])
        live=c.read(root/'output/live.json')
        self.assertEqual(live['execution_mode'],'serial');self.assertEqual(live['max_parallel_cases'],1)

    @unittest.skipUnless(os.name=='posix','production outer requires Linux')
    def test_serial_healthy_case_does_not_poll_native_collect_projection_or_balance(self):
        _,counters,_=self.controller_fixture(serial=True)
        self.assertEqual(counters,dict(snapshot=3,collect=3,probe=1,projection=3))

    @unittest.skipUnless(os.name=='posix','production outer requires Linux')
    def test_legacy_two_slot_mode_still_dispatches_two_cases(self):
        started,_,root=self.controller_fixture(serial=False)
        self.assertEqual([(cid,slot) for cid,slot,_ in started],[('case-A',0),('case-B',1)])
        self.assertEqual(c.read(root/'output/live.json')['max_parallel_cases'],2)

    def test_local_serial_supervision_yields_to_receipt_exit_and_outer_watchdog(self):
        clock=[0.0];alive=[True];pipe=Pipe()
        item=dict(record=dict(slot=0),connection=pipe,process=SimpleNamespace(is_alive=lambda:alive[0]),started=0)
        coordinator=SimpleNamespace(children={'task':item},monotonic=lambda:clock[0],worker_timeout_seconds=2400)
        self.assertTrue(m.healthy_serial_case(coordinator))
        pipe.message=dict(kind='result');self.assertFalse(m.healthy_serial_case(coordinator));pipe.message=None
        item['message']=dict(kind='result');self.assertFalse(m.healthy_serial_case(coordinator));item.pop('message')
        alive[0]=False;self.assertFalse(m.healthy_serial_case(coordinator));alive[0]=True
        clock[0]=2400;self.assertFalse(m.healthy_serial_case(coordinator));clock[0]=0
        item['record']['slot']=1
        with self.assertRaisesRegex(ValueError,'serial_slot_zero_required'):m.healthy_serial_case(coordinator)
        item['record']['slot']=0;coordinator.children['other']=item
        with self.assertRaisesRegex(ValueError,'serial_multiple_active_cases'):m.healthy_serial_case(coordinator)

    def test_serial_never_borrows_slot_one_from_uncollected_local_or_native_claim(self):
        rows=[dict(status='unknown',slot=0)]
        coordinator=SimpleNamespace(children={},_records=lambda:rows)
        with self.assertRaisesRegex(ValueError,'serial_uncollected_case_exists'):
            m.require_serial_idle(coordinator,dict(parallel_claims={}))
        rows[0]['status']='completed'
        with self.assertRaisesRegex(ValueError,'serial_native_active_case_exists'):
            m.require_serial_idle(coordinator,dict(parallel_claims={'old':dict(status='active')}))
        m.require_serial_idle(coordinator,dict(parallel_claims={'old':dict(status='closed')}))

if __name__=='__main__':unittest.main()
