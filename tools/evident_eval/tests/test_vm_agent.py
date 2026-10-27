"""Offline supervision fixtures only; never run an Agent, build or real RPC."""
import contextlib
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[3]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')


class FakeExecutor:
    def __init__(self):
        self.runs = 0
        self.interrupt = False

    @contextlib.contextmanager
    def lock(self, path):
        yield 1

    def process_token(self, pid):
        return 'fixture-start-token'

    def process_state(self, pid):
        return None

    def probe(self, request, config):
        return {'vm_uuid': 'fixture-vm', 'engine_id': 'fixture-engine',
                'complete': True, 'processes': [], 'containers': []}

    def broker(self, config, token, case, seconds):
        if token != 'fixture-token':
            raise ValueError('synthetic token mismatch')
        return {'status': 'ready', 'binding': config['vm_broker']['binding']}

    def prepare(self, request, job, config):
        ws = job/'workspace'
        for folder in ('input', 'original-source', 'work/repo', 'output'):
            (ws/folder).mkdir(parents=True)
        (ws/'input/initial-build.log').write_bytes(b'original fixture failure\n')
        for folder in ('original-source', 'work/repo'):
            (ws/folder/'probe').write_bytes(b'before\n')
        case = {**request['case'], 'external_round': {'number': request['round']}}
        write(ws/'input/case.json', case)
        return {'number': request['round'], 'original_hash': '3'*64, 'round_start_hash': '4'*64}

    def episode(self, workspace, agent, case, job, config, token):
        self.runs += 1
        if self.interrupt:
            raise KeyboardInterrupt('fixture supervisor interruption')
        # The only child used by these tests is this inert Python process.
        subprocess.run([sys.executable, '-X', 'utf8', '-B', '-c', 'print("synthetic child")'],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=job)
        write(workspace/'agent-process-receipt.json', {'exit_code': 0, 'watchdog_timeout': False,
              'cleanup_error': None})
        result = {'case_id': case['case_id'], 'model_status': 'completed',
                  'agent_delivery': {'status': 'not_delivered_by_agent'}, 'build_attempts': 0}
        write(workspace/'output/case-result.json', result)
        return result


