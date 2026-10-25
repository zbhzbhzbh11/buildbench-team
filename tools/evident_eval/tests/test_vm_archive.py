"""Offline archived-calibration evidence tests; no build, model or VM calls."""
import importlib
import importlib.util
import copy
import hashlib
import json
from pathlib import Path, PurePosixPath
import tempfile
import unittest
from unittest.mock import patch


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    return {'path': str(path), 'sha256': sha(path)}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def snapshots(root):
    return {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}


class ArchiveTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_archive'),
                             'immutable archived Core calibration adapter is missing')
        return importlib.import_module('tools.evident_eval.vm_archive')

    def test_archived_evidence_boundaries_exist(self):
        module = self.module()
        self.assertTrue(callable(module.build_evidence))
        self.assertTrue(callable(module.binding))
        self.assertTrue(callable(module.make_feedback))
        self.assertTrue(callable(module.validate_feedback))

    def fixture(self, root):
        module = self.module()
        from tools.evident_eval.platform_rounds import digest as tree_digest
        run = root/'source-run'; ws = run/'host-job/workspace'; archive = root/'calibration'
        ws.mkdir(parents=True); archive.mkdir()
        inputs = []
        for name, data in (('a.dsc', b'original synthetic DSC'), ('b.tar', b'original synthetic tar'),
                           ('c.tar', b'original synthetic debian tar')):
            path = ws/'input/source'/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
            inputs.append({'name': name, 'bytes': len(data), 'sha256': sha(path)})
        original = ws/'original-source/fixture'; original.parent.mkdir(); original.write_bytes(b'unchanged source')
        inventory = {'fixture': {'sha256': sha(original), 'executable': False}}
        tree = tree_digest(inventory)
        delivered = ws/'output/agent-delivery/reexport.dsc'; delivered.parent.mkdir(parents=True)
        delivered.write_bytes(b'synthetic re-export of unchanged tree')
        for folder in ('work/repo', 'output/agent-delivery/roundtrip'):
            target = ws/folder/'fixture'; target.parent.mkdir(parents=True); target.write_bytes(original.read_bytes())
        expected = {'source_tree_sha256': tree, 'delivered_dsc_sha256': sha(delivered),
            'original_dsc_sha256': inputs[0]['sha256'], 'boot_id': 'fixture-old-boot',
            'manifest_sha256': '1'*64, 'lock_sha256': '2'*64, 'original_inputs': inputs,
            'log_lines': 9, 'symbol_lines': 5, 'symbol_hunks': 1}
        native = {'status': 'local_native_x86_probe_qualification_accepted', 'verified_file_count': 304,
            'official_gate': 'unmet', 'vm_uuid': module.VM_UUID, 'engine_id': module.ENGINE,
            'boot_id': expected['boot_id'], 'runtime_id': module.CORE_IMAGE}
        native_path = root/'native-proof.json'; write(native_path, native)
        expected['native_proof_sha256'] = sha(native_path)
        route = {'image_id': module.CORE_IMAGE, 'script_sha256': module.CORE_SCRIPT_SHA,
                 'case_inventory': [{'path': 'manifest.json', 'sha256': expected['manifest_sha256']},
                                    {'path': 'config/dependency-lock.json', 'sha256': expected['lock_sha256']}],
                 'native_proof': {**native, 'sha256': sha(native_path),
                                  'local_evidence': {'path': str(native_path), 'sha256': sha(native_path)}}}
        config = {'vm_runner': {'routes': {module.CORE: route}}}
        write(run/'run-config.json', config); write(run/'freeze.json', config)
        binding = {'session_id': 'f'*32, 'case_id': module.CORE, 'round': 1}
        request = {'schema': 'evident-vm-agent-request-v1', 'attempt_id': 'a'*32,
            'case_id': module.CORE, 'round': 1, 'config_sha256': 'b'*64,
            'config_binding_sha256': 'c'*64, 'broker': {'binding': binding}}
        request_ref = write(run/'host-job/request.json', request)
        agent = {'schema': 'evident-vm-agent-receipt-v1',
            **{k: request[k] for k in ('attempt_id','case_id','round','config_sha256','config_binding_sha256')},
            'request_sha256': module.digest(request), 'binding': binding,
            'vm_uuid': module.VM_UUID, 'engine_id': module.ENGINE,
            'agent_process': {'exit_code': 0, 'cleanup_error': None, 'watchdog_timeout': False},
            'final_probe': {'complete': True, 'processes': [], 'containers': []},
            'result': {'model_status': 'completed', 'stop_reason': 'model_finish'},
            'delivery': {'dsc_sha256': expected['delivered_dsc_sha256']},
            'original_inventory': inventory, 'candidate_inventory': inventory, 'roundtrip_inventory': inventory,
            'files': [{'path': 'workspace/input/source/'+i['name'], 'bytes': i['bytes'], 'sha256': i['sha256']}
                      for i in inputs]}
        agent_ref = write(run/'host-job/receipt.json', agent)
        quality = {'status': 'clean', 'net_modified': False}
        quality_ref = write(ws/'output/local-quality.json', {'quality': quality})
        row = {'case_id': module.CORE, 'round': 1, 'workspace': str(ws),
            'original_hash': tree, 'round_start_hash': tree, 'quality': quality, 'quality_evidence': quality_ref,
            'delivery': {'dsc': str(delivered), 'dsc_sha256': expected['delivered_dsc_sha256'],
                         'roundtrip_inventory_sha256': tree},
            'vm_request': request_ref, 'vm_agent_evidence': agent_ref}
        write(run/'local-rounds.json', {'cases': {module.CORE: [row]}})
        calibration = {'case_id': module.CORE, 'input_kind': 'original_public_source',
            'path_kind': 'independent_proven_native_x86_adapter', 'source_modified': False,
            'official_files_modified': False, 'check_exit_code': 0, 'adapter_check_exit': 0,
            'build_exit_code': 1, 'fullbuild_exit': 1,
            'input_files': [{'path': 'original-input/'+i['name'], 'bytes': i['bytes'], 'sha256': i['sha256']}
                            for i in inputs], 'vm_uuid': module.VM_UUID, 'engine_id': module.ENGINE,
            'boot_id': expected['boot_id'], 'runtime_id': module.CORE_IMAGE,
            'adapter_sha256': module.CORE_SCRIPT_SHA, 'manifest_sha256': expected['manifest_sha256'],
            'lock_sha256': expected['lock_sha256'], 'started_at': '2001-01-01T00:00:00Z',
            'ended_at': '2001-01-01T00:10:00Z'}
        receipt_base = {'interrupted': False, 'error': None, 'own_session_cleanup': None,
                        'started_at': '2001-01-01T00:00:00Z', 'ended_at': '2001-01-01T00:10:00Z'}
        result = {'case_id': module.CORE, 'status': 'failed', 'build_exit_code': 1, 'timed_out': False}
        diagnostic = {'case_id': module.CORE, 'status': 'failed', 'environment': None,
            'dependency_preflight': {'passed': True}, 'execution': {'launched': True, 'reached_real_build': True,
                'stage': 'package_build', 'resolver_unresolved_count': 0}}
        raw_paths = {'calibration-receipt.json': archive/'receipt.json',
            'check-receipt.json': archive/'proven-native-x86-adapter-check-receipt.json',
            'build-receipt.json': archive/'proven-native-x86-adapter-build-receipt.json',
            'build-result.json': archive/'validator-output/build-result.json',
            'build-diagnostics.json': archive/'validator-output/build-diagnostics.json',
            'build.log': archive/'validator-output/build.log'}
        write(raw_paths['calibration-receipt.json'], calibration)
        write(raw_paths['check-receipt.json'], dict(receipt_base, exit_code=0))
        write(raw_paths['build-receipt.json'], dict(receipt_base, exit_code=1))
        write(raw_paths['build-result.json'], result); write(raw_paths['build-diagnostics.json'], diagnostic)
        raw_paths['build.log'].write_text('\n'.join([
            '100% tests passed, 0 tests failed out of 19', 'some symbols or patterns disappeared',
            '--- debian/libbpp-core4.symbols.amd64 original', '+++ dpkg-gensymbols generated',
            '@@ -1 +1 @@', '-old_symbol', '+new_symbol', 'dh_makeshlibs: error: dpkg-gensymbols',
            '[build-case] [event] {"event":"stage","stage":"package_build","state":"failed"}'])+'\n', encoding='utf-8')
        expected['raw_sha256'] = {name: sha(path) for name, path in raw_paths.items()}
        return run, archive, row, config, expected, raw_paths

    def build(self, module, run, archive, destination):
        return module.build_evidence(run, destination, archive_root=archive)

    def test_complete_unchanged_original_builds_portable_evidence_and_historical_feedback(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = Path(tmp); run, archive, row, config, expected, paths = self.fixture(root)
            before = snapshots(root)
            with patch.object(module, 'EXPECTED', expected):
                frozen = self.build(module, run, archive, root/'evidence')
                manifest = read(root/'evidence/evidence.json')
                self.assertEqual(module.binding(root/'evidence/evidence.json'), frozen)
                for ref in manifest['files']:
                    self.assertFalse(PurePosixPath(ref['path']).is_absolute())
                    self.assertNotIn('..', PurePosixPath(ref['path']).parts)
                    self.assertNotIn(':', ref['path'])
                    self.assertEqual(ref['sha256'], sha(root/'evidence'/ref['path']))
                config['archived_core_negative'] = dict(frozen, manifest_path='Z:/unavailable-host-locator/evidence.json')
                (root/'evidence/unlisted-neighbor.txt').write_bytes(b'never import unlisted neighboring bytes')
                feedback = module.make_feedback(row, root/'evidence', config)
                self.assertFalse((Path(row['workspace'])/'independent-final-workspace/output/archived-core-original/unlisted-neighbor.txt').exists())
                self.assertEqual(feedback['status'], 'build_failed'); self.assertTrue(feedback['actionable'])
                self.assertEqual(feedback['validator'], module.VALIDATOR)
                self.assertTrue(feedback['historical_reuse'])
                self.assertFalse(feedback['performed_after_current_Agent_exit'])
                self.assertFalse(feedback['independent_acceptance_after_agent_exit'])
                self.assertEqual(feedback['artifacts'], [])
                self.assertEqual(feedback['original_calibration_times'], manifest['old_times'])
                checkpoint = snapshots(root)
                module.validate_feedback(row, feedback, config)
                self.assertEqual(snapshots(root), checkpoint)
                self.assertEqual(module.make_feedback(row, root/'evidence', config), feedback)
            for path, data in before.items():
                self.assertEqual(path.read_bytes(), data)

    def test_wrong_dsc_tree_round_or_raw_agent_identity_cannot_reuse_calibration(self):
        module = self.module()
        for kind in ('dsc', 'tree', 'round', 'raw-agent-sha'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                root = Path(tmp); run, archive, row, config, expected, paths = self.fixture(root)
                if kind == 'dsc': row['delivery']['dsc_sha256'] = '0'*64
                elif kind == 'tree': row['round_start_hash'] = '0'*64
                elif kind == 'round': row['round'] = 2
                else: row['vm_agent_evidence']['sha256'] = '0'*64
                write(run/'local-rounds.json', {'cases': {module.CORE: [row]}})
                with patch.object(module, 'EXPECTED', expected), self.assertRaises(ValueError):
                    self.build(module, run, archive, root/'evidence')

    def test_truncated_terminal_log_and_incomplete_unified_hunk_are_rejected(self):
        module = self.module()
        for kind in ('truncated-log', 'truncated-hunk'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                root = Path(tmp); run, archive, row, config, expected, paths = self.fixture(root)
                path = paths['build.log']; text = path.read_text(encoding='utf-8')
                if kind == 'truncated-log': text = '\n'.join(text.splitlines()[:-1])+'\n'
                else: text = text.replace('@@ -1 +1 @@', '@@ -1,2 +1,2 @@')
                path.write_text(text, encoding='utf-8'); expected['raw_sha256']['build.log'] = sha(path)
                with patch.object(module, 'EXPECTED', expected), self.assertRaises(ValueError):
                    self.build(module, run, archive, root/'evidence')

    def test_actual_source_tree_or_original_input_mutation_is_rejected_despite_unchanged_metadata(self):
        module = self.module()
        for path in ('original-source/fixture', 'work/repo/fixture',
                     'output/agent-delivery/roundtrip/fixture', 'input/source/a.dsc'):
            with self.subTest(path=path), tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                root = Path(tmp); run, archive, row, config, expected, paths = self.fixture(root)
                (Path(row['workspace'])/path).write_bytes(b'changed bytes under unchanged row metadata')
                with patch.object(module, 'EXPECTED', expected), self.assertRaises(ValueError):
                    self.build(module, run, archive, root/'evidence')

    def test_native_route_sha_boot_image_manifest_and_lock_must_match_frozen_calibration(self):
        module = self.module()
        for kind in ('proof-sha', 'proof-boot', 'image', 'manifest', 'lock'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                root = Path(tmp); run, archive, row, config, expected, paths = self.fixture(root)
                route = config['vm_runner']['routes'][module.CORE]
                if kind == 'proof-sha': route['native_proof']['sha256'] = '0'*64
                elif kind == 'proof-boot': route['native_proof']['boot_id'] = 'different-boot'
                elif kind == 'image': route['image_id'] = 'sha256:'+'0'*64
                else: route['case_inventory'][0 if kind == 'manifest' else 1]['sha256'] = '0'*64
                write(run/'run-config.json', config); write(run/'freeze.json', config)
                with patch.object(module, 'EXPECTED', expected), self.assertRaises(ValueError):
                    self.build(module, run, archive, root/'evidence')

    def test_environment_error_or_timeout_is_never_archived_as_actionable_source_failure(self):
        module = self.module()
        for kind in ('environment', 'timeout'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                root = Path(tmp); run, archive, row, config, expected, paths = self.fixture(root)
                name = 'build-diagnostics.json' if kind == 'environment' else 'build-result.json'
                value = read(paths[name])
                if kind == 'environment': value['environment'] = 'fixture environment unavailable'
                else: value['timed_out'] = True
                write(paths[name], value); expected['raw_sha256'][name] = sha(paths[name])
                with patch.object(module, 'EXPECTED', expected), self.assertRaises(ValueError):
                    self.build(module, run, archive, root/'evidence')

    def test_feedback_scope_mutations_and_changed_raw_bytes_fail_read_only_validation(self):
        module = self.module()
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root = Path(tmp); run, archive, row, config, expected, paths = self.fixture(root)
            with patch.object(module, 'EXPECTED', expected):
                config['archived_core_negative'] = self.build(module, run, archive, root/'evidence')
                feedback = module.make_feedback(row, root/'evidence', config)
                before = snapshots(root)
                for key, value in (('status', 'environment_error'), ('status', 'timeout'), ('round', 2),
                                   ('candidate_hash', '0'*64), ('performed_after_current_Agent_exit', True)):
                    changed = copy.deepcopy(feedback); changed[key] = value
                    with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                        module.validate_feedback(row, changed, config)
                self.assertEqual(snapshots(root), before)
                raw_log = Path(feedback['log_path']); raw_log.write_bytes(b'tampered historical log')
                with self.assertRaises(ValueError): module.validate_feedback(row, feedback, config)


if __name__ == '__main__':
    unittest.main()
