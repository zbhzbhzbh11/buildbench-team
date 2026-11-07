"""Temporary Debian source fixtures only; never invoke an Agent or model."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools import old_route_worker as worker
from tools.evident_eval import case_batch as b, case_catalog as c
from tools.evident_eval.tests.test_hosted_round_native import package_fixture, CASE


NATIVE=Path('/mnt/d/竞赛/build-bench/测试结果/generic059-pre-evidence-controller-baseline-20261103/operator_runtime/generic_hosted/native.py')
AGENT=Path('/mnt/d/竞赛/build-bench/测试结果/evidence-061-release-20261106/recovery-20261106/my-agent-0.6.1-diag.1.zip')


class WorkerInterfaceTests(unittest.TestCase):
    def test_worker_exports_source_only_interfaces(self):
        for name in ('prepare','prepare_all','agent_command','archive'):
            self.assertTrue(callable(getattr(worker,name,None)),name)


@unittest.skipUnless(os.name=='posix' and shutil.which('dpkg-source') and NATIVE.is_file() and AGENT.is_file(),
                     'Linux synthetic dpkg-source plus immutable reviewed assets')
class OldRouteWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.materials=package_fixture(self.root)
        self.agent_root=self.root/'agent';self.agent_root.mkdir()
        with zipfile.ZipFile(AGENT) as zipped:zipped.extractall(self.agent_root)
        self.config=dict(experiment_id='fresh-old-route-fixture',max_rounds=1,agent_total_seconds=1200,
            allowed_roots=[str(self.root),str(NATIVE.parent),str(AGENT.parent),str(Path(sys.executable).parent)],
            agent=dict(zip=b.ref(AGENT),entrypoint=['python','-m','src.release_061'],
                switches={'BB_AGENT_DECISION_EVIDENCE_SELECTION':'0','BB_AGENT_JOINT_DELIVERY_PROJECTION':'1'}),
            model=dict(model='deepseek-flash'),hosted_rounds=dict(native_module=b.ref(NATIVE),agent_root=str(self.agent_root),
                python=b.ref(Path(sys.executable)),max_agent_log_bytes=268435456,allow_initial_log_excerpt=True,
                agent_env=dict(BB_AGENT_MAX_SECONDS='1200',BB_AGENT_CONTEXT_BYTES='120000',BB_AGENT_MAX_OUTPUT='16000',
                    BB_AGENT_MODEL_TIMEOUT='600',BB_AGENT_MAX_ATTEMPTS=str(2**63-1),BB_AGENT_TOKEN_LIMIT=str(2**63-1),
                    BB_AGENT_DECISION_EVIDENCE_SELECTION='0',BB_AGENT_JOINT_DELIVERY_PROJECTION='1')),
            cases=[dict(case_id=CASE,original_sha256=self.materials['source_archive']['sha256'],input_materials=self.materials)])
        self.directory=self.root/'group/cases'/CASE
        guard=patch('socket.create_connection',side_effect=AssertionError('network/model forbidden'))
        guard.start();self.addCleanup(guard.stop)

    def prepare(self):return worker.prepare(self.config,CASE,self.directory,freeze_sha256='f'*64)

    def test_prepare_preserves_current_source_log_and_refuses_post_start_reprepare(self):
        prepared=self.prepare();self.assertEqual(prepared['request']['round'],1)
        self.assertEqual(prepared['request']['experiment_id'],self.config['experiment_id'])
        self.assertEqual(prepared['request']['freeze_sha256'],'f'*64)
        workspace=Path(prepared['workspace']);self.assertEqual((workspace/'input/initial-build.log').read_bytes(),
            Path(self.materials['initial_log']['path']).read_bytes())
        self.assertEqual(self.prepare(),prepared)
        b.once(workspace/'output/process-intent.json',dict(started=True))
        with self.assertRaisesRegex(ValueError,'already_started'):self.prepare()

    def test_current_deterministic_excerpt_and_provenance_are_retained(self):
        log=Path(self.materials['initial_log']['path']);log.write_text(('fixture.c:1: error: exact diagnostic\n'*1000))
        self.materials['initial_log']=b.ref(log)
        self.config['cases'][0]['input_materials']=self.materials
        self.config['hosted_rounds']['max_agent_log_bytes']=16384
        prepared=self.prepare();workspace=Path(prepared['workspace'])
        provenance=c.read(workspace/'input/log-input.json')
        self.assertTrue(provenance['excerpted']);self.assertEqual(provenance['original']['sha256'],b.ref(log)['sha256'])
        self.assertEqual(provenance['Agent_access']['scope'],'excerpt_only')
        self.assertLessEqual((workspace/'input/initial-build.log').stat().st_size,16384)

    def test_command_is_exact_formal_entrypoint_and_never_runs_it(self):
        prepared=self.prepare();token=self.directory/'token';token.write_text('fixture-only');token.chmod(0o600)
        with patch('subprocess.Popen',side_effect=AssertionError('Agent forbidden')),patch('subprocess.run',side_effect=AssertionError('Agent forbidden')):
            command=worker.agent_command(self.config,prepared,base_url='http://127.0.0.1:12345',token_file=token)
        self.assertEqual(command['argv'],[str(Path(sys.executable)),'-B','-s','-m','src.release_061'])
        self.assertEqual(command['cwd'],str(self.agent_root));self.assertEqual(command['timeout_seconds'],1200)
        self.assertEqual(command['env']['BB_WORKSPACE'],prepared['workspace'])
        self.assertEqual(command['env']['BB_AGENT_MAX_ATTEMPTS'],str(2**63-1))
        self.assertEqual(command['env']['BB_AGENT_TOKEN_LIMIT'],str(2**63-1))
        self.assertNotIn('fixture-only',str(command))

    def test_archive_reextracts_exact_changed_source_without_target_build(self):
        prepared=self.prepare();workspace=Path(prepared['workspace'])
        source=workspace/'work/repo/input/hello.txt';source.write_text('base\nchanged\n')
        b.once(workspace/'output/agent-result.json',dict(status='completed',modified_paths=['input/hello.txt']))
        request=prepared['request'];ended=dict(task_id=request['task_id'],request_sha256=c.digest(request),exit_code=0,timed_out=False)
        result=worker.archive(self.config,prepared,process_exit=ended)
        self.assertEqual(result['delivery_status'],'candidate_saved');self.assertEqual(result['target_build'],'not_run')
        self.assertEqual(result['candidate']['changed_paths'],['input/hello.txt'])
        self.assertTrue(Path(result['candidate']['archive']['path']).is_file())
        self.assertEqual(worker.archive(self.config,prepared,process_exit=ended),result)

    def test_abnormal_unchanged_is_not_a_repair_success_or_original_substitution(self):
        prepared=self.prepare();request=prepared['request']
        b.once(Path(prepared['workspace'])/'output/agent-result.json',dict(status='failed',modified_paths=[]))
        ended=dict(task_id=request['task_id'],request_sha256=c.digest(request),exit_code=1,timed_out=False)
        result=worker.archive(self.config,prepared,process_exit=ended)
        self.assertEqual(result['delivery_status'],'agent_error');self.assertIsNone(result['candidate'])
        self.assertIsNone(result['repair_success']);self.assertEqual(result['source_state'],'unchanged')

    def test_changed_configuration_and_false_modified_paths_are_rejected(self):
        prepared=self.prepare();other=deepcopy(self.config);other['experiment_id']='another-group'
        with self.assertRaises(ValueError):worker.agent_command(other,prepared,base_url='http://127.0.0.1:1',token_file=self.directory/'no-token')
        request=prepared['request'];workspace=Path(prepared['workspace'])
        (workspace/'work/repo/input/hello.txt').write_text('changed\n')
        b.once(workspace/'output/agent-result.json',dict(status='completed',modified_paths=[]))
        with self.assertRaisesRegex(ValueError,'modified_paths'):
            worker.archive(self.config,prepared,process_exit=dict(task_id=request['task_id'],request_sha256=c.digest(request),exit_code=0,timed_out=False))


if __name__=='__main__':unittest.main()
