"""Synthetic VM contract tests. No SSH, Docker, model, or real build runs."""
import copy
import hashlib
import importlib
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch


DIGEST = 'launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f'
IMAGE = 'sha256:5d7c27e0ee1e62d90d88e5170f3fa6e6448ad295ef3b87c9f23a15f6393e2967'
CORE = 'launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280'
CORE_IMAGE = 'sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641'
VM = 'b301e837-8728-4be3-9da0-4c937104889c'
ENGINE = 'a753db3b-e459-4c71-83da-b10b1b552e16'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(root):
    return [{'path': p.relative_to(root).as_posix(), 'bytes': p.stat().st_size,
             'sha256': digest(p)} for p in sorted(root.rglob('*')) if p.is_file()]


class FakeExecutor:
    """Only the external process boundary is replaced; filesystem gates are real."""
    def __init__(self):
        self.calls = []
        self.actual_image = IMAGE
        self.processes = []
        self.containers = []
        self.build_exit = 0
        self.result = {'status': 'succeeded', 'case_id': DIGEST, 'build_exit_code': 0,
                       'artifact_validation_passed': True, 'timed_out': False}
        self.diagnostics = {'case_id': DIGEST, 'status': 'succeeded', 'environment': None,
            'dependency_preflight': {'passed': True}, 'execution': {'launched': True,
            'reached_real_build': True, 'stage': 'completed', 'resolver_unresolved_count': 0}}
        self.validator_log = b'full validator build log\n'
        self.artifact_names = ['r-cran-digest_1_arm64.deb', 'r-cran-digest_0.6.32-1.dsc']
        self.budgets = []
        self.crash = False
        self.mutate = None

    def probe(self):
        return {'vm_uuid': VM, 'engine_id': ENGINE, 'boot_id': 'fixture',
                'processes': self.processes, 'containers': self.containers}

    def image(self, image_id, image_tag=None):
        return self.actual_image

    def process_state(self, pid):
        return None

    def run(self, argv, *, cwd, env, timeout, stdout, stderr, pass_fds):
        self.calls.append(list(argv))
        self.budgets.append(timeout)
        stdout.write_bytes(b'complete stdout\n')
        stderr.write_bytes(b'complete stderr\n')
        if self.crash:
            raise RuntimeError('synthetic manager interruption')
        if '--check' in argv:
            return 0
        output = pathlib.Path(argv[argv.index('--output') + 1])
        output.mkdir()
        (output/'artifacts').mkdir()
        for name in self.artifact_names:
            (output/'artifacts'/name).write_bytes(b'synthetic artifact')
        result = dict(self.result)
        result['artifacts'] = [{'kind': 'binary' if p.suffix == '.deb' else 'source',
            'path': p.relative_to(output).as_posix(), 'size_bytes': p.stat().st_size,
            'sha256': digest(p), 'rpm_query_ok': True} for p in (output/'artifacts').iterdir()]
        (output/'build-result.json').write_text(json.dumps(result))
        (output/'build-diagnostics.json').write_text(json.dumps(self.diagnostics))
        (output/'build.log').write_bytes(self.validator_log)
        if self.mutate:
            self.mutate()
        return self.build_exit


