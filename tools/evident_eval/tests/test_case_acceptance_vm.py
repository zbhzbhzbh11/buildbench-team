import copy
import concurrent.futures
import io
import stat
from types import SimpleNamespace
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import case_acceptance_vm as v,case_catalog as c,case_batch as b
from tools.evident_eval import vm_bridge as bridge
from tools.evident_eval.vm_authority import HostProbe,HostSerialGuard,host_lock
from tools.evident_eval.tests import test_case_acceptance as af
from tools.evident_eval.tests.test_catalog_vm_routes import qualify
from tools.evident_eval.tests.test_case_catalog import file_ref


class AcceptanceVMTests(unittest.TestCase):
    def test_live_log_is_bounded_observation_never_a_terminal_or_followed_link(self):
        class Sftp:
            linked=False
            def lstat(self,path):return SimpleNamespace(st_mode=(stat.S_IFDIR|0o755) if path.endswith('/output') else
                ((stat.S_IFLNK|0o777) if self.linked else stat.S_IFREG|0o644),st_size=6000)
            def open(self,*args):return io.BytesIO(b'x'*6000)
        request=dict(attempt_id='a'*32,case_id='fixture',candidate_hash='b'*64)
        with tempfile.TemporaryDirectory() as tmp:
            sftp=Sftp();transport=bridge.SshTransport({})
            transport.live_observation(sftp,'/job',request,tmp)
            data=c.read(Path(tmp)/'live-observation.json')
            self.assertFalse(data['terminal_evidence']);self.assertEqual(len(data['tail']),4096)
            self.assertEqual(data['tail_offset'],1904)
            sftp.linked=True
            with tempfile.TemporaryDirectory() as other:
                transport.live_observation(sftp,'/job',request,other)
                self.assertFalse((Path(other)/'live-observation.json').exists())
    def test_configuration_keeps_pinned_generic_contract_and_forbids_paid_authority(self):
        fixture=af.AcceptanceTests();fixture.setUp()
        try:
            for row in fixture.catalog['cases']:qualify(row)
            fixture.policy['case_bindings']={r['case_id']:c.digest(r) for r in fixture.catalog['cases']}
            run=v.AcceptanceBatch.create(fixture.root/'native',fixture.catalog,fixture.policy,fixture.inputs,
                ['fixture-000','fixture-001'],runner_sha='a'*40,material_snapshot=fixture.material)
            config=v.configuration(run,bridge.template_config()['vm_runner']['ssh'])
            self.assertEqual(c.validate_vm_config(config)['expected_vm_uuid'],bridge.VM_UUID)
            runtime=v.AcceptanceVM(run,config)
            with self.assertRaisesRegex(ValueError,'forbids_Agent'):
                runtime.perform(dict(stage='agent'),fixture.root)
            self.assertNotIn('ledger_path',config)
            self.assertNotIn('provider',config)
            changed=copy.deepcopy(config);changed['build_only_authorization']['model_permission']=True
            with self.assertRaisesRegex(ValueError,'acceptance_authority'):
                v.AcceptanceVM(run,changed)
        finally:fixture.tearDown()

    def test_native_archive_verification_preserves_file_links_and_executable_bits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);archive=root/'source.tar'
            with tarfile.open(archive,'w') as tar:
                d=tarfile.TarInfo('source');d.type=tarfile.DIRTYPE;d.mode=0o755;tar.addfile(d)
                f=tarfile.TarInfo('source/build');f.size=1;f.mode=0o755;tar.addfile(f,io.BytesIO(b'x'))
                l=tarfile.TarInfo('source/link');l.type=tarfile.SYMTYPE;l.linkname='build';l.mode=0o777;tar.addfile(l)
            from tools.evident_eval import vm_posix_archive as p
            index=p.validate_archive(archive);inventory=p.source_inventory(index,'source')
            proof=dict(schema='buildbench-native-source-proof-v1',case_id='case-a',tree_sha256=c.digest(inventory),
                source_inventory=inventory,source_index=index,restored_index_matches=True,
                Agent_executed=False,model_calls=0,Case_builds=0)
            file_ref(root/'source-proof.json',c.encoded(proof))
            value=v.verified_preparation(root,'case-a')
            self.assertTrue(value['source_inventory']['build']['executable'])
            self.assertEqual(value['source_inventory']['link'],{'link':'build'})
            proof['source_files']=[dict(name='fixture.dsc',bytes=1,sha256='a'*64)]
            file_ref(root/'source-proof.json',c.encoded(proof))
            with self.assertRaisesRegex(ValueError,'preparation_source_files'):
                v.candidate_from_preparation(root,'case-a',[dict(path=str(root/'fixture.dsc'),bytes=1,sha256='b'*64)])
            proof['tree_sha256']='f'*64;file_ref(root/'source-proof.json',c.encoded(proof))
            with self.assertRaisesRegex(ValueError,'tree_identity'):
                v.verified_preparation(root,'case-a')

    def test_admission_rejects_same_bytes_from_different_Runner_or_revision_drift(self):
        fixture=af.AcceptanceTests();fixture.setUp()
        try:
            for row in fixture.catalog['cases']:qualify(row)
            fixture.policy['allowed_roots'].append(str(Path(v.__file__).resolve().parents[2]))
            fixture.policy['case_bindings']={r['case_id']:c.digest(r) for r in fixture.catalog['cases']}
            run=v.AcceptanceBatch.create(fixture.root/'bound',fixture.catalog,fixture.policy,fixture.inputs,
                ['fixture-000'],runner_sha='a'*40,material_snapshot=fixture.material)
            config=v.configuration(run,bridge.template_config()['vm_runner']['ssh'])
            other=copy.deepcopy(config)
            other['runner_files'][0]=file_ref(fixture.root/'same-content.py',Path(config['runner_files'][0]['path']).read_bytes())
            with patch.object(v,'host_check'),self.assertRaisesRegex(ValueError,'running_implementation_binding'):
                v.AcceptanceVM(run,other).admit(run.freeze)
            with patch.object(v,'host_check'),self.assertRaisesRegex(ValueError,'Runner_revision_mismatch'):
                v.AcceptanceVM(run,config).admit(run.freeze)
        finally:fixture.tearDown()

    def test_bound_raw_VM_environment_is_verified_before_becoming_task_receipt(self):
        runtime=v.AcceptanceVM.__new__(v.AcceptanceVM)
        runtime.vm={'remote_root':bridge.REMOTE}
        spec=dict(image_id='sha256:'+'a'*64,image_platform='linux/arm64',cpu=dict(mode='qemu',model='max'),
            parameters=[],jobs=2,timeout_seconds=60,script=dict(sha256='b'*64))
        vmrequest=dict(route=dict(kind='catalog-case'),catalog_binding=dict(case=dict(build=spec,
            dependencies=dict(sha256='c'*64))),candidate_hash='d'*64,case_id='case-a',round=1)
        request=dict(task_id='task',stage='build',case_id='case-a',round=1,input_candidate_sha256='d'*64,environment=spec)
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp)
            raw=dict(schema='evident-vm-receipt-v1',execution_environment=dict(
                image_id=spec['image_id'],image_platform='linux/arm64',route='catalog-case',cpu=spec['cpu'],
                parameters=[],jobs=2,timeout_seconds=60,script_sha256='b'*64,dependency_identity='c'*64,
                candidate_hash='WRONG'),status='passed',returncode=0,log='build.log',files=[],artifacts=[])
            file_ref(directory/'receipt.json',c.encoded(raw));file_ref(directory/'build.log',b'bound log')
            with patch.object(bridge,'verify_receipt',return_value=raw):
                with self.assertRaisesRegex(ValueError,'configuration_mismatch'):
                    runtime.result(request,vmrequest,raw,directory)

    def test_vm_intent_without_terminal_never_calls_execute_again(self):
        runtime=v.AcceptanceVM.__new__(v.AcceptanceVM)
        runtime.vm={'remote_root':bridge.REMOTE}
        request=dict(task_id='task',stage='build',case_id='case-a',round=1)
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp);b.once(directory/'vm-intent.json',dict(attempt_id='a'*32,case_id='case-a',round=1,
                candidate_hash='b'*64))
            identity=c.read(directory/'vm-intent.json')
            runtime.guard=HostSerialGuard(directory/'serial.lock',directory/'serial.json')
            with runtime.guard.claim(identity):pass
            def other_writer():
                try:
                    with host_lock(runtime.guard.lock_path):return True
                except ValueError:return False
            def probe(*args):
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    self.assertFalse(pool.submit(other_writer).result())
                return HostProbe(identity=identity,processes=({'pid':7,'start_token':'token',
                    'argv':['python3',bridge.REMOTE+'/'+'a'*32+'/worker.py']},),containers=(),complete=True)
            runtime.transport=type('Transport',(),{'recover':lambda *args:(_ for _ in ()).throw(FileNotFoundError()),
                'probe':probe})()
            result=runtime.observe(request,directory)
            self.assertEqual(result['state'],'running')
            self.assertEqual(result['task_id'],'task')

    def test_foreign_active_claim_blocks_all_VM_observation(self):
        runtime=v.AcceptanceVM.__new__(v.AcceptanceVM);runtime.vm={'remote_root':bridge.REMOTE}
        class NoContact:
            def recover(self,*args):raise AssertionError('foreign claim contacted')
            def probe(self,*args):raise AssertionError('foreign claim probed')
        runtime.transport=NoContact()
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp);identity=dict(attempt_id='a'*32,case_id='case-a',round=1,candidate_hash='b'*64)
            b.once(directory/'vm-intent.json',identity)
            runtime.guard=HostSerialGuard(directory/'serial.lock',directory/'serial.json')
            with runtime.guard.claim({**identity,'attempt_id':'c'*32}):pass
            result=runtime.observe(dict(task_id='task'),directory)
            self.assertEqual(result['state'],'unknown')
            self.assertEqual(result['reason'],'different_active_serial_task_requires_its_own_reconciliation')

    def test_transport_unavailable_preserves_unknown_process_state_and_claim(self):
        runtime=v.AcceptanceVM.__new__(v.AcceptanceVM);runtime.vm={'remote_root':bridge.REMOTE}
        class Unavailable:
            def recover(self,*args):raise TimeoutError('fixture transport unavailable')
        runtime.transport=Unavailable()
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp);identity=dict(attempt_id='a'*32,case_id='case-a',round=1,candidate_hash='b'*64)
            b.once(directory/'vm-intent.json',identity)
            runtime.guard=HostSerialGuard(directory/'serial.lock',directory/'serial.json')
            with runtime.guard.claim(identity):pass
            before=c.sha(directory/'serial.json')
            result=runtime.observe(dict(task_id='task'),directory)
            self.assertEqual(result['state'],'unknown')
            self.assertEqual(result['failure_code'],'transfer_failed')
            self.assertIsNone(result.get('processes'))
            self.assertEqual(c.sha(directory/'serial.json'),before)

    def test_running_probe_must_have_matching_typed_identity(self):
        for invalid in ('identity','incomplete','dict'):
            with self.subTest(invalid=invalid),tempfile.TemporaryDirectory() as tmp:
                directory=Path(tmp);identity=dict(attempt_id='a'*32,case_id='case-a',round=1,candidate_hash='b'*64)
                b.once(directory/'vm-intent.json',identity)
                probe=HostProbe(identity={**identity,'candidate_hash':'c'*64} if invalid=='identity' else identity,
                    processes=({'pid':7,'start_token':'token','argv':[bridge.REMOTE+'/'+'a'*32+'/worker.py']},),
                    containers=(),complete=invalid!='incomplete')
                if invalid=='dict':probe=dict(identity=identity,processes=probe.processes,containers=(),complete=True)
                runtime=v.AcceptanceVM.__new__(v.AcceptanceVM);runtime.vm={'remote_root':bridge.REMOTE}
                runtime.guard=HostSerialGuard(directory/'serial.lock',directory/'serial.json')
                with runtime.guard.claim(identity):pass
                runtime.transport=type('Transport',(),{'recover':lambda *args:(_ for _ in ()).throw(FileNotFoundError()),
                    'probe':lambda *args:probe})()
                with self.assertRaisesRegex(ValueError,'recovery_probe_identity'):
                    runtime.observe(dict(task_id='task'),directory)


if __name__=='__main__':unittest.main()
