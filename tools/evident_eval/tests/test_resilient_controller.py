"""Enter-only controller waits: temporary files, inert IPC/native, no Agent or network."""
from contextlib import contextmanager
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

if __name__=='__main__':unittest.main()
