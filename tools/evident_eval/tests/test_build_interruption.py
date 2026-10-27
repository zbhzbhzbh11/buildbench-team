"""No VM/model: real files and locks, injected guest observations only."""
import contextlib
import base64
import copy
import dataclasses
import importlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import vm_authority as a,vm_bridge as bridge,vm_worker as w,case_catalog as c,case_batch as b

IDENTITY=dict(attempt_id='a'*32,case_id='fixture-rust',round=1,candidate_hash='b'*64)


class RebootInterruption(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.job=self.root/IDENTITY['attempt_id'];self.job.mkdir()
        self.serial=self.root/'guest-serial';self.serial.mkdir()
        self.request=dict(schema='evident-vm-request-v1',**IDENTITY,experiment_kind='environment_runner_acceptance',
            Agent_executed=False,input_role='original',expected_vm_uuid=bridge.VM_UUID,expected_engine_id=bridge.ENGINE,
            serial_root=str(self.serial),route=dict(kind='catalog-case',global_lock=str(self.root/'global.lock')),
            catalog_binding=dict(case=dict(original_tree_sha256='b'*64)))
        self.write(self.job/'request.json',self.request)
        (self.job/'worker.py').write_bytes(Path(w.__file__).read_bytes())
        (self.job/'case_catalog.py').write_bytes(Path(c.__file__).read_bytes())
        (self.job/'output').mkdir();(self.job/'output/build.log').write_text('partial original dependency log')
        self.old_claim=dict(**IDENTITY,state='running',job_dir=str(self.job),request_sha256=c.sha(self.job/'request.json'),
            pid=77,process_start_token='old-token',started_at=1.0,vm_uuid=bridge.VM_UUID,engine_id=bridge.ENGINE)
        self.write(self.serial/'active.json',self.old_claim)
        for path in (self.serial/'.worker.lock',self.root/'global.lock'):path.touch()
        self.spec=dict(job_dir=str(self.job),request_sha256=c.sha(self.job/'request.json'),
            worker_sha256=c.sha(self.job/'worker.py'),helper_sha256=c.sha(self.job/'case_catalog.py'),old_boot_id='old-boot',
            expected_current_boot_id='new-boot',original_claim_sha256=c.sha(self.serial/'active.json'),evidence_records=[dict(path='output/build.log',
                bytes=(self.job/'output/build.log').stat().st_size,sha256=c.sha(self.job/'output/build.log'))])
        class Guest:
            boot='new-boot';processes=[];containers=[];token=None;verified=True
            def probe(self,request):return dict(vm_uuid=bridge.VM_UUID,engine_id=bridge.ENGINE,boot_id=self.boot,
                processes=copy.deepcopy(self.processes),containers=copy.deepcopy(self.containers),complete=True,boot_started_at=2.0)
            def process_state(self,pid):return self.token
            def verify_environment(self,request,job):return self.verified
            @contextlib.contextmanager
            def locks(self,request):
                with w.held_lock(Path(request['serial_root'])/'.worker.lock'),w.held_lock(request['route']['global_lock']):yield
        self.guest=Guest()
        self.guard=a.HostSerialGuard(self.root/'host.lock',self.root/'host.json')
        proof=dict(schema='buildbench-native-source-proof-v1',case_id=IDENTITY['case_id'],tree_sha256='b'*64,
            Agent_executed=False,model_calls=0,Case_builds=0)
        self.proof=self.root/'proof.json';self.write(self.proof,proof)
        self.prep=self.root/'prepared.json';prep_id={**IDENTITY,'attempt_id':'c'*32,'candidate_hash':'e'*64}
        self.write(self.prep,dict(schema='evident-vm-receipt-v1',**prep_id,status='passed',returncode=0,
            source_preparation_only=True,Agent_executed=False,Case_builds=0,vm_uuid=bridge.VM_UUID,engine_id=bridge.ENGINE,
            final_probe=dict(boot_id='old-boot'),files=[dict(path='source-proof.json',bytes=self.proof.stat().st_size,sha256=c.sha(self.proof))]))
        with self.guard.claim(prep_id) as lease:
            lease.complete(probe=lambda _:a.HostProbe(prep_id,(),(),True),terminal_evidence=self.prep)
        with self.guard.claim(IDENTITY):pass
        self.acceptance=self.root/'acceptance.json';self.write(self.acceptance,dict(schema='buildbench-build-acceptance-v1',
            Runner_commit='1'*40,experiment_kind='environment_runner_acceptance',agent_executed=False,model_permission=False,
            inputs={IDENTITY['case_id']:dict(tree_sha256='b'*64,original_tree_sha256='b'*64,input_role='original',
                net_modified=False,native_source_proof=b.ref(self.proof))}))

    def tearDown(self):self.tmp.cleanup()
    def write(self,path,value):path.write_bytes(c.encoded(value))
    def module(self):
        try:return importlib.import_module('tools.evident_eval.vm_build_interruption_guest')
        except ModuleNotFoundError:self.fail('reboot interruption path is missing; old terminal-only recovery cannot close this task')
    def recover_guest(self,commit=True):return self.module().recover(self.spec,self.guest,commit=commit)
    def evidence(self):
        guest=self.recover_guest();path=self.root/'interruption.json'
        record=dict(schema='buildbench-build-interruption-evidence-v1',identity=IDENTITY,
            execution_Runner_commit='1'*40,source_acceptance=b.ref(self.acceptance),preparation_receipt=b.ref(self.prep),
            request=b.ref(self.job/'request.json'),guest_audit=b.ref(self.job/'interruption-recovery.json'),
            original_guest_claim=b.ref(self.job/'interruption-original-claim.json'),
            diagnosis='environment_blocked',returncode=None,guest=guest['audit'])
        self.write(path,record);return path,guest
    def probe(self,path,guest,**changes):
        cls=getattr(a,'BuildInterruptionProbe',None);self.assertIsNotNone(cls,'typed reboot recovery proof missing')
        value=cls(identity=IDENTITY,processes=(),containers=(),complete=True,vm_uuid=bridge.VM_UUID,engine_id=bridge.ENGINE,
            boot_id='new-boot',request_sha256=c.sha(self.job/'request.json'),interruption_sha256=c.sha(self.job/'interruption-recovery.json'),
            guest_claim_completed=True,source_verified=True,terminal_receipt_exists=False)
        return lambda _:dataclasses.replace(value,**changes)
    def close_host(self,path,guest,**changes):
        method=getattr(self.guard,'recover_interrupted_build',None);self.assertTrue(callable(method),'host reboot recovery method missing')
        return method(IDENTITY,evidence=path,probe=self.probe(path,guest,**changes))

    def test_old_interface_refuses_missing_terminal_and_preserves_guest_claim(self):
        before=(self.serial/'active.json').read_bytes()
        with self.assertRaisesRegex(w.Refused,'No terminal receipt'):
            w.recover_request(self.request,self.job,executor=self.guest,request_bytes=c.encoded(self.request))
        self.assertEqual((self.serial/'active.json').read_bytes(),before)

    def test_reboot_recovery_archives_old_claim_and_preserves_unknown_exit(self):
        before=(self.serial/'active.json').read_bytes();result=self.recover_guest()
        self.assertEqual(result['audit']['status'],'infrastructure_interrupted')
        self.assertIsNone(result['audit']['returncode'])
        self.assertEqual((self.job/'interruption-original-claim.json').read_bytes(),before)
        self.assertFalse((self.serial/'active.json').exists())
        history=c.read(self.serial/'completed'/(IDENTITY['attempt_id']+'.json'))
        self.assertEqual(history['state'],'completed')
        self.assertEqual(history['status'],'infrastructure_interrupted')
        self.assertFalse((self.job/'receipt.json').exists())

    def test_readonly_preview_never_changes_claim_or_creates_audit(self):
        before=(self.serial/'active.json').read_bytes();value=self.recover_guest(commit=False)
        self.assertFalse(value['guest_claim_completed'])
        self.assertEqual((self.serial/'active.json').read_bytes(),before)
        self.assertFalse((self.job/'interruption-recovery.json').exists())

    def test_claim_from_current_boot_or_unexpected_new_boot_cannot_be_relabelled(self):
        changed={**self.old_claim,'started_at':3.0};self.write(self.serial/'active.json',changed)
        spec={**self.spec,'original_claim_sha256':c.sha(self.serial/'active.json')}
        with self.assertRaises(ValueError):self.module().recover(spec,self.guest,commit=True)
        self.write(self.serial/'active.json',self.old_claim);self.guest.boot='third-boot'
        with self.assertRaises(ValueError):self.recover_guest()

    def test_same_boot_or_live_worker_container_or_unverified_source_cannot_close(self):
        for change in ({'boot':'old-boot'},{'processes':[{'pid':77}]},{'containers':[{'id':'live'}]},
            {'token':'old-token'},{'verified':False}):
            with self.subTest(change=change):
                saved={key:getattr(self.guest,key) for key in change}
                for key,value in change.items():setattr(self.guest,key,value)
                before=(self.serial/'active.json').read_bytes()
                with self.assertRaises(ValueError):self.recover_guest()
                self.assertEqual((self.serial/'active.json').read_bytes(),before)
                for key,value in saved.items():setattr(self.guest,key,value)

    def test_existing_terminal_or_changed_request_worker_candidate_are_refused(self):
        (self.job/'receipt.json').write_text('{}')
        with self.assertRaises(ValueError):self.recover_guest()
        (self.job/'receipt.json').unlink()
        for name in ('request.json','worker.py','case_catalog.py'):
            path=self.job/name;raw=path.read_bytes();path.write_bytes(raw+b' ')
            with self.subTest(name=name),self.assertRaises(ValueError):self.recover_guest()
            path.write_bytes(raw)

    def test_host_closes_only_after_fresh_typed_empty_matching_guest_proof(self):
        path,guest=self.evidence();before=(self.root/'host.json').read_bytes()
        for changes in ({'processes':({'pid':77},)},{'containers':('active',)},{'boot_id':'old-boot'},
            {'identity':{**IDENTITY,'candidate_hash':'f'*64}},{'source_verified':False},{'terminal_receipt_exists':True}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.close_host(path,guest,**changes)
            self.assertEqual((self.root/'host.json').read_bytes(),before)
        self.close_host(path,guest)
        state=self.guard._state();self.assertIsNone(state['active']);self.assertEqual(len(state['completed']),2)
        self.assertIsNone(state['completed'][-1]['terminal_evidence']['returncode'])

    def test_recovery_repeats_and_guest_commit_before_host_crash_do_not_relaunch_or_duplicate(self):
        path,guest=self.evidence();first=c.sha(self.job/'interruption-recovery.json')
        self.assertIsNotNone(self.guard._state()['active'])
        self.assertEqual(self.recover_guest()['audit'],guest['audit'])
        self.close_host(path,guest);self.close_host(path,guest);self.recover_guest()
        self.assertEqual(c.sha(self.job/'interruption-recovery.json'),first)
        self.assertEqual(len(self.guard._state()['completed']),2)

    def test_guest_archive_interruption_resumes_without_fabricating_receipt(self):
        with patch.object(Path,'rename',side_effect=OSError('offline archive interruption')):
            with self.assertRaises(OSError):self.recover_guest()
        self.assertTrue((self.serial/'active.json').exists())
        self.assertFalse(self.recover_guest(commit=False)['guest_claim_completed'])
        self.assertTrue(self.recover_guest()['guest_claim_completed'])
        self.assertFalse((self.serial/'active.json').exists())
        self.assertFalse((self.job/'receipt.json').exists())

    def test_return_protocol_preserves_root_owned_audit_and_original_bytes(self):
        original=(self.serial/'active.json').read_bytes()
        first=self.recover_guest()
        for value in (first,self.recover_guest(commit=False),self.recover_guest()):
            self.assertEqual(base64.b64decode(value['original_claim_bytes_base64']),original)
            self.assertEqual(base64.b64decode(value['audit_bytes_base64']),
                (self.job/'interruption-recovery.json').read_bytes())
        self.assertFalse((self.job/'receipt.json').exists())

    def test_returned_evidence_checks_name_hash_and_bytes_without_sftp_or_permissions_change(self):
        operator=importlib.import_module('tools.evident_eval.vm_build_interruption')
        transport=object.__new__(operator.RecoveryTransport);transport.directory=self.root/'download'
        raw=b'original raw claim bytes';digest=__import__('hashlib').sha256(raw).hexdigest()
        method=getattr(transport,'save_returned',None);self.assertTrue(callable(method),'root-owned helper return protocol missing')
        with patch.object(operator.bridge.SshTransport,'_connect',side_effect=AssertionError('must not use SFTP')):
            for _ in range(2):
                ref=method('interruption-original-claim.json',base64.b64encode(raw).decode(),digest)
                self.assertEqual(Path(ref['path']).read_bytes(),raw)
            for name,data,wanted in (('../escape',base64.b64encode(raw).decode(),digest),
                ('interruption-recovery.json','invalid base64!',digest),
                ('interruption-recovery.json',base64.b64encode(raw).decode(),'0'*64)):
                with self.subTest(name=name,data=data),self.assertRaises(ValueError):method(name,data,wanted)
        self.assertEqual(Path(ref['path']).read_bytes(),raw)

    def test_operator_resumes_guest_archived_host_active_with_private_evidence_and_repeats(self):
        operator=importlib.import_module('tools.evident_eval.vm_build_interruption')
        fixture=self;self.recover_guest();directory=self.root/'operator';directory.mkdir()
        plan=dict(identity=IDENTITY,source_acceptance=b.ref(self.acceptance),source_config=b.ref(self.acceptance),
            preparation_receipt=b.ref(self.prep),vm_intent=b.ref(self.job/'request.json'),
            execution_Runner_commit='1'*40,recovery_Runner_commit='2'*40,spec=self.spec)
        self.write(directory/'plan.json',plan)
        class PrivateEvidenceTransport(operator.RecoveryTransport):
            def __init__(self,plan,config,directory):self.directory=directory
            def helper(self,commit=False):return fixture.recover_guest(commit=commit)
            def fetch(self,name,expected_sha):
                if name!='output/build.log':raise PermissionError('root-owned evidence cannot be read via SFTP')
                target=Path(self.directory)/'evidence'/name;target.parent.mkdir(parents=True,exist_ok=True)
                data=(fixture.job/name).read_bytes()
                if target.exists():fixture.assertEqual(target.read_bytes(),data)
                else:target.write_bytes(data)
                return b.ref(target)
            def probe(self,identity):return fixture.probe(None,self.helper())(identity)
        with patch.object(operator,'validate_plan',return_value=(None,{},None,None,None)), \
             patch.object(operator,'RecoveryTransport',PrivateEvidenceTransport), \
             patch.object(operator,'HostSerialGuard',return_value=self.guard):
            first=operator.recover(directory,commit=True);again=operator.recover(directory,commit=True)
        self.assertEqual(first,again);self.assertEqual(len(self.guard._state()['completed']),2)
        self.assertIsNone(self.guard._state()['active']);self.assertFalse((self.job/'receipt.json').exists())

    def test_missing_preserved_original_claim_cannot_release_host(self):
        path,guest=self.evidence();(self.job/'interruption-original-claim.json').unlink()
        with self.assertRaises(ValueError):self.close_host(path,guest)
        self.assertIsNotNone(self.guard._state()['active'])

    def test_execution_version_or_preparation_lineage_mismatch_keeps_host_claim(self):
        path,guest=self.evidence();value=c.read(path);value['execution_Runner_commit']='2'*40;self.write(path,value)
        with self.assertRaises(ValueError):self.close_host(path,guest)
        self.assertIsNotNone(self.guard._state()['active'])

    def test_missing_process_inventory_or_connection_failure_preserves_unknown(self):
        path,guest=self.evidence();before=(self.root/'host.json').read_bytes()
        for changes in ({'processes':None},{'containers':None}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.close_host(path,guest,**changes)
        method=getattr(self.guard,'recover_interrupted_build')
        def unavailable(_):raise TimeoutError('synthetic SSH interruption')
        with self.assertRaises(TimeoutError):method(IDENTITY,evidence=path,probe=unavailable)
        self.assertEqual((self.root/'host.json').read_bytes(),before)

    def test_changed_native_proof_during_fresh_probe_does_not_release(self):
        path,guest=self.evidence();probe=self.probe(path,guest)
        def changed(identity):
            self.proof.write_bytes(self.proof.read_bytes()+b' ')
            return probe(identity)
        with self.assertRaises(ValueError):self.guard.recover_interrupted_build(IDENTITY,evidence=path,probe=changed)
        self.assertIsNotNone(self.guard._state()['active'])

    def test_operator_rejects_recovery_revision_or_input_drift_before_contact(self):
        try:operator=importlib.import_module('tools.evident_eval.vm_build_interruption')
        except ModuleNotFoundError:self.fail('explicit source/recovery version-bound operator missing')
        plan=dict(schema='buildbench-build-interruption-plan-v1',recovery_Runner_commit='1'*40,references=[],allowed_roots=[str(self.root)])
        with patch.object(operator,'git',return_value='2'*40),self.assertRaisesRegex(ValueError,'recovery_execution_version'):
            operator.validate_plan(plan)
        ref=b.ref(self.proof);self.proof.write_bytes(self.proof.read_bytes()+b' ')
        plan['references']=[ref]
        with self.assertRaisesRegex(ValueError,'material_identity_mismatch'):operator.validate_plan(plan)


if __name__=='__main__':unittest.main()
