"""Offline current-Agent subprocesses. No personal or official network calls."""
import hashlib
import importlib
import importlib.util
import json
import os
import pathlib
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

REPO = pathlib.Path(__file__).resolve().parents[3]
FACTORIES = 'tools.evident_eval.tests.test_controlled_runtime:'


def fixture_provider(key, ledger, trace, config, workspace):
    from src.provider import Provider
    mode = config['fixture_mode']
    if mode == 'slow-init':
        time.sleep(10)
    count = 0
    def transport(raw):
        nonlocal count
        count += 1
        (workspace/'requests').write_text(str(count))
        if mode in ('slow', 'retry', 'drip'):
            if mode == 'retry':
                raise TimeoutError('synthetic')
            time.sleep(10)
        if mode in ('watchdog', 'corrupt-trajectory'):
            if mode == 'corrupt-trajectory':
                (workspace/'output/trajectory.json').write_text('{half-written')
            signal.signal(signal.SIGALRM, signal.SIG_IGN)
            time.sleep(10)
        if mode == 'slow-tool':
            from src.file_tools import Files
            Files.read = lambda *args: time.sleep(10)
        if count == 1:
            name, args = 'get_file_content_tool', {'file_path': 'probe'}
        elif count == 2:
            name, args = 'modify_file_tool', {'file_path': 'probe',
                'expected_hash': hashlib.sha256(b'before\n').hexdigest(), 'new_content': 'after\n'}
        else:
            name, args = 'finish', {'summary': 'offline fixture'}
        return {'status': 'completed', 'output': [{'type': 'function_call',
            'call_id': 'offline-' + str(count), 'name': name, 'arguments': json.dumps(args)}],
            'usage': {'input_tokens': 10, 'output_tokens': 5}}
    return Provider(key, ledger, trace, transport=transport, retries=2,
        max_output=16000, timeout=.15, endpoint='https://api.longcat.chat/openai/v1/responses',
        model='LongCat-2.0')


def fixture_feedback(workspace, case, run, config):
    def build(candidate):
        if config['fixture_mode'] == 'slow-build':
            process = subprocess.Popen(['sleep', '20'], start_new_session=True)
            (workspace/'descendant.pid').write_text(str(process.pid))
            time.sleep(10)
        if config['fixture_mode'] == 'slow-docker-build':
            container = subprocess.check_output(['docker', 'run', '-d', '--rm', '--pull', 'never',
                '--network', 'none', '-v', str(workspace)+':/owned', config['fixture_image'],
                'sleep', '20'], text=True).strip()
            (workspace/'container.id').write_text(container)
            time.sleep(10)
        return {'candidate_hash': candidate, 'status': 'success',
                'validator': 'offline-fixture', 'artifacts': [{'name': 'synthetic'}],
                'workspace': str(workspace), 'source_text': (workspace/'work/repo/probe').read_text(),
                'agent_has_exited': (workspace.parent/'agent-process-receipt.json').exists()}
    return build


def fixture_export(workspace, destination):
    from tools.evident_eval.source import inventory
    destination.mkdir()
    (destination/'delivered-probe').write_bytes((workspace/'work/repo/probe').read_bytes())
    (destination/'fixture.dsc').write_bytes(b'exact Agent-delivered source identity\n')
    shutil.copytree(workspace/'work/repo', destination/'roundtrip', symlinks=True)
    payload = destination/'delivered-probe'
    return {'status': 'verified', 'fixture': True, 'dsc': str(destination/'fixture.dsc'),
        'dsc_sha256': hashlib.sha256((destination/'fixture.dsc').read_bytes()).hexdigest(),
        'source_files': [{'name': payload.name, 'bytes': payload.stat().st_size,
                          'sha256': hashlib.sha256(payload.read_bytes()).hexdigest()}],
        'candidate_hash': hashlib.sha256(json.dumps(inventory(workspace/'work/repo'), sort_keys=True).encode()).hexdigest(),
        'metadata_changes': []}


