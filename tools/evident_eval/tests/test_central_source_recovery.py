"""Caller fault boundaries using temporary files, real host locks, and inert native API."""
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.evident_eval import case_batch as b, case_catalog as c, central_production as m
from tools.evident_eval.source import save
from tools.evident_eval.vm_authority import host_lock


class FakeNative:
    """Only the documented commit/idempotent receipt API; no dispatch methods."""
    def __init__(self,fixture,registration):
        self.fixture=fixture;self.root=fixture.root/'native';self.root.mkdir()
        self.state_path=self.root/'authority.json';save(self.state_path,dict(parallel_admission=registration))
        self.calls=[];self.fail_before_commit=False;self.committed=None;self.bad_history=False
    def recover_parallel_sources(self,approval_ref):
        self.fixture.assert_original_locks_held()
        self.calls.append(deepcopy(approval_ref));approval=c.read(c.check_ref(approval_ref,[str(self.fixture.root)]))
        if self.committed is not None:
            self.fixture.assertEqual(approval_ref,self.committed['recovery_authorization'])
            return dict(deepcopy(self.committed),state='already_recovered')
        if self.fail_before_commit:
            self.fail_before_commit=False
            raise InterruptedError('inert parent ended before native commit')
        receipt=self.root/'formal-receipt.json'
        b.once(receipt,dict(schema='buildbench-parallel-source-recovery-receipt-v1',recovery=approval_ref,
            old_authorization=approval['old_authorization'],new_authorization=approval['new_authorization']))
        reference=b.ref(receipt)
        self.committed=dict(state='recovered',recovery_authorization=deepcopy(approval_ref),
            new_authorization=deepcopy(approval['new_authorization']),receipt=reference,
            snapshot=dict(parallel_source_history=[reference]))
        state=c.read(self.state_path);state['parallel_admission']['authorization']=approval['new_authorization']
        save(self.state_path,state)
        result=deepcopy(self.committed)
        if self.bad_history:result['snapshot']['parallel_source_history']=[]
        return result