class VMWorker(unittest.TestCase):
    def worker(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_worker'),
                             'VM worker must enforce the frozen command contract')
        return importlib.import_module('tools.evident_eval.vm_worker')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.original = self.root/'original'
        case = self.original/'case'
        for name in ('input', 'config', 'dependencies'):
            (case/name).mkdir(parents=True)
        (case/'input/old.dsc').write_bytes(b'original dsc')
        (case/'input/old.tar').write_bytes(b'original attachment')
        (case/'config/config').write_bytes(b'frozen config')
        (case/'config/lock').write_bytes(b'frozen dependencies')
        (case/'dependencies/package.deb').write_bytes(b'frozen deb')
        manifest = {'case_id': DIGEST, 'build': {'architecture': 'aarch64', 'jobs': 2,
            'timeout_seconds': 3600, 'recipe': 'input/candidate.dsc'},
            'expected_artifacts': {'binary': ['r-cran-digest_*_arm64.deb'],
                                   'source': ['r-cran-digest_*.dsc']}}
        (case/'manifest.json').write_text(json.dumps(manifest))
        (self.original/'run.sh').write_text('#!/bin/bash\nexit 0\n')
        self.job = self.root/'job'
        (self.job/'input').mkdir(parents=True)
        (self.job/'input/candidate.tar').write_bytes(b'candidate attachment')
        (self.job/'input/candidate.dsc').write_text('Format: 3.0 (native)\nChecksums-Sha256:\n '+
            digest(self.job/'input/candidate.tar')+' 20 candidate.tar\n')
        sources = [{'name': p.name, 'bytes': p.stat().st_size, 'sha256': digest(p)}
                   for p in sorted((self.job/'input').iterdir())]
        self.request = {'schema': 'evident-vm-request-v1', 'attempt_id': '1'*32,
            'case_id': DIGEST, 'round': 1, 'candidate_hash': 'a'*64,
            'dsc_sha256': digest(self.job/'input/candidate.dsc'), 'source_files': sources,
            'serial_root': str(self.root/'serial'), 'expected_vm_uuid': VM,
            'expected_engine_id': ENGINE, 'route': {'kind': 'digest',
                'root': str(self.original), 'case_relative': 'case',
                'script': str(self.original/'run.sh'),
                'script_sha256': digest(self.original/'run.sh'),
                'image_id': IMAGE, 'image_tag': None,
                'global_lock': str(self.root/'global.lock'),
                'frozen_files': [dict(inventory(self.original)[-1])],
                'case_inventory': inventory(case)}}
        # Explicit root script identity, independently enumerated case files.
        self.request['route']['frozen_files'] = [{'path': 'run.sh',
            'bytes': (self.original/'run.sh').stat().st_size,
            'sha256': digest(self.original/'run.sh')}]
        self.executor = FakeExecutor()

    def execute(self):
        return self.worker().execute(self.request, self.job, executor=self.executor)

    def test_copies_full_case_and_preserves_original_and_full_logs(self):
        before = inventory(self.original)
        result = self.execute()
        self.assertEqual('passed', result['status'])
        self.assertEqual(before, inventory(self.original))
        self.assertFalse((self.job/'case/input/old.dsc').exists())
        self.assertEqual(b'candidate attachment', (self.job/'case/input/candidate.tar').read_bytes())
        self.assertIn('--input', self.executor.calls[0])
        self.assertEqual(str(self.job/'case'), self.executor.calls[0][-2])
        self.assertIn(b'complete stderr', (self.job/'build.log').read_bytes())
        self.assertIn(b'full validator build log', (self.job/'build.log').read_bytes())
        self.assertEqual('local', result['source'])
        self.assertTrue(result['files'])
        self.assertEqual('completed', json.loads((self.root/'serial/active.json').read_text())['state'])

    def test_identity_image_old_output_missing_attachment_and_frozen_mutation_fail_closed(self):
        for kind in ('image', 'old_output', 'missing', 'script', 'case', 'identity'):
            with self.subTest(kind=kind):
                self.setUp()
                if kind == 'image': self.executor.actual_image = 'sha256:'+'0'*64
                elif kind == 'old_output': (self.job/'output').mkdir()
                elif kind == 'missing': (self.job/'input/candidate.tar').unlink()
                elif kind == 'script': (self.original/'run.sh').write_text('changed')
                elif kind == 'case': (self.original/'case/config/config').write_text('changed')
                elif kind == 'identity': self.request['expected_engine_id'] = 'other'
                result = self.execute()
                self.assertNotEqual('passed', result['status'])
                self.assertEqual([], self.executor.calls)

    def test_generic_exit_one_is_unknown_and_does_not_authorize_source_feedback(self):
        self.executor.build_exit = 1
        self.executor.result.update(status='failed', build_exit_code=1, artifact_validation_passed=False)
        result = self.execute()
        self.assertEqual('unknown_failure', result['status'])
        self.assertEqual(1, result['build_exit_code'])
        self.assertFalse(result['actionable'])

    def test_timeout_and_original_mutation_and_orphan_claim_never_open_next_job(self):
        for kind in ('timeout', 'mutation', 'crash', 'orphan', 'process', 'container'):
            with self.subTest(kind=kind):
                self.setUp()
                if kind == 'timeout': self.executor.build_exit = 124
                elif kind == 'mutation':
                    self.executor.mutate = lambda: (self.original/'case/config/config').write_text('changed')
                elif kind == 'crash': self.executor.crash = True
                elif kind == 'orphan':
                    state = self.root/'serial'; state.mkdir()
                    (state/'active.json').write_text(json.dumps({'state': 'running', 'attempt_id': '2'*32}))
                elif kind == 'process': self.executor.processes = [{'pid': 123, 'start_token': '9'}]
                else: self.executor.containers = [{'Id': 'other', 'State': {'Running': True}}]
                result = self.execute()
                self.assertNotEqual('passed', result['status'])
                self.assertFalse(result['actionable'])
                if kind in ('timeout', 'mutation', 'crash'):
                    self.assertEqual('running', json.loads((self.root/'serial/active.json').read_text())['state'])

    def test_extra_upload_and_path_traversal_are_rejected(self):
        (self.job/'input/unlisted').write_bytes(b'extra')
        self.assertNotEqual('passed', self.execute()['status'])
        self.assertEqual([], self.executor.calls)

    def test_dsc_declared_attachment_must_match_complete_upload(self):
        dsc = self.job/'input/candidate.dsc'
        dsc.write_text(dsc.read_text().replace('candidate.tar', 'undeclared-missing.tar'))
        self.request['dsc_sha256'] = digest(dsc)
        next(x for x in self.request['source_files'] if x['name'] == 'candidate.dsc').update(
            bytes=dsc.stat().st_size, sha256=digest(dsc))
        result = self.execute()
        self.assertFalse(result['input_verified'])
        self.assertEqual([], self.executor.calls)

    def test_probe_reports_busy_environment_without_preparing_or_claiming_job(self):
        self.executor.processes = [{'pid': 123, 'start_token': '456'}]
        result = self.worker().probe_request(self.request, executor=self.executor)
        self.assertEqual([{'pid': 123, 'start_token': '456'}], result['processes'])
        self.assertTrue(result['complete'])
        self.assertFalse((self.root/'serial').exists())
        self.assertEqual([], self.executor.calls)

    def test_completed_candidate_cannot_be_run_again_under_new_attempt(self):
        self.assertEqual('passed', self.execute()['status'])
        self.job = self.root/'second-job'
        (self.job/'input').mkdir(parents=True)
        for p in (self.root/'job/input').iterdir():
            (self.job/'input'/p.name).write_bytes(p.read_bytes())
        self.request['attempt_id'] = '3'*32
        calls = len(self.executor.calls)
        result = self.execute()
        self.assertFalse(result['actionable'])
        self.assertEqual(calls, len(self.executor.calls))

    def test_real_validator_diagnostics_and_compiler_error_produce_source_feedback(self):
        self.executor.build_exit = 1
        self.executor.result.update(status='failed', build_exit_code=1, artifact_validation_passed=False)
        self.executor.diagnostics.update(status='failed')
        self.executor.diagnostics['execution']['stage'] = 'package_build'
        self.executor.validator_log = b'crc32c.cc: fatal error: xmmintrin.h: No such file or directory\n'
        result = self.execute()
        self.assertEqual('source_failure', result['status'])
        self.assertTrue(result['actionable'])
        self.assertEqual('package_build', result['validator_stage'])

    def test_completed_claim_cannot_outlive_missing_receipt_evidence(self):
        self.assertEqual('passed', self.execute()['status'])
        (self.job/'receipt.json').unlink()
        self.job = self.root/'next-job'
        (self.job/'input').mkdir(parents=True)
        for p in (self.root/'job/input').iterdir():
            (self.job/'input'/p.name).write_bytes(p.read_bytes())
        self.request.update(attempt_id='4'*32, candidate_hash='b'*64)
        calls = len(self.executor.calls)
        self.assertFalse(self.execute()['actionable'])
        self.assertEqual(calls, len(self.executor.calls))

    def test_probe_recognizes_transferred_worker_filename_with_process_start_token(self):
        worker = self.worker()
        proc = self.root/'proc'; (proc/'123').mkdir(parents=True)
        (proc/'123/cmdline').write_bytes(b'python3\x00/opt/buildbench-results/runner-vm-v1/a/worker.py\x00')
        (proc/'123/stat').write_text('123 (python3) S '+'0 '*18+'999 0 0\n')
        (proc/'999999').mkdir()
        (proc/'999999/cmdline').write_bytes(b'python3\x00-c\x00inert probe fixture\x00')
        (proc/'999999/stat').write_text('999999 (python3) S '+'0 '*18+'1000 0 0\n')
        (proc/'sys/kernel/random').mkdir(parents=True)
        (proc/'sys/kernel/random/boot_id').write_text('fixture')
        sysdir = self.root/'sys/class/dmi/id'; sysdir.mkdir(parents=True)
        (sysdir/'product_uuid').write_text(VM)
        real_path = pathlib.Path
        def mapped(value):
            value = str(value)
            if value == '/proc' or value.startswith('/proc/'):
                return proc/value.removeprefix('/proc').lstrip('/')
            if value.startswith('/sys/'):
                return self.root/value.lstrip('/')
            return real_path(value)
        executor = worker.Executor()
        def read(argv):
            return json.dumps({'ID': ENGINE}) if 'info' in argv else ''
        with patch.object(worker, 'Path', mapped), patch.object(worker.sys, 'platform', 'linux'), \
                patch.object(worker.os, 'getpid', return_value=999999), \
                patch.object(worker.os, 'readlink', return_value='/usr/bin/python3'), \
                patch.object(executor, '_read', side_effect=read):
            result = executor.probe()
        self.assertEqual([123], [p['pid'] for p in result['processes']])
        self.assertEqual('999', result['processes'][0]['start_token'])

    def core_route(self):
        case = self.original/'case'
        manifest = json.loads((case/'manifest.json').read_text())
        manifest['case_id'] = CORE
        manifest['build'].update(architecture='x86_64', timeout_seconds=14400)
        manifest['expected_artifacts'] = {'binary': ['libbpp-core-dev_*_amd64.deb'],
                                          'source': ['libbpp-core_*.dsc']}
        (case/'manifest.json').write_text(json.dumps(manifest))
        script = self.original/'run-native-amd64-composite-build-v1.sh'
        script.write_text('#!/bin/bash\nexit 0\n')
        verifier = self.original/'verify.py'; verifier.write_text('# fixture verifier\n')
        proof = self.original/'proof.json'
        proof.write_text(json.dumps({'status': 'local_native_x86_probe_qualification_accepted',
            'vm_uuid': VM, 'engine_id': ENGINE, 'runtime_id': CORE_IMAGE, 'boot_id': 'fixture',
            'verified_file_count': 304, 'official_gate': 'unmet'}))
        self.request['case_id'] = CORE
        self.request['route'].update(kind='core', script=str(script), script_sha256=digest(script),
            image_id=CORE_IMAGE, image_tag='buildbench-validator-runtime:local-development-v1',
            case_inventory=inventory(case), native_proof={'path': str(proof), 'sha256': digest(proof),
                'verifier_path': str(verifier), 'verifier_sha256': digest(verifier)})
        self.executor.actual_image = CORE_IMAGE
        self.executor.result['case_id'] = CORE
        self.executor.diagnostics['case_id'] = CORE
        self.executor.artifact_names = ['libbpp-core-dev_1_amd64.deb', 'libbpp-core_1.dsc']
        return proof

    def test_core_uses_full_case_contract_and_package_14400_budget_with_native_proof(self):
        self.core_route()
        result = self.execute()
        self.assertEqual('passed', result['status'])
        self.assertEqual([300, 15000], self.executor.budgets)
        self.assertEqual(['--case', CORE, '--input', str(self.job/'case'), '--check'],
                         self.executor.calls[0][2:])
        self.assertEqual(['--case', CORE, '--input', str(self.job/'case'), '--output', str(self.job/'output')],
                         self.executor.calls[1][2:])

    def test_core_rejects_wrong_architecture(self):
        self.core_route()
        case = self.original/'case'
        manifest = json.loads((case/'manifest.json').read_text())
        manifest['build']['architecture'] = 'aarch64'
        (case/'manifest.json').write_text(json.dumps(manifest))
        self.request['route']['case_inventory'] = inventory(case)
        self.assertFalse(self.execute()['actionable'])
        self.assertEqual([], self.executor.calls)

    def test_core_proof_must_remain_unchanged_after_build(self):
        proof = self.core_route()
        self.executor.mutate = lambda: proof.write_text('changed proof')
        result = self.execute()
        self.assertFalse(result['actionable'])
        self.assertEqual('running', json.loads((self.root/'serial/active.json').read_text())['state'])

    def test_live_outer_transport_log_is_not_immutable_acceptance_evidence(self):
        transport = self.job/'transport.log'
        transport.write_bytes(b'outer process starting\n')
        result = self.execute()
        with transport.open('ab') as stream:
            stream.write(b'outer CLI final status after receipt fsync\n')
        self.assertEqual('passed', result['status'])
        self.assertNotIn('transport.log', [r['path'] for r in result['files']])
        for row in result['files']:
            self.assertEqual(row['sha256'], digest(self.job/row['path']))

    def test_missing_real_validator_log_or_captured_stream_never_counts_as_passed(self):
        for name in ('output/build.log', 'build.stdout.log', 'build.stderr.log'):
            with self.subTest(name=name):
                self.setUp()
                self.executor.mutate = lambda: (self.job/name).unlink()
                result = self.execute()
                self.assertFalse(result['actionable'])
                self.assertFalse(result['log_complete'])
                self.assertEqual('running', json.loads((self.root/'serial/active.json').read_text())['state'])

    def test_explicit_recovery_completes_only_a_terminal_matching_claim_after_idle_audit(self):
        self.executor.build_exit = 124
        self.executor.result.update(build_exit_code=124, status='failed', timed_out=True)
        receipt = self.execute()
        self.assertEqual('timed_out', receipt['status'])
        result = self.worker().recover_request(self.request, self.job, executor=self.executor)
        self.assertEqual('completed', result['state'])
        self.assertEqual(digest(self.job/'receipt.json'), result['receipt_sha256'])
        self.assertEqual(2, len(self.executor.calls))

    def test_recovery_does_not_clear_no_terminal_crash_or_live_worker(self):
        self.executor.crash = True
        self.execute()
        self.assertTrue(hasattr(self.worker(), 'recover_request'), 'Explicit audited recovery required')
        with self.assertRaises(Exception):
            self.worker().recover_request(self.request, self.job, executor=self.executor)
        self.assertEqual('running', json.loads((self.root/'serial/active.json').read_text())['state'])

    def test_recovery_is_idempotent_for_same_completed_receipt_and_fresh_idle_probe(self):
        self.execute()
        first = self.worker().recover_request(self.request, self.job, executor=self.executor)
        second = self.worker().recover_request(self.request, self.job, executor=self.executor)
        self.assertEqual(first['receipt_sha256'], second['receipt_sha256'])
        self.assertEqual(2, len(self.executor.calls))

    def test_recovery_refuses_matching_live_pid_start_token_even_with_terminal_receipt(self):
        self.executor.build_exit = 124
        self.executor.result.update(build_exit_code=124, status='failed', timed_out=True)
        self.execute()
        active = json.loads((self.root/'serial/active.json').read_text())
        self.executor.process_state = lambda pid: active['process_start_token']
        with self.assertRaisesRegex(Exception, 'still alive'):
            self.worker().recover_request(self.request, self.job, executor=self.executor)
        self.assertEqual('running', json.loads((self.root/'serial/active.json').read_text())['state'])