class GuestSupervisorTests(unittest.TestCase):
    def module(self):
        spec = importlib.util.find_spec('tools.evident_eval.vm_agent')
        self.assertIsNotNone(spec, 'standalone guest Agent supervisor is missing')
        return importlib.import_module('tools.evident_eval.vm_agent')

    def fixture(self, root):
        package = root/'agent.zip'
        with zipfile.ZipFile(package, 'w') as archive:
            archive.writestr('src/provider.py', b'# exact fixture Provider\n')
            archive.writestr('src/controller.py', b'# inert fixture controller\n')
        source = root/'source.zip'; source.write_bytes(b'fixture source archive, never extracted')
        runner = root/'runner'; module = runner/'tools/evident_eval/controlled_runtime.py'
        module.parent.mkdir(parents=True); module.write_bytes(b'# inert runner fixture\n')
        cfg = {'package_sha256': digest(package), 'source_archive_sha256': digest(source), 'agent_package': 'D:/host/agent.zip',
               'source_archive': 'D:/host/source.zip', 'controlled_runtime': {
                   'delivery_policy': 'after_delivery', 'agent_total_seconds': 1200},
               'max_build_attempts': 0, 'vm_runner': {'expected_vm_uuid': 'fixture-vm',
                   'expected_engine_id': 'fixture-engine'}}
        config = root/'config.json'; write(config, cfg)
        from tools.evident_eval.vm_authority import bound_config_sha256
        config_binding = bound_config_sha256(cfg)
        binding = {'session_id': 'fixture-session', 'config_sha256': config_binding,
                   'package_sha256': digest(package), 'case_id': 'fixture-case', 'round': 1}
        request = {'schema': 'evident-vm-agent-request-v1', 'attempt_id': 'a'*32,
                   'case_id': 'fixture-case', 'round': 1, 'case': {'case_id': 'fixture-case'},
                   'config_path': str(config), 'config_sha256': digest(config),
                   'config_binding_sha256': config_binding,
                   'broker': {'url': 'http://127.0.0.1:39871', 'binding': binding},
                   'agent_package': {'path': str(package), 'sha256': digest(package)},
                   'source_archive': {'path': str(source), 'sha256': digest(source)},
                   'runner_root': str(runner), 'runner_files': [{'path': 'tools/evident_eval/controlled_runtime.py',
                       'bytes': module.stat().st_size, 'sha256': digest(module)}],
                   'path_mapping': [{'host': cfg['agent_package'], 'guest': str(package)},
                                    {'host': cfg['source_archive'], 'guest': str(source)}],
                   'serial_root': str(root/'serial'), 'global_lock': str(root/'legacy.lock')}
        job = root/'job'; job.mkdir()
        return request, job

    def test_supervision_preserves_frozen_package_config_and_returns_evidence(self):
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); request, job = self.fixture(Path(tmp)); fake = FakeExecutor()
            raw_config = Path(request['config_path']).read_bytes()
            receipt = mod.execute(request, job, 'fixture-token', executor=fake)
            self.assertEqual(fake.runs, 1)
            self.assertEqual(receipt['binding'], request['broker']['binding'])
            self.assertEqual((job/'agent/src/provider.py').read_bytes(), b'# exact fixture Provider\n')
            self.assertEqual(Path(request['config_path']).read_bytes(), raw_config)
            self.assertTrue(any(row['path'] == 'workspace/input/initial-build.log' for row in receipt['files']))
            self.assertNotIn('fixture-token', (job/'receipt.json').read_text())
            self.assertEqual(json.loads((Path(request['serial_root'])/'active.json').read_text())['state'], 'completed')
            with self.assertRaises(ValueError):
                mod.execute(request, job, 'fixture-token', executor=fake)
            self.assertEqual(fake.runs, 1)

    def test_persistent_interruption_blocks_next_task_even_with_free_os_lock(self):
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); request, job = self.fixture(Path(tmp)); fake = FakeExecutor(); fake.interrupt = True
            with self.assertRaises(KeyboardInterrupt):
                mod.execute(request, job, 'fixture-token', executor=fake)
            active = json.loads((Path(request['serial_root'])/'active.json').read_text())
            self.assertEqual(active['state'], 'running')
            self.assertEqual(active['process_start_token'], 'fixture-start-token')
            second = job.parent/'second-job'; second.mkdir()
            with self.assertRaises(ValueError):
                mod.execute({**request, 'attempt_id': 'b'*32}, second, 'fixture-token', executor=fake)
            self.assertEqual(fake.runs, 1)
            self.assertFalse((job/'receipt.json').exists())

    def test_new_session_cannot_replay_completed_case_round_from_same_freeze(self):
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); request, job = self.fixture(Path(tmp)); fake = FakeExecutor()
            mod.execute(request, job, 'fixture-token', executor=fake)
            second = job.parent/'next-job'; second.mkdir()
            again = {**request, 'attempt_id': 'b'*32, 'broker': {**request['broker'], 'binding': {
                **request['broker']['binding'], 'session_id': 'different-session'}}}
            with self.assertRaises(ValueError):
                mod.execute(again, second, 'fixture-token', executor=fake)
            self.assertEqual(fake.runs, 1)

    def test_changed_runner_fails_before_child(self):
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); request, job = self.fixture(Path(tmp)); fake = FakeExecutor()
            Path(request['runner_root'], 'tools/evident_eval/controlled_runtime.py').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                mod.execute(request, job, 'fixture-token', executor=fake)
            self.assertEqual(fake.runs, 0)

    def test_source_archive_identity_cannot_be_redefined_by_operational_request(self):
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); request, job = self.fixture(Path(tmp)); fake = FakeExecutor()
            Path(request['source_archive']['path']).write_bytes(b'different source archive')
            request['source_archive']['sha256'] = digest(request['source_archive']['path'])
            with self.assertRaises(ValueError):
                mod.execute(request, job, 'fixture-token', executor=fake)
            self.assertEqual(fake.runs, 0)

    def test_operational_config_keeps_raw_file_sha_separate_from_refreeze_binding(self):
        from tools.evident_eval.vm_authority import bound_config_sha256
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); request, job = self.fixture(Path(tmp))
            config_path = Path(request['config_path']); cfg = json.loads(config_path.read_text())
            freeze = Path(tmp)/'refreeze.json'
            cfg['vm_authority'] = {'refreeze_path': str(freeze), 'refreeze_sha256': ''}
            binding_sha = bound_config_sha256(cfg)
            write(freeze, {'schema': 'evident-vm-paid-freeze-v1', 'config_sha256': binding_sha})
            cfg['vm_authority']['refreeze_sha256'] = digest(freeze); write(config_path, cfg)
            request.update(config_sha256=digest(config_path), config_binding_sha256=binding_sha)
            request['broker']['binding']['config_sha256'] = binding_sha
            self.assertNotEqual(request['config_sha256'], binding_sha)
            try:
                operational = mod.operational_config(request)
            except ValueError as exc:
                self.fail('valid frozen file and logical broker digest were conflated: '+str(exc))
            self.assertEqual(operational['vm_broker']['config_binding_sha256'], binding_sha)
            self.assertEqual(operational['vm_broker']['frozen_config_sha256'], digest(config_path))

    def test_status_and_recovery_only_reuse_unchanged_terminal(self):
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); request, job = self.fixture(Path(tmp)); fake = FakeExecutor()
            first = mod.execute(request, job, 'fixture-token', executor=fake)
            self.assertEqual(mod.recover(request, job, executor=fake), first)
            self.assertEqual(fake.runs, 1)
            (job/'workspace/input/initial-build.log').write_bytes(b'changed feedback')
            with self.assertRaises(ValueError):
                mod.status(request, job)

    @unittest.skipUnless(os.name == 'posix', 'native POSIX filename required')
    def test_terminal_epoch_filename_is_verified_without_replaying_episode(self):
        class EpochExecutor(FakeExecutor):
            def prepare(self, request, job, config):
                value = super().prepare(request, job, config)
                (job/'workspace/input/source_1:0.6.0.diff.gz').write_bytes(b'epoch fixture')
                return value

        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); request, job = self.fixture(Path(tmp)); fake = EpochExecutor()
            first = mod.execute(request, job, 'fixture-token', executor=fake)
            self.assertEqual(mod.status(request, job), first)
            self.assertEqual(mod.recover(request, job, executor=fake), first)
            self.assertEqual(fake.runs, 1)
            (job/'workspace/input/source_1:0.6.0.diff.gz').write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError, 'guest_terminal_evidence_changed'):
                mod.status(request, job)

    def test_agent_package_epoch_path_is_still_refused_before_child(self):
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); request, job = self.fixture(Path(tmp)); fake = FakeExecutor()
            with zipfile.ZipFile(request['agent_package']['path'], 'a') as archive:
                archive.writestr('src/drive:payload.py', b'unsafe package path')
            request['agent_package']['sha256'] = digest(request['agent_package']['path'])
            request['broker']['binding']['package_sha256'] = request['agent_package']['sha256']
            cfg = json.loads(Path(request['config_path']).read_text())
            cfg['package_sha256'] = request['agent_package']['sha256']; write(Path(request['config_path']), cfg)
            request['config_sha256'] = digest(request['config_path'])
            from tools.evident_eval.vm_authority import bound_config_sha256
            request['config_binding_sha256'] = bound_config_sha256(cfg)
            request['broker']['binding']['config_sha256'] = request['config_binding_sha256']
            with self.assertRaisesRegex(ValueError, 'guest_relative_path_invalid'):
                mod.execute(request, job, 'fixture-token', executor=fake)
            self.assertEqual(fake.runs, 0)

    def test_zip_traversal_is_refused_before_child(self):
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); request, job = self.fixture(Path(tmp)); fake = FakeExecutor()
            with zipfile.ZipFile(request['agent_package']['path'], 'a') as archive:
                archive.writestr('../outside.py', 'unsafe fixture')
            request['agent_package']['sha256'] = digest(request['agent_package']['path'])
            request['broker']['binding']['package_sha256'] = request['agent_package']['sha256']
            cfg = json.loads(Path(request['config_path']).read_text())
            cfg['package_sha256'] = request['agent_package']['sha256']; write(Path(request['config_path']), cfg)
            request['config_sha256'] = digest(request['config_path'])
            from tools.evident_eval.vm_authority import bound_config_sha256
            request['config_binding_sha256'] = bound_config_sha256(cfg)
            request['broker']['binding']['config_sha256'] = request['config_binding_sha256']
            with self.assertRaises(ValueError):
                mod.execute(request, job, 'fixture-token', executor=fake)
            self.assertFalse((job.parent/'outside.py').exists())
            self.assertEqual(fake.runs, 0)