@unittest.skipUnless(os.name=='posix','real POSIX host lock fixture')
class CentralSourceRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        for name in ('socket.create_connection','subprocess.Popen'):
            guard=patch(name,side_effect=AssertionError('network/Agent forbidden'));guard.start();self.addCleanup(guard.stop)
        self.identity=dict(pid=101,proc_start_ticks=11,boot_id='inert-parent-A')
        guard=patch.object(m,'process_identity',side_effect=lambda:deepcopy(self.identity));guard.start();self.addCleanup(guard.stop)
        self.old_authorization=self.write('old-policy.json',dict(old=True));self.new_authorization=self.write('new-policy.json',dict(new=True))
        self.old=SimpleNamespace(root=self.root/'old');self.old.root.mkdir()
        self.parts={};claims={};audit_cases=[];self.original={}
        for index,key in enumerate(('adopted81','extension119')):
            directory=self.root/key;directory.mkdir();cid='case-'+str(index);request=dict(case_id=cid,task_id=str(index+1)*32,round=1)
            folder=directory/'cases'/c.digest(cid)[:16];task=folder/'tasks'/request['task_id'];task.mkdir(parents=True)
            b.once(task/'intent.json',request);b.once(folder/'state.json',dict(case_id=cid,state='agent',rounds=[dict(agent_request=request)]))
            batch=SimpleNamespace(root=directory,specs={cid:{}},folder=lambda case,base=folder:base,task_directory=lambda req,base=task:base)
            self.parts[key]=dict(batch=batch)
            claim_ref=self.write('claim-'+str(index)+'.json',dict(request=request,worker='inert'))
            claim_id='claim-'+str(index);claims[claim_id]=dict(stage_request=request,claim_ref=claim_ref)
            error=self.write('error-'+str(index)+'.json',dict(code='native_lock_busy',task_id=request['task_id']))
            audit_cases.append(dict(claim_id=claim_id,case_id=cid,task_id=request['task_id'],matching_model_intents=0,
                task_files=['intent.json'],worker_errors=[dict(reference=error)]))
            for path in (task/'intent.json',folder/'state.json'):self.original[path]=path.read_bytes()
        collection=self.write('collection.json',dict(single_dispatcher_lock=str(self.root/'global.lock')))
        audit=self.write('audit.json',dict(assessment=dict(zero_Agent_model_dispatch=True,workers_and_registered_parent_finished=True),cases=audit_cases))
        self.target=self.root/'named-approval.json';self.result=self.root/'mirror.json';self.pointer=self.target.with_suffix('.pointer.json')
        self.run=dict(control_roots=[str(self.root)],collection=collection,parallel_authorization=self.new_authorization,
            source_recovery=dict(authorization_path=str(self.target),result_path=str(self.result),audit=audit,old_authorization=self.old_authorization))
        self.policy={key:self.write(key+'.json',dict(source=key)) for key in ('native_writer','scheduler_module','gateway','code_review','authorization_evidence')}
        self.native=FakeNative(self,dict(authorization=self.old_authorization,scheduler=dict(pid=99),claims=claims))
        self.lock_paths=[self.root/'global.lock',self.old.root/'writer.lock',*[item['batch'].root/'writer.lock' for item in self.parts.values()],self.native.root/'authority.lock']
    def write(self,name,value):
        path=self.root/name;save(path,value);return b.ref(path)
    @contextmanager
    def transaction(self,*,reconcile=False):
        self.assertTrue(reconcile)
        with host_lock(self.native.root/'authority.lock'):yield self.native
    def assert_original_locks_held(self):
        # host_lock intentionally reuses this thread's locks; a fresh thread
        # verifies actual OS exclusion instead of merely a mocked call count.
        observed=[]
        def probe(path):
            try:
                with host_lock(path):observed.append((path,'unexpected-acquire'))
            except ValueError as error:observed.append((path,str(error)))
        for path in self.lock_paths:
            thread=threading.Thread(target=probe,args=(path,));thread.start();thread.join(2)
            self.assertFalse(thread.is_alive())
        self.assertEqual(observed,[(path,'host_writer_active') for path in self.lock_paths])
    def recover(self):return m._recover_sources(self.run,self.old,self.parts,self.native,self.transaction,self.policy)
    def assert_original_case_bytes(self):
        for path,raw in self.original.items():self.assertEqual(path.read_bytes(),raw)
    def test_normal_approval_mirrors_only_formal_native_receipt_and_history(self):
        reference=self.recover();self.assertEqual(reference,b.ref(self.result));saved=c.read(self.result)
        approval=c.read(saved['recovery_authorization']['path'])
        self.assertEqual(approval['new_scheduler'],dict(scheduler_id=c.digest(dict(authorization_sha256=self.new_authorization['sha256'],**self.identity)),**self.identity))
        self.assertEqual(saved['native_result']['receipt'],self.native.committed['receipt'])
        self.assertIn(saved['native_result']['receipt'],saved['native_result']['snapshot']['parallel_source_history'])
        self.assertEqual(len(approval['retired_claims']),2);self.assert_original_case_bytes()
    def test_native_committed_without_mirror_reuses_original_approval_and_scheduler(self):
        once=b.once
        def interrupted(path,value):
            if Path(path)==self.result:raise OSError('inert mirror write interrupted')
            return once(path,value)
        with patch.object(b,'once',side_effect=interrupted),self.assertRaises(OSError):self.recover()
        self.assertIsNotNone(self.native.committed);self.assertFalse(self.result.exists())
        approval=self.native.committed['recovery_authorization'];raw=Path(approval['path']).read_bytes();pointer=self.pointer.read_bytes();named=self.target.read_bytes()
        self.identity=dict(pid=202,proc_start_ticks=22,boot_id='inert-parent-B');self.recover()
        self.assertEqual(self.native.calls,[approval,approval]);self.assertEqual(Path(approval['path']).read_bytes(),raw)
        self.assertEqual(self.pointer.read_bytes(),pointer);self.assertEqual(self.target.read_bytes(),named)
        self.assertEqual(c.read(approval['path'])['new_scheduler']['pid'],101);self.assert_original_case_bytes()
    def test_uncommitted_dead_parent_gets_new_content_addressed_approval_without_overwrite(self):
        self.native.fail_before_commit=True
        with self.assertRaises(InterruptedError):self.recover()
        first=self.native.calls[0];raw=Path(first['path']).read_bytes();named=self.target.read_bytes()
        self.assertEqual(c.read(self.native.state_path)['parallel_admission']['authorization'],self.old_authorization)
        self.identity=dict(pid=202,proc_start_ticks=22,boot_id='inert-parent-B');self.recover();second=self.native.calls[1]
        self.assertNotEqual(first,second);self.assertEqual(Path(first['path']).read_bytes(),raw);self.assertEqual(self.target.read_bytes(),named)
        self.assertEqual(c.read(second['path'])['new_scheduler']['pid'],202);self.assertEqual(c.read(self.pointer)['approval'],second)
        self.assert_original_case_bytes()
    def test_tampered_wrapper_native_history_and_critical_bindings_are_rejected(self):
        self.recover();original=c.read(self.result)
        changes=[('history',lambda value:value['native_result']['snapshot'].update(parallel_source_history=[])),
            ('state',lambda value:value['native_result'].update(state='not_a_native_receipt')),
            ('recovery',lambda value:value['native_result'].update(recovery_authorization=self.new_authorization)),
            ('authorization',lambda value:value['native_result'].update(new_authorization=self.old_authorization))]
        for label,mutate in changes:
            with self.subTest(field=label):
                value=deepcopy(original);mutate(value);save(self.result,value)
                with self.assertRaises(ValueError):self.recover()
    def test_truncated_wrapper_is_rejected_before_native_api(self):
        self.recover();calls=len(self.native.calls);self.result.write_bytes(b'{"schema":')
        with self.assertRaises(ValueError):self.recover()
        self.assertEqual(len(self.native.calls),calls)
    def test_native_receipt_absent_from_native_history_never_creates_mirror(self):
        self.native.bad_history=True
        with self.assertRaisesRegex(ValueError,'source_recovery_native_receipt_unverified'):self.recover()
        self.assertFalse(self.result.exists())

if __name__=='__main__':unittest.main()
