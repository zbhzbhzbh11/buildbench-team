"""Offline host-driver fixtures. No VM, credential discovery or model requests."""
import importlib
import importlib.util
import contextlib
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    return {'path': str(path), 'sha256': sha(path)}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


class ExperimentTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_experiment'),
                             'host-only experiment driver is missing')
        return importlib.import_module('tools.evident_eval.vm_experiment')

    def test_explicit_request_and_feedback_boundaries_exist(self):
        module = self.module()
        self.assertTrue(callable(module.request_for))
        self.assertTrue(callable(module.guest_feedback_bundle))

    def feedback_fixture(self, root):
        ws = root/'host/workspace'
        guest = '/opt/buildbench-results/runner-vm-v1/sessions/fixture/jobs/old/workspace'
        output = ws/'independent-final-workspace/output'
        build = output/'vm-fixture'
        build.mkdir(parents=True)
        log = build/'build.log'; log.write_bytes(b'complete synthetic build failure\n')
        artifact = build/'artifacts/a.deb'; artifact.parent.mkdir()
        artifact.write_bytes(b'synthetic artifact bytes')
        exit_ref = write(ws/'agent-process-receipt.json', {'exit_code': 0, 'cleanup_error': None})
        quality_ref = write(ws/'output/local-quality.json', {'schema': 'evident-local-quality-v1',
            'review': {'status': 'clean', 'net_modified': True}})
        raw_request = {'schema': 'evident-vm-request-v1', 'candidate_hash': 'c'*64,
                       'immutable_note': str(ws/'raw-placeholder')}
        raw_ref = write(build/'request.json', raw_request)
        raw_receipt = {'schema': 'evident-vm-receipt-v1', 'candidate_hash': 'c'*64,
                       'log': 'build.log', 'immutable_note': str(ws/'raw-placeholder')}
        receipt_ref = write(build/'receipt.json', raw_receipt)
        write(output/'vm-intent.json', raw_request)
        launch_ref = write(build/'launch.json', {'candidate_hash': 'c'*64,
                                                'official_environment': False})
        feedback = {'schema': 'evident-local-feedback-v1', 'case_id': 'fixture-case', 'round': 1,
            'candidate_hash': 'c'*64, 'status': 'build_failed', 'phase': 'build', 'actionable': True,
            'log_path': str(log), 'log_sha256': sha(log), 'log_complete': True,
            'artifact_dir': str(artifact.parent),
            'artifacts': [{'name': artifact.name, 'bytes': artifact.stat().st_size, 'sha256': sha(artifact)}],
            'vm_request_evidence': raw_ref, 'vm_receipt_evidence': receipt_ref,
            'agent_exit_evidence': exit_ref, 'quality_evidence': quality_ref,
            'launch_evidence': launch_ref}
        build_ref = write(build/'feedback.json', feedback)
        value = {**feedback, 'build_evidence': build_ref}
        write(ws/'output/local-build-feedback.json', value)
        write(ws/'output/local-build-intent.json', {'agent_exit_evidence': exit_ref,
                                                  'candidate_hash': 'c'*64})
        write(ws/'independent-final-workspace/input/delivered-source.json',
              {'dsc': str(ws/'output/agent-delivery/a.dsc'), 'dsc_sha256': 'd'*64})
        # These are deliberately outside the upload scope.
        write(ws/'output/host-secret.json', {'never_upload': True})
        write(ws/'independent-final-workspace/work/repo/untouchable.json', {'source': True})
        row = {'case_id': 'fixture-case', 'round': 1, 'workspace': str(ws),
            'vm_guest_workspace': guest, 'status': 'delivered', 'validation': value,
            'quality_evidence': quality_ref, 'delivery': {'dsc': str(ws/'output/agent-delivery/a.dsc')}}
        return row, ws, guest, build

    def test_feedback_rebases_derived_paths_and_refreshes_hashes_in_dependency_order(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = Path(tmp)
            row, ws, guest, build = self.feedback_fixture(root)
            before = {p: p.read_bytes() for p in ws.rglob('*') if p.is_file()}
            bundle = module.guest_feedback_bundle(row, root/'feedback-stage')
            staged = Path(bundle['stage_dir'])
            mapped = bundle['row']
            self.assertEqual(bundle['workspace'], guest)
            self.assertEqual(mapped['workspace'], guest)
            self.assertEqual(mapped['validation']['log_path'], guest+'/independent-final-workspace/output/vm-fixture/build.log')
            derived = read(staged/'output/local-build-feedback.json')
            proof = staged/'independent-final-workspace/output/vm-fixture/feedback.json'
            self.assertEqual(derived['build_evidence']['sha256'], sha(proof))
            self.assertEqual(mapped['validation']['build_evidence']['sha256'], sha(proof))
            self.assertEqual(read(proof)['log_path'], mapped['validation']['log_path'])
            self.assertEqual(mapped['validation']['log_sha256'], sha(build/'build.log'))
            self.assertEqual(mapped['quality_evidence']['sha256'], sha(staged/'output/local-quality.json'))
            names = {item['path'] for item in bundle['files']}
            self.assertNotIn('output/host-secret.json', names)
            self.assertNotIn('independent-final-workspace/work/repo/untouchable.json', names)
            for item in bundle['files']:
                self.assertEqual(item['sha256'], sha(staged/item['path']))
                self.assertEqual(item['bytes'], (staged/item['path']).stat().st_size)
            for path, data in before.items():
                self.assertEqual(path.read_bytes(), data)

    def test_feedback_keeps_raw_vm_request_receipt_and_intent_bytes_immutable(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = Path(tmp); row, ws, guest, build = self.feedback_fixture(root)
            bundle = module.guest_feedback_bundle(row, root/'stage')
            stage = Path(bundle['stage_dir'])
            for name in ('request.json', 'receipt.json'):
                self.assertEqual((stage/'independent-final-workspace/output/vm-fixture'/name).read_bytes(),
                                 (build/name).read_bytes())
            self.assertEqual((stage/'independent-final-workspace/output/vm-intent.json').read_bytes(),
                             (ws/'independent-final-workspace/output/vm-intent.json').read_bytes())
            self.assertEqual(bundle['row']['validation']['vm_receipt_evidence']['sha256'], sha(build/'receipt.json'))

    def test_feedback_preserves_every_raw_receipt_file_including_noncanonical_json_and_lists(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = Path(tmp); row, ws, guest, build = self.feedback_fixture(root)
            result = build/'build-result.json'
            result.write_bytes(('{\r\n  "unknown_format" : "'+str(ws).replace('\\', '/')+
                                '/original", "values" : [1, 2] }\r\n').encode('utf-8'))
            before = build/'original-before.json'
            before.write_bytes(b'[\r\n {"name" : "raw list evidence"},  7\r\n]\r\n')
            receipt = read(build/'receipt.json')
            receipt['files'] = [{'path': path.name, 'bytes': path.stat().st_size,
                                 'sha256': sha(path), 'mode': 0o644} for path in (result, before)]
            receipt_ref = write(build/'receipt.json', receipt)
            row['validation']['vm_receipt_evidence'] = receipt_ref
            proof = read(build/'feedback.json'); proof['vm_receipt_evidence'] = receipt_ref
            row['validation']['build_evidence'] = write(build/'feedback.json', proof)
            write(ws/'output/local-build-feedback.json', row['validation'])
            immutable = {path.name: path.read_bytes() for path in (result, before, build/'receipt.json')}
            bundle = module.guest_feedback_bundle(row, root/'stage')
            staged = Path(bundle['stage_dir'])/'independent-final-workspace/output/vm-fixture'
            for name, data in immutable.items():
                self.assertEqual((staged/name).read_bytes(), data)
            for ref in read(staged/'receipt.json')['files']:
                self.assertEqual(ref['sha256'], sha(staged/ref['path']))
                self.assertEqual(ref['bytes'], (staged/ref['path']).stat().st_size)
            self.assertEqual(bundle['row']['validation']['vm_receipt_evidence']['sha256'], sha(staged/'receipt.json'))
            result.write_bytes(b'{"changed":"after raw receipt"}')
            with self.assertRaises(ValueError):
                module.guest_feedback_bundle(row, root/'stage-after-tamper')

    def test_feedback_refuses_changed_original_evidence(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = Path(tmp); row, ws, guest, build = self.feedback_fixture(root)
            (build/'build.log').write_bytes(b'tampered after receipt')
            with self.assertRaises(ValueError):
                module.guest_feedback_bundle(row, root/'stage')

    def test_third_round_reuses_first_round_feedback_stage_without_mutating_old_bytes(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = Path(tmp)
            first, _, _, _ = self.feedback_fixture(root/'round-1')
            second, _, _, _ = self.feedback_fixture(root/'round-2')
            second['round'] = 2
            second['vm_guest_workspace'] = second['vm_guest_workspace'].replace('/old/', '/second/')
            driver = module.Experiment.__new__(module.Experiment); driver.run_dir = root/'run'; driver.config = {}
            installed = []
            class InertLink:
                def install_feedback(self, bundle):
                    installed.append(bundle)
            old = driver.previous([first], InertLink())
            first_stage = Path(installed[0]['stage_dir'])
            old_bytes = {p: p.read_bytes() for p in first_stage.rglob('*') if p.is_file()}
            third = driver.previous([first, second], InertLink())
            self.assertEqual(third['rows'][0], old['rows'][0])
            self.assertEqual(len(third['rows']), 2)
            self.assertEqual(third['workspace'], second['vm_guest_workspace'])
            for path, data in old_bytes.items():
                self.assertEqual(path.read_bytes(), data)

    def request_fixture(self):
        module = self.module()
        from tools.evident_eval.vm_authority import bound_config_sha256
        config = {'agent_package': 'D:/public/agent.zip', 'package_sha256': 'a'*64,
                  'source_archive': 'D:/public/source.zip', 'source_archive_sha256': 'b'*64,
                  'case_manifest': 'D:/public/cases.json', 'case_manifest_sha256': 'c'*64,
                  'vm_runner': {'serial_root': '/opt/buildbench-results/runner-vm-v1-serial'},
                  'vm_authority': {'refreeze_path': 'D:/freeze.json', 'refreeze_sha256': 'f'*64}}
        guest = '/opt/buildbench-results/runner-vm-v1/sessions/fixture'
        stage = {'config_path': guest+'/staged/data/run-config.json', 'config_sha256': 'd'*64,
                 'runner_root': guest+'/staged/runner', 'runner_files': [
                     {'path': 'tools/evident_eval/vm_agent.py', 'bytes': 1, 'sha256': 'e'*64}]}
        for name, key in (('agent_package', 'package_sha256'), ('source_archive', 'source_archive_sha256'),
                          ('case_manifest', 'case_manifest_sha256')):
            stage[name] = {'path': guest+'/staged/data/'+Path(config[name]).name, 'sha256': config[key]}
        case = {'case_id': module.DIGEST, 'package': 'fixture'}
        binding = {'session_id': '0'*32, 'config_sha256': bound_config_sha256(config),
                   'package_sha256': 'a'*64, 'case_id': module.DIGEST, 'round': 1}
        return config, stage, case, binding

    def test_request_has_exact_config_bytes_hash_and_explicit_public_path_mapping(self):
        module = self.module(); config, stage, case, binding = self.request_fixture()
        request = module.request_for(config, stage, case, 1, binding, 'http://127.0.0.1:41234',
                                     {'rows': []}, '1'*32)
        self.assertEqual(request['config_sha256'], stage['config_sha256'])
        self.assertEqual(request['config_binding_sha256'], binding['config_sha256'])
        self.assertEqual(request['config_path'], stage['config_path'])
        self.assertEqual(request['broker'], {'url': 'http://127.0.0.1:41234', 'binding': binding})
        self.assertEqual(request['global_lock'], module.GLOBAL_LOCK)
        self.assertEqual({x['host']: x['guest'] for x in request['path_mapping']},
                         {config[name]: stage[name]['path'] for name in
                          ('agent_package', 'source_archive', 'case_manifest')})
        self.assertFalse({'token', 'credential', 'secret'} & set(request))
        self.assertEqual(request['previous'], {'rows': []})

    def test_request_refuses_staged_input_drift_or_incomplete_prior_round_history(self):
        module = self.module(); config, stage, case, binding = self.request_fixture()
        stage['source_archive']['sha256'] = '0'*64
        with self.assertRaises(ValueError):
            module.request_for(config, stage, case, 1, binding, 'http://127.0.0.1:1', {'rows': []}, '1'*32)
        stage['source_archive']['sha256'] = config['source_archive_sha256']
        with self.assertRaises(ValueError):
            module.request_for(config, stage, case, 2, binding, 'http://127.0.0.1:1', {'rows': []}, '1'*32)
        stage.pop('config_sha256')
        with self.assertRaises(ValueError):
            module.request_for(config, stage, case, 1, binding, 'http://127.0.0.1:1', {'rows': []}, '1'*32)

    def inert_driver(self, root, results):
        module = self.module(); driver = module.Experiment.__new__(module.Experiment)
        driver.run_dir = root
        driver.config = {'case_ids': [module.DIGEST, module.CORE]}
        book = {'cases': {module.DIGEST: [], module.CORE: []}}
        events = []
        driver.book = lambda: book
        driver.status = lambda phase, **fields: events.append(('status', phase, fields))
        def persist(row):
            rows = book['cases'][row['case_id']]
            old = next((x for x in rows if x['round'] == row['round']), None)
            if old is None:
                rows.append(row)
            else:
                rows[rows.index(old)] = row
        driver.persist_row = persist
        def launch(cid, number, prior):
            events.append(('launch', cid, number))
            row = {'case_id': cid, 'round': number, 'status': 'delivered',
                   'quality': {'status': 'clean', 'net_modified': True},
                   'delivery': {'roundtrip_inventory_sha256': str(number)*64}}
            persist(row)
            return row
        driver.launch = launch
        def validate(run, cid, number):
            events.append(('build', cid, number))
            row = book['cases'][cid][-1]
            status = results[cid][number-1]
            row['validation'] = {'status': status,
                'actionable': status == 'build_failed', 'phase': 'build'}
            row['status'] = 'succeeded' if status == 'success' else 'delivered'
            return row
        return driver, book, events, validate

    def test_digest_completes_up_to_three_rounds_before_core_and_earliest_pass_stops(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = Path(tmp)
            driver, book, events, validate = self.inert_driver(root, {
                module.DIGEST: ['build_failed', 'build_failed', 'success'], module.CORE: ['success']})
            with patch.object(module.local, 'validate_case', side_effect=validate), \
                 patch.object(module.local, 'select_final', side_effect=lambda _: events.append(('select',)) or {'selected': True}), \
                 patch.object(module.local, 'prepare_final_upload', side_effect=lambda _: events.append(('bundle',)) or {'ready': True}):
                result = driver.run()
            work = [x for x in events if x[0] in ('launch', 'build', 'select', 'bundle')]
            self.assertEqual(work, [('launch', module.DIGEST, 1), ('build', module.DIGEST, 1),
                ('launch', module.DIGEST, 2), ('build', module.DIGEST, 2),
                ('launch', module.DIGEST, 3), ('build', module.DIGEST, 3),
                ('launch', module.CORE, 1), ('build', module.CORE, 1), ('select',), ('bundle',)])
            self.assertEqual(result['website_submission'], 'not_started')

    def test_unchanged_and_explicit_rejection_skip_build_and_model_replay(self):
        module = self.module()
        for quality in ({'status': 'clean', 'net_modified': False},
                        {'status': 'rejected', 'net_modified': True}):
            with self.subTest(quality=quality), tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                driver, book, events, validate = self.inert_driver(Path(tmp), {
                    module.DIGEST: [], module.CORE: ['success']})
                book['cases'][module.DIGEST].append({'case_id': module.DIGEST, 'round': 1,
                                                   'status': 'delivered', 'quality': quality})
                with patch.object(module.local, 'validate_case', side_effect=validate), \
                     patch.object(module.local, 'select_final', return_value={}), \
                     patch.object(module.local, 'prepare_final_upload', return_value={}):
                    driver.run()
                self.assertFalse(any(x[0] in ('launch', 'build') and x[1] == module.DIGEST for x in events))
                self.assertIn(book['cases'][module.DIGEST][-1]['status'], ('unchanged', 'quality_rejected'))

    def test_environment_failure_pauses_case_without_agent_retry_and_core_can_finish(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            driver, book, events, validate = self.inert_driver(Path(tmp), {
                module.DIGEST: ['environment_error'], module.CORE: ['success']})
            with patch.object(module.local, 'validate_case', side_effect=validate), \
                 patch.object(module.local, 'select_final', return_value={}), \
                 patch.object(module.local, 'prepare_final_upload', return_value={}):
                result = driver.run()
            self.assertEqual(result['paused_cases'], [module.DIGEST])
            self.assertEqual([x for x in events if x[0] == 'launch'],
                             [('launch', module.DIGEST, 1), ('launch', module.CORE, 1)])

    def test_three_source_failures_stop_at_cap_and_running_claim_blocks_all_launches(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            driver, book, events, validate = self.inert_driver(Path(tmp), {
                module.DIGEST: ['build_failed']*3, module.CORE: ['build_failed']*3})
            with patch.object(module.local, 'validate_case', side_effect=validate), \
                 patch.object(module.local, 'select_final', return_value={}), \
                 patch.object(module.local, 'prepare_final_upload', return_value={}):
                driver.run()
            self.assertEqual(len([x for x in events if x[0] == 'launch']), 6)
            self.assertTrue(all(x[2] <= 3 for x in events if x[0] == 'launch'))
            book['cases'][module.DIGEST][-1]['status'] = 'running'
            events.clear()
            with self.assertRaisesRegex(ValueError, 'no_model_replay'):
                driver.run()
            self.assertFalse(any(x[0] == 'launch' for x in events))

    def test_launch_existing_intent_fails_before_credential_lookup(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            driver = module.Experiment.__new__(module.Experiment)
            driver.run_dir = Path(tmp); driver.config = {}
            class ForbiddenRuntime:
                def credentials(self, config):
                    raise AssertionError('credential discovery forbidden in fixture')
            driver.runtime = ForbiddenRuntime()
            root, intent, download = driver.paths(module.DIGEST, 1)
            write(intent, {'durable_launch_intent': True})
            with patch.object(module.platform, 'require_price_window'), \
                 self.assertRaisesRegex(ValueError, 'intent_exists_no_model_replay'):
                driver.launch(module.DIGEST, 1, [])

    def launch_fixture(self, root):
        module = self.module(); config, stage, case, binding = self.request_fixture()
        config.update(case_ids=[module.DIGEST, module.CORE], vm_original_trees={
            module.DIGEST: '7'*64, module.CORE: '8'*64})
        stage['remote_root'] = '/opt/buildbench-results/runner-vm-v1/sessions/fixture'
        events = []; seen = {}
        driver = module.Experiment.__new__(module.Experiment)
        driver.run_dir = root; driver.config = config; driver.stage = stage
        driver.public_admission = lambda: events.append(('public-admission',))
        driver.cases = {module.DIGEST: case, module.CORE: {'case_id': module.CORE}}
        driver.status = lambda phase, **fields: events.append(('status', phase))
        class FakeBroker:
            def summary(self):
                return {'spent_cny': 0, 'reserved_cny': 0, 'http_calls': 0}
            def server(self):
                raise AssertionError('real HTTP server forbidden in fixture')
        class FakeGuard:
            @contextlib.contextmanager
            def claim(self, identity):
                seen['claim'] = identity
                class Lease:
                    def complete(self, *, probe, terminal_evidence):
                        events.append(('complete',))
                        seen['probe'] = probe(identity)
                        self.terminal_evidence = terminal_evidence
                yield Lease()
            def recover(self, identity, *, probe, terminal_evidence):
                events.append(('recover-claim',))
                seen['recover_probe'] = probe(identity)
        class FakeLink:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            @contextlib.contextmanager
            def reverse(self, port):
                self.reverse_port = port
                yield 45678
            def start_agent(self, request, token):
                events.append(('start',))
                seen['request'] = request; seen['token'] = token
                run_root, intent, host_job = driver.paths(module.DIGEST, 1)
                if not intent.is_file():
                    raise AssertionError('durable intent must precede launcher')
                if driver.book()['cases'][module.DIGEST][-1]['status'] != 'running':
                    raise AssertionError('running row must precede launcher')
                self.receipt_calls = 0
                self.raw = {'schema': 'evident-vm-agent-receipt-v1',
                    **{key: request[key] for key in ('attempt_id', 'case_id', 'round', 'config_sha256', 'config_binding_sha256')},
                    'request_sha256': module.digest(request), 'binding': request['broker']['binding'],
                    'vm_uuid': module.VM_UUID, 'engine_id': module.ENGINE,
                    'agent_process': {'exit_code': 0, 'cleanup_error': None},
                    'final_probe': {'complete': True, 'processes': [], 'containers': []}}
                return module.remote_child(stage['remote_root'], 'jobs/'+request['attempt_id']), {'pid': 4321}
            def receipt(self, job):
                self.receipt_calls += 1
                return None if self.receipt_calls == 1 else self.raw
            def fetch_job(self, job, destination, request):
                events.append(('fetch',))
                destination.mkdir(parents=True)
                write(destination/'receipt.json', self.raw)
                write(destination/'host-import.json', {'synthetic_import': True})
                workspace = destination/'workspace'; workspace.mkdir()
                return self.raw, workspace, {'workspace': str(workspace)}
            def install_feedback(self, bundle):
                raise AssertionError('round one cannot install prior feedback')
        link = FakeLink(); guard = FakeGuard(); broker = FakeBroker()
        class FakeRuntime:
            def credentials(self, config):
                events.append(('credentials',))
                return b'fixture-provider-key'
            def live_account(self, config, credential, run):
                return lambda: None
            def broker(self, config, binding, **kwargs):
                seen['broker_binding'] = binding; seen['broker'] = kwargs
                return broker
            def link(self, config, stage):
                return link
            def guard(self):
                return guard
            def monotonic(self):
                return 10
            def sleep(self, seconds):
                events.append(('sleep', seconds))
            def probe(self, link, request, identity):
                from tools.evident_eval.vm_authority import HostProbe
                events.append(('fresh-probe',))
                return HostProbe(identity, (), (), True)
            def recover_guest(self, link, request, job):
                events.append(('recover-guest',))
        driver.runtime = FakeRuntime()
        def finalize(row, workspace, raw, imported, prior):
            events.append(('finalize',))
            row.update(status='delivered', vm_host_import=imported)
            driver.persist_row(row)
            return row
        driver.finalize = finalize
        @contextlib.contextmanager
        def fake_serving(value):
            if value is not broker:
                raise AssertionError('unexpected broker')
            events.append(('serve-fixture',))
            yield 12345
        return driver, events, seen, fake_serving

    def test_launch_claim_binds_request_hash_while_broker_binds_round_source_and_secrets_stay_in_memory(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = Path(tmp); driver, events, seen, server = self.launch_fixture(root)
            with patch.object(module.platform, 'require_price_window'), patch.object(module, 'serving', server):
                row = driver.launch(module.DIGEST, 1, [])
                with self.assertRaisesRegex(ValueError, 'no_model_replay'):
                    driver.launch(module.DIGEST, 1, [])
            request = seen['request']
            self.assertEqual(seen['claim']['candidate_hash'], module.digest(request))
            self.assertEqual(seen['broker']['candidate_hash'], driver.config['vm_original_trees'][module.DIGEST])
            self.assertNotEqual(seen['claim']['candidate_hash'], seen['broker']['candidate_hash'])
            self.assertEqual(request['broker']['url'], 'http://127.0.0.1:45678')
            self.assertEqual(row['round_start_hash'], seen['broker']['candidate_hash'])
            self.assertEqual(len([x for x in events if x[0] == 'start']), 1)
            self.assertEqual(len([x for x in events if x[0] == 'credentials']), 1)
            self.assertLess(events.index(('complete',)), events.index(('finalize',)))
            self.assertEqual(seen['probe'].identity, seen['claim'])
            for path in root.rglob('*'):
                if path.is_file():
                    self.assertNotIn(seen['token'], path.read_bytes())
                    self.assertNotIn(b'fixture-provider-key', path.read_bytes())

    def test_recover_reconciles_old_terminal_without_server_or_new_agent(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = Path(tmp); driver, events, seen, server = self.launch_fixture(root)
            with patch.object(module.platform, 'require_price_window'), patch.object(module, 'serving', server):
                original = driver.launch(module.DIGEST, 1, [])
            events.clear()
            # Byte-level imported workspace checks have their own mirror fixtures;
            # this test isolates the no-launch recovery control path.
            _, _, host_job = driver.paths(module.DIGEST, 1)
            driver.existing_import = lambda link, job, request: (
                read(host_job/'receipt.json'), host_job/'workspace', original['vm_host_import'])
            with patch.object(module, 'serving', side_effect=AssertionError('recovery must not open model RPC')):
                recovered = driver.recover(module.DIGEST, 1)
            self.assertEqual(recovered, original)
            self.assertIn(('recover-guest',), events)
            self.assertIn(('recover-claim',), events)
            self.assertFalse(any(x[0] in ('start', 'serve-fixture', 'finalize') for x in events))

    def git_fixture(self, root):
        module = self.module(); repo = root/'fixture-repo'; repo.mkdir()
        def git(*args):
            return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.PIPE).decode().strip()
        git('init', '--quiet'); git('config', 'core.autocrlf', 'false')
        inventory = []
        for name, data in (
                ('tools/evident_eval/vm_agent.py', b'# inert committed fixture runner\n'),
                ('agents/evident-buildbench/src/architecture.py', b'# inert committed architecture\n')):
            path = repo/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
            inventory.append({'path': name, 'bytes': len(data), 'sha256': sha(path)})
        git('add', '--all')
        git('-c', 'user.name=Offline Fixture', '-c', 'user.email=fixture@example.invalid',
            'commit', '--quiet', '-m', 'inert fixture')
        run = root/'run'; run.mkdir()
        remote = '/opt/buildbench-results/runner-vm-v1/sessions/fixture'
        config = {'code_commit': git('rev-parse', 'HEAD'), 'vm_session_root': remote,
                  'vm_runner_inventory': inventory, 'vm_runner_inventory_sha256': module.digest(inventory)}
        stage = {'remote_root': remote, 'runner_root': remote+'/staged/runner',
                 'runner_files': copy.deepcopy(inventory), 'config_path': remote+'/staged/data/run-config.json'}
        for name, field in (('agent_package', 'package_sha256'), ('source_archive', 'source_archive_sha256'),
                            ('case_manifest', 'case_manifest_sha256')):
            path = run/(name+'.fixture'); path.write_bytes(('public synthetic '+name).encode())
            config[name] = str(path); config[field] = sha(path)
            stage[name] = {'path': remote+'/staged/data/'+path.name, 'sha256': sha(path)}
        def freeze():
            write(run/'run-config.json', config); write(run/'freeze.json', config)
            stage['config_sha256'] = sha(run/'run-config.json')
        freeze()
        return run, repo, config, stage, git, freeze

    def test_public_staging_accepts_only_current_clean_committed_runner_inventory(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            run, repo, config, stage, git, freeze = self.git_fixture(Path(tmp))
            self.assertEqual(module.validate_staging(run, config, stage, repo=repo), sha(run/'run-config.json'))
            (repo/'tools/evident_eval/vm_agent.py').write_bytes(b'# locally edited runner\n')
            with self.assertRaisesRegex(ValueError, 'clean_committed'):
                module.validate_staging(run, config, stage, repo=repo)

    def test_public_staging_rejects_clean_head_drift_and_untracked_python(self):
        module = self.module()
        for kind in ('head-drift', 'untracked-python'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                run, repo, config, stage, git, freeze = self.git_fixture(Path(tmp))
                path = repo/'tools/evident_eval/new_module.py'; path.write_bytes(b'# untracked inert module\n')
                if kind == 'head-drift':
                    git('add', '--all')
                    git('-c', 'user.name=Offline Fixture', '-c', 'user.email=fixture@example.invalid',
                        'commit', '--quiet', '-m', 'later fixture revision')
                with self.assertRaisesRegex(ValueError, 'HEAD_changed|clean_committed'):
                    module.validate_staging(run, config, stage, repo=repo)

    def test_public_staging_rejects_guest_path_inventory_and_committed_blob_drift(self):
        module = self.module()
        for kind in ('session', 'runner-root', 'config-path', 'config-sha', 'config-bytes',
                     'runner-inventory', 'inventory-sha', 'blob-drift'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                run, repo, config, stage, git, freeze = self.git_fixture(Path(tmp))
                if kind == 'session':
                    stage['remote_root'] += '-different'
                elif kind == 'runner-root':
                    stage['runner_root'] += '-different'
                elif kind == 'config-path':
                    stage['config_path'] = stage['remote_root']+'/staged/data/../runner/freeze.json'
                elif kind == 'config-sha':
                    stage['config_sha256'] = '0'*64
                elif kind == 'config-bytes':
                    with (run/'run-config.json').open('ab') as stream:
                        stream.write(b'\n')
                    stage.pop('config_sha256', None)
                elif kind == 'runner-inventory':
                    stage['runner_files'][0]['sha256'] = '0'*64
                elif kind == 'inventory-sha':
                    config['vm_runner_inventory_sha256'] = '0'*64; freeze()
                else:
                    config['vm_runner_inventory'][0]['sha256'] = '0'*64
                    config['vm_runner_inventory_sha256'] = module.digest(config['vm_runner_inventory'])
                    stage['runner_files'] = copy.deepcopy(config['vm_runner_inventory']); freeze()
                with self.assertRaises(ValueError):
                    module.validate_staging(run, config, stage, repo=repo)

    def test_launch_public_admission_failure_precedes_credential_lookup(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            driver, events, seen, server = self.launch_fixture(Path(tmp))
            def deny():
                raise ValueError('synthetic_public_admission_denied')
            driver.public_admission = deny
            with patch.object(module.platform, 'require_price_window'), \
                 self.assertRaisesRegex(ValueError, 'public_admission_denied'):
                driver.launch(module.DIGEST, 1, [])
            self.assertFalse(any(item[0] == 'credentials' for item in events))

    def partial_fixture(self, root):
        module = self.module(); driver = module.Experiment.__new__(module.Experiment)
        driver.run_dir = root
        request = {'case_id': module.DIGEST, 'round': 1, 'attempt_id': 'a'*32}
        job = '/opt/buildbench-results/runner-vm-v1/sessions/fixture/jobs/'+request['attempt_id']
        _, _, host_job = driver.paths(module.DIGEST, 1)
        host_job.mkdir(parents=True)
        (host_job/'incomplete-file').write_bytes(b'preserve every interrupted byte')
        marker = {'schema': 'evident-VM-transfer-intent-v1', 'request_sha256': module.digest(request),
                  'guest_job': job, 'attempt_id': request['attempt_id']}
        write(host_job/'transfer-intent.json', marker)
        return driver, request, job, host_job, marker

    def test_partial_transfer_preserves_all_bytes_under_owned_round_and_records_audit(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            driver, request, job, host_job, marker = self.partial_fixture(Path(tmp))
            original = {p.name: p.read_bytes() for p in host_job.iterdir()}
            preserved = driver.preserve_partial(host_job, request, job)
            self.assertEqual(preserved.parent, host_job.parent)
            self.assertTrue(preserved.name.startswith('download.partial-'))
            self.assertFalse(host_job.exists())
            for name, data in original.items():
                self.assertEqual((preserved/name).read_bytes(), data)
            audit_paths = list(host_job.parent.glob('partial-transfer-preserved-*.json'))
            self.assertEqual(len(audit_paths), 1)
            audit = read(audit_paths[0]); self.assertEqual(audit['state'], 'preserved')
            self.assertEqual(Path(audit['preserved']), preserved.resolve())
            self.assertFalse(audit['Agent_restarted']); self.assertFalse(audit['model_replay'])

    def test_partial_transfer_invalid_marker_imported_tree_and_outside_path_never_move(self):
        module = self.module()
        for kind in ('changed-marker', 'missing-marker', 'already-imported', 'outside-path'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                root = Path(tmp); driver, request, job, host_job, marker = self.partial_fixture(root/'run')
                target = host_job
                if kind == 'changed-marker':
                    marker['request_sha256'] = '0'*64; write(host_job/'transfer-intent.json', marker)
                elif kind == 'missing-marker':
                    (host_job/'transfer-intent.json').unlink()
                elif kind == 'already-imported':
                    write(host_job/'host-import.json', {'complete': True})
                else:
                    target = root/'outside'; target.mkdir(); (target/'file').write_bytes(b'outside fixture')
                original = {p.name: p.read_bytes() for p in target.iterdir()}
                with self.assertRaises(ValueError):
                    driver.preserve_partial(target, request, job)
                self.assertTrue(target.is_dir())
                self.assertEqual({p.name: p.read_bytes() for p in target.iterdir()}, original)

    def test_recover_preserves_marked_interrupted_download_then_fetches_same_old_job_without_start(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = Path(tmp); driver, events, seen, server = self.launch_fixture(root)
            with patch.object(module.platform, 'require_price_window'), patch.object(module, 'serving', server):
                driver.launch(module.DIGEST, 1, [])
            round_root, intent_path, host_job = driver.paths(module.DIGEST, 1)
            intent = read(intent_path); request = seen['request']
            (host_job/'host-import.json').unlink()
            write(host_job/'transfer-intent.json', {'schema': 'evident-VM-transfer-intent-v1',
                  'request_sha256': module.digest(request), 'guest_job': intent['job'],
                  'attempt_id': request['attempt_id']})
            (host_job/'partial-bytes').write_bytes(b'interrupted-transfer-payload')
            row = driver.book()['cases'][module.DIGEST][-1]; row['status'] = 'running'; driver.persist_row(row)
            events.clear()
            with patch.object(module, 'serving', side_effect=AssertionError('recovery must not open RPC')):
                recovered = driver.recover(module.DIGEST, 1)
            preserved = list(round_root.glob('download.partial-*'))
            self.assertEqual(len(preserved), 1)
            self.assertEqual((preserved[0]/'partial-bytes').read_bytes(), b'interrupted-transfer-payload')
            self.assertEqual(read(preserved[0]/'transfer-intent.json')['guest_job'], intent['job'])
            self.assertEqual(recovered['vm_job'], intent['job'])
            self.assertTrue((host_job/'host-import.json').is_file())
            self.assertEqual(len([x for x in events if x[0] == 'fetch']), 1)
            self.assertFalse(any(x[0] in ('start', 'serve-fixture') for x in events))


if __name__ == '__main__':
    unittest.main()