class GuestRuntimeAccountingTests(unittest.TestCase):
    def test_guest_runtime_uses_session_snapshots_without_native_ledger_or_credentials(self):
        from tools.evident_eval import controlled_runtime as runtime
        from tools.evident_eval import vm_broker_client
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            root = Path(tmp); ws = root/'workspace'; repo = root/'synthetic-runner'
            module = repo/'tools/evident_eval/controlled_runtime.py'; module.parent.mkdir(parents=True)
            (repo/'tools/__init__.py').write_text(''); (repo/'tools/evident_eval/__init__.py').write_text('')
            module.write_text('import json,pathlib,sys\n'
                'job=json.loads(pathlib.Path(sys.argv[1]).read_text())\n'
                'assert sys.stdin.read()=="fixture-token"\n'
                'out=pathlib.Path(job["workspace"])/"output"\n'
                '(out/"controlled-agent-result.json").write_text(json.dumps({"model_status":"completed","build_attempts":0}))\n'
                '(out/"trajectory.json").write_text("[]")\n', encoding='utf-8')
            for folder in ('original-source', 'work/repo', 'output'):
                (ws/folder).mkdir(parents=True)
            (ws/'original-source/probe').write_bytes(b'before\n'); (ws/'work/repo/probe').write_bytes(b'before\n')
            cfg = {'vm_broker': {}, 'package_sha256': '2'*64, 'max_build_attempts': 0,
                   'max_tool_rounds_per_attempt': 30, 'controlled_runtime': {
                       'delivery_policy': 'after_delivery', 'agent_total_seconds': 3}}
            class Session:
                def __init__(self): self.reads = 0
                def snapshot(self):
                    self.reads += 1
                    return {'records': [] if self.reads == 1 else [{'id':'fixture-ticket',
                        'stage':'fixture-case', 'status':'settled', 'cost_cny': .01, 'reservation_cny': .5}]}
            with patch.object(runtime.sys, 'platform', 'linux'), patch.object(runtime, 'REPO', repo), \
                 patch.object(runtime, '_processes', return_value={}), \
                 patch.object(runtime, 'authorization', side_effect=AssertionError('native authorization touched')), \
                 patch.object(runtime, '_provider_parameters', return_value={}), \
                 patch.object(vm_broker_client, 'from_config', return_value=Session()), \
                 patch('tools.evident_eval.platform_rounds.require_price_window'):
                result = runtime.run_episode(ws, root/'unused-agent', {'case_id':'fixture-case'}, root,
                                             cfg, secret='fixture-token', cleanup=lambda: [])
            self.assertEqual(result['cost_cny'], '0.01')
            self.assertEqual(result['http_calls'], 1)
            self.assertEqual(result['agent_process']['exit_code'], 0)
            self.assertGreater(result['agent_process'].get('pid', 0), 0)
            start = json.loads((ws/'agent-process-start.json').read_text())
            self.assertEqual(start['pid'], result['agent_process']['pid'])
            self.assertIn('process_start_token', start)
            self.assertNotIn('fixture-token', (ws/'controlled-job.json').read_text())


if __name__ == '__main__':
    unittest.main()