class ProcessProbeFixtures(unittest.TestCase):
    """Only inert proc snapshots; never inspect host processes or Docker."""
    def fixture(self, root):
        worker = importlib.import_module('tools.evident_eval.vm_worker')
        command = ['/usr/bin/python3', '-I', '-B', '/opt/frozen/worker.py', '--probe', '/opt/frozen/request.json']
        rows = {
            300: (200, '30', '/usr/bin/python3.10', command),
            200: (100, '20', '/usr/bin/sudo', ['/usr/bin/sudo', '-n', *command]),
            100: (1, '10', '/usr/bin/dash', ['/bin/sh', '-c', 'launcher']),
            400: (100, '40', '/usr/bin/python3.10', command),
            500: (100, '50', '/usr/bin/sudo', ['/usr/bin/sudo', '-n', *command]),
        }
        def write(pid, value):
            parent, token, executable, argv = value; path = root/str(pid); path.mkdir(exist_ok=True)
            fields = ['S', str(parent), *(['0']*17), token]
            (path/'stat').write_text(str(pid)+' (fixture) '+' '.join(fields), encoding='utf-8')
            (path/'cmdline').write_bytes(b'\0'.join(x.encode() for x in argv)+b'\0')
        for pid, value in rows.items():
            write(pid, value)
        def readlink(path):
            return rows[int(pathlib.Path(path).parent.name)][2]
        return worker, rows, write, readlink

    def test_probe_excludes_only_its_verified_sudo_launcher_ancestor(self):
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = pathlib.Path(tmp); worker, rows, write, readlink = self.fixture(root)
            with patch.object(worker.os, 'readlink', side_effect=readlink):
                value = worker.Executor().process_inventory(root, pid=300)
            self.assertEqual({row['pid'] for row in value}, {400, 500})

    def test_unverified_ancestor_still_blocks_and_worker_ancestor_is_never_hidden(self):
        for kind in ('different-command', 'non-sudo-worker', 'impossible-start-order'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                root = pathlib.Path(tmp); worker, rows, write, readlink = self.fixture(root)
                parent, token, executable, argv = rows[200]
                if kind == 'different-command':
                    argv = [*argv[:-1], '/opt/other/request.json']
                elif kind == 'non-sudo-worker':
                    executable = '/usr/bin/python3.10'; argv = rows[300][3]
                else:
                    token = '31'
                rows[200] = (parent, token, executable, argv); write(200, rows[200])
                with patch.object(worker.os, 'readlink', side_effect=readlink):
                    value = worker.Executor().process_inventory(root, pid=300)
                self.assertIn(200, {row['pid'] for row in value})


if __name__ == '__main__':
    unittest.main()