class ControlledRuntime(unittest.TestCase):
    def runtime(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.controlled_runtime'),
                             'the actual current018 controlled runtime is missing')
        return importlib.import_module('tools.evident_eval.controlled_runtime')

    def make(self, directory, mode='normal', total=3):
        root = pathlib.Path(directory); ws = root/'workspace'; run = root/'run'; run.mkdir()
        for name in ('input', 'work/repo', 'original-source', 'output'):
            (ws/name).mkdir(parents=True, exist_ok=True)
        case = {'case_id': 'offline-case', 'platform': {'source_arch': 'amd64', 'target_arch': 'riscv64'}}
        (ws/'input/case.json').write_text(json.dumps(case))
        (ws/'input/initial-build.log').write_text('error: synthetic\n')
        for name in ('work/repo', 'original-source'):
            (ws/name/'probe').write_text('before\n')
        book = {'schema': 'evident.budget.v1', 'limit_cny': 100, 'records': []}
        ledger = root/'existing-ledger.json'; ledger.write_text(json.dumps(book))
        baseline = run/'baseline.json'; baseline.write_text(json.dumps({
            'shared_ledger': str(ledger), 'limit_cny': '100', 'additional_limit_cny': '10',
            'ledger_records_start': 0, 'settled_start_cny': '0', 'reserved_start_cny': '0',
            'baseline_committed_cny': '0', 'ledger_records_prefix': []}))
        cfg = {'mode': 'development', 'ledger_path': str(ledger), 'budget': {'limit_cny': 100},
            'provider': {'name': 'longcat', 'model': 'LongCat-2.0', 'protocol': 'responses',
                         'endpoint': 'https://api.longcat.chat/openai/v1/responses'},
            'pricing': {'currency': 'CNY', 'uncached_input_cny_per_m': 2,
                        'cached_input_cny_per_m': .04, 'output_cny_per_m': 8},
            'max_tool_rounds_per_attempt': 30, 'max_build_attempts': 3, 'stagnation_rounds': 7,
            'transport_retries': 2, 'max_output_tokens': 16000, 'timeout_seconds': 180,
            'fixture_mode': mode, 'controlled_runtime': {'agent_total_seconds': total,
                'request_seconds': .15, 'authorization_baseline': str(baseline),
                'authorization_baseline_sha256': hashlib.sha256(baseline.read_bytes()).hexdigest(),
                'provider_factory': FACTORIES+'fixture_provider',
                'feedback_factory': FACTORIES+'fixture_feedback',
                'exporter': FACTORIES+'fixture_export'}}
        return ws, run, case, cfg

    def episode(self, directory, mode='normal', total=3):
        runtime = self.runtime(); ws, run, case, cfg = self.make(directory, mode, total)
        result = runtime.run_episode(ws, REPO/'agents/evident-buildbench', case, run, cfg,
                                     secret='offline-placeholder', cleanup=lambda: [])
        return ws, cfg, result

    def test_actual_runner_routes_explicit_controlled_runtime(self):
        self.runtime()
        from tools.evident_eval import runner
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            (root/'run-config.json').write_text(json.dumps({'controlled_runtime': {'agent_total_seconds': 1200}}))
            with patch('tools.evident_eval.controlled_runtime.run_cases', return_value=['controlled']) as controlled:
                self.assertEqual(runner.run_cases(root, root, ['offline-case']), ['controlled'])
                controlled.assert_called_once()

    def test_current018_edit_feedback_and_delivery_work_when_time_available(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, cfg, result = self.episode(directory)
            self.assertEqual(result['model_status'], 'completed', result)
            self.assertEqual((ws/'work/repo/probe').read_text(), 'after\n')
            self.assertEqual(result['agent_delivery']['status'], 'verified')
            self.assertLess(result['agent_process']['agent_wall_seconds'], 3)
            self.assertEqual(result['build_attempts'], 1)
            self.assertEqual(result['actual_transport_attempts'], 3)
            self.assertEqual(result['model_rounds'], 3)
            self.assertEqual(result['http_calls'], 3)
            self.assertGreater(float(result['cost_cny']), 0)

    def test_slow_response_retry_and_tool_cannot_escape_total_deadline(self):
        for mode in ('slow', 'retry', 'slow-tool', 'slow-init'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                ws, cfg, result = self.episode(directory, mode, .6)
                self.assertEqual(result['model_status'], 'timed_out', result)
                self.assertLess(result['agent_process']['agent_wall_seconds'], 1.1)
                self.assertEqual((ws/'work/repo/probe').read_text(), 'before\n')
                self.assertTrue((ws/'output/trajectory.json').is_file())

    def test_complete_request_guard_and_retry_wait_keep_unknown_reservations(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, cfg, result = self.episode(directory, 'drip', .7)
            self.assertEqual(result['model_status'], 'timed_out', result)
            observations = [json.loads(line) for line in (ws/'output/transport-observations.jsonl').read_text().splitlines()]
            self.assertEqual(observations[0]['kind'], 'start')
            self.assertEqual(observations[1]['error_type'], 'RequestExpired')
            ledger = json.loads(pathlib.Path(cfg['ledger_path']).read_text())
            self.assertGreater(len(ledger['records']), 0)
            self.assertTrue(all(row['status'] == 'unsettled' for row in ledger['records']))

    def test_slow_feedback_cancel_keeps_edit_and_kills_detached_descendant(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, cfg, result = self.episode(directory, 'slow-build', .6)
            self.assertEqual(result['model_status'], 'timed_out', result)
            self.assertEqual((ws/'work/repo/probe').read_text(), 'after\n')
            pid = int((ws/'descendant.pid').read_text())
            stat = pathlib.Path('/proc')/str(pid)/'stat'
            self.assertTrue(not stat.exists() or stat.read_text().split(') ', 1)[1][0] == 'Z')
            self.assertGreater(result['synchronous_build_feedback_seconds'], .1)
        with tempfile.TemporaryDirectory() as directory:
            _, _, next_result = self.episode(directory)
            self.assertEqual(next_result['model_status'], 'completed')

    def test_watchdog_preserves_start_of_inflight_request(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, cfg, result = self.episode(directory, 'watchdog', .6)
            self.assertEqual(result['model_status'], 'timed_out')
            events = [json.loads(line) for line in (ws/'output/transport-observations.jsonl').read_text().splitlines()]
            self.assertEqual([x['kind'] for x in events], ['start'])
            self.assertEqual(result['actual_transport_attempts'], 1)
            self.assertEqual(len(events[0]['request_sha256']), 64)
            self.assertNotIn('offline-placeholder', json.dumps(events))

    def test_hardkill_recovers_atomic_checkpoint_without_inventing_complete_history(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, cfg, result = self.episode(directory, 'corrupt-trajectory', .6)
            self.assertEqual(result['model_status'], 'timed_out')
            self.assertIsInstance(json.loads((ws/'output/trajectory.json').read_text()), list)
            self.assertTrue(result['trajectory_recovery']['recovered_from_checkpoint'])
            self.assertFalse(result['trajectory_recovery']['complete_history'])
            self.assertEqual((ws/'output/trajectory-partial-original.bin').read_text(), '{half-written')

    @unittest.skipUnless(shutil.which('docker'), 'Docker CLI unavailable')
    def test_real_docker_timeout_cleans_only_workspace_owned_container(self):
        try:
            image = subprocess.check_output(['docker', 'image', 'inspect', 'busybox:latest',
                '--format', '{{.Id}}'], text=True, stderr=subprocess.PIPE).strip()
        except subprocess.CalledProcessError:
            self.skipTest('No cached tiny offline image; never download in tests')
        runtime = self.runtime()
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory, 'slow-docker-build', 2)
            cfg['fixture_image'] = image
            other = pathlib.Path(directory)/'unrelated'; other.mkdir()
            unrelated = subprocess.check_output(['docker', 'run', '-d', '--rm', '--pull', 'never',
                '--network', 'none', '-v', str(other)+':/unrelated', image, 'sleep', '20'], text=True).strip()
            try:
                result = runtime.run_episode(ws, REPO/'agents/evident-buildbench', case, run, cfg,
                                             secret='offline-placeholder')
                self.assertEqual(result['model_status'], 'timed_out')
                owned = (ws/'container.id').read_text()
                self.assertIn(owned, result['agent_process']['owned_containers_removed'])
                inspect = subprocess.run(['docker', 'inspect', unrelated], stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE)
                self.assertEqual(inspect.returncode, 0, 'must preserve unrelated containers')
            finally:
                subprocess.run(['docker', 'rm', '-f', unrelated], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if (ws/'container.id').exists():
                    subprocess.run(['docker', 'rm', '-f', (ws/'container.id').read_text()],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_final_acceptance_uses_exact_delivered_package_after_agent_exit(self):
        runtime = self.runtime()
        from tools.evident_eval import runner
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory); prepared, run, case, cfg = self.make(directory)
            archive = run/'source.zip'; archive.write_bytes(b'identity-only fixture archive')
            package = run/'agent.zip'; package.write_bytes(b'identity-only fixture package')
            manifest = run/'cases.json'; manifest.write_text(json.dumps({'cases': [case]}))
            commit = subprocess.check_output(['git', '-C', str(REPO), 'rev-parse', 'HEAD'], text=True).strip()
            cfg.update(frozen=True, code_commit=commit, package_sha256=hashlib.sha256(package.read_bytes()).hexdigest(),
                agent_package=package.name, case_ids=[case['case_id']], case_manifest=str(manifest),
                case_manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(), result_scope='offline-controlled',
                source_archive=str(archive), source_archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
                build_profiles={}, build_profiles_sha256=hashlib.sha256(b'{}').hexdigest())
            for name in ('run-config.json', 'freeze.json'):
                (run/name).write_text(json.dumps(cfg))
            def prepare(archive, case, workspace):
                shutil.copytree(prepared, workspace)
            with patch.object(runner, 'snapshot', return_value=REPO/'agents/evident-buildbench'), \
                 patch.object(runner, 'credentials', return_value='offline-placeholder'), \
                 patch('tools.evident_eval.source.prepare_case', side_effect=prepare), \
                 patch.object(runner, 'record_source_export', side_effect=AssertionError('must not re-export delivered source')):
                rows = runtime.run_cases(run, root/'native', [case['case_id']])
            result = rows[0]
            self.assertEqual(result['source_export']['dsc_sha256'], result['agent_delivery']['dsc_sha256'])
            self.assertTrue(result['final_acceptance']['agent_has_exited'])
            self.assertTrue(result['independent_acceptance_after_agent_exit'])
            self.assertIn('independent-final-workspace', result['final_acceptance']['workspace'])
            self.assertEqual(result['final_acceptance']['source_text'], 'after\n')
            self.assertEqual(result['model_rounds'], 3)
            self.assertTrue(result['timed_repair_success'])

    def test_shared_ledger_requires_existing100_and_never_creates_default(self):
        runtime = self.runtime()
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory)
            pathlib.Path(cfg['ledger_path']).unlink()
            with self.assertRaisesRegex(ValueError, 'existing_shared_ledger_required'):
                runtime.run_episode(ws, REPO/'agents/evident-buildbench', case, run, cfg, secret='offline')
            self.assertFalse(pathlib.Path(cfg['ledger_path']).exists())
            self.assertFalse((ws/'output/model-ledger.json').exists())

    def test_additional10_includes_group_unknown_and_preserves_original_prefix(self):
        runtime = self.runtime()
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory)
            p = pathlib.Path(cfg['ledger_path']); book = json.loads(p.read_text())
            book['records'] = [{'id':'prior','stage':'old','status':'unsettled','reservation_cny':70},
                              {'id':'new','stage':'offline-case','status':'unsettled','reservation_cny':9.99}]
            p.write_text(json.dumps(book))
            base = pathlib.Path(cfg['controlled_runtime']['authorization_baseline'])
            record = json.loads(base.read_text()); record.update(ledger_records_start=1,
                reserved_start_cny='70', baseline_committed_cny='70', ledger_records_prefix=book['records'][:1])
            base.write_text(json.dumps(record))
            cfg['controlled_runtime']['authorization_baseline_sha256'] = hashlib.sha256(base.read_bytes()).hexdigest()
            result = runtime.run_episode(ws, REPO/'agents/evident-buildbench', case, run, cfg,
                                         secret='offline-placeholder', cleanup=lambda: [])
            self.assertEqual(result['model_status'], 'budget_exhausted', result)
            self.assertFalse((ws/'requests').exists())
            self.assertEqual(json.loads(p.read_text())['records'], book['records'])

    def test_mutated_baseline_prefix_fails_before_agent_launch(self):
        runtime = self.runtime()
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory)
            base = pathlib.Path(cfg['controlled_runtime']['authorization_baseline'])
            value = json.loads(base.read_text()); value['ledger_records_start'] = 1
            value['ledger_records_prefix'] = [{'id': 'missing'}]; base.write_text(json.dumps(value))
            cfg['controlled_runtime']['authorization_baseline_sha256'] = hashlib.sha256(base.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError, 'ledger_prefix'):
                runtime.run_episode(ws, REPO/'agents/evident-buildbench', case, run, cfg, secret='offline')
            self.assertFalse((ws/'agent-process-start.json').exists())

    def test_authorization_file_cannot_change_between_cases(self):
        runtime = self.runtime()
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory)
            base = pathlib.Path(cfg['controlled_runtime']['authorization_baseline'])
            value = json.loads(base.read_text()); value['additional_limit_cny'] = '9'
            base.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, 'authorization_baseline_changed'):
                runtime.run_episode(ws, REPO/'agents/evident-buildbench', case, run, cfg, secret='offline')
            self.assertFalse((ws/'agent-process-start.json').exists())

    def test_changed_controlled_config_rejected_by_actual_runner(self):
        runtime = self.runtime()
        from tools.evident_eval import runner
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory)
            (run/'freeze.json').write_text(json.dumps(cfg))
            cfg['controlled_runtime']['agent_total_seconds'] = 4
            (run/'run-config.json').write_text(json.dumps(cfg))
            with patch.object(runner, 'snapshot', return_value=REPO/'agents/evident-buildbench'):
                with self.assertRaisesRegex(ValueError, 'controlled_config_changed_after_freeze'):
                    runtime.run_cases(run, pathlib.Path(directory)/'native', [case['case_id']])


if __name__ == '__main__':
    unittest.main()
