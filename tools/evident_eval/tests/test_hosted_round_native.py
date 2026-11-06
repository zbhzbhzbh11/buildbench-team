"""Native Linux source roundtrip with synthetic public feedback and no model."""
from __future__ import annotations

import hashlib
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

from tools.evident_eval import case_catalog as catalog
from tools.evident_eval import hosted_round_native as hosted
from tools.evident_eval.validation_feedback import normalize_feedback, validate_feedback


PACKAGE = 'hosted-round-fixture'
CASE = 'fixture-case'
EXPERIMENT = 'fixture-experiment'
SEALED_NATIVE_SHA = 'd94b208f74709e286d86d6fd0a6613fa1e0d760a51c200bbeb06bcaefd452bba'


def package_fixture(root):
    package = root / 'packaging'
    original = package / f'{PACKAGE}-1'
    original.mkdir(parents=True)
    (original / 'hello.txt').write_text('base\n')
    (original / 'hello-link').symlink_to('hello.txt')
    with tarfile.open(package / f'{PACKAGE}_1.orig.tar.gz', 'w:gz') as bundle:
        bundle.add(original, arcname=original.name)
    debian = original / 'debian'
    (debian / 'source').mkdir(parents=True)
    (debian / 'source' / 'format').write_text('3.0 (quilt)\n')
    (debian / 'control').write_text(
        f'Source: {PACKAGE}\nSection: devel\nPriority: optional\n'
        f'Maintainer: Fixture <fixture@example.invalid>\n\nPackage: {PACKAGE}\n'
        'Architecture: any\nDescription: Linux source handoff fixture\n')
    (debian / 'changelog').write_text(
        f'{PACKAGE} (1-1) unstable; urgency=medium\n\n  * Fixture.\n\n'
        ' -- Fixture <fixture@example.invalid>  Mon, 01 Jan 2024 00:00:00 +0000\n')
    (debian / 'rules').write_text('#!/usr/bin/make -f\n')
    (debian / 'rules').chmod(0o755)
    subprocess.run(['dpkg-source', '-b', original.name], cwd=package, check=True, capture_output=True)
    archive = root / 'original.tar'
    with tarfile.open(archive, 'w') as bundle:
        for path in sorted(p for p in package.iterdir() if p.is_file()):
            bundle.add(path, arcname='input/' + path.name)
    case = {'case_id': CASE, 'package': {'name': PACKAGE, 'version': '1-1'},
            'platform': {'source_arch': 'arm64', 'target_arch': 'x86_64'},
            'integrity': {'source_input_aggregate_sha256': '0' * 64}}
    meta = root / 'case.json'
    meta.write_text(json.dumps(case))
    log = root / 'original.log'
    log.write_text('original failure\n')
    return {key: hosted._ref(path) for key, path in (
        ('source_archive', archive), ('case_metadata', meta), ('initial_log', log))}


def request_for(materials, history):
    prior = history[-1] if history else None
    original = materials['source_archive']['sha256']
    number = len(history) + 1
    return {'stage': 'agent', 'round': number, 'task_id': f'agent-r{number}', 'case_id': CASE,
            'experiment_id': EXPERIMENT, 'freeze_sha256': 'f' * 64, 'original_sha256': original,
            'input_candidate_sha256': prior['candidate']['tree_sha256'] if prior else original,
            'previous_candidate': prior['candidate'] if prior else None,
            'feedback': prior['feedback'] if prior else None, 'history': list(history),
            'agent_total_seconds': 1200}


def failed_feedback(root, request, candidate):
    number = request['round']
    location = f'hello.txt:{number}'
    log = root / f'official-r{number}.log'
    log.write_text(f'{location}: error: fixture still fails round {number}\n')
    check = {key: request[key] for key in ('experiment_id', 'case_id', 'round', 'original_sha256')}
    check.update(task_id=f'official-task-{number}', route='official', bundle_sha256='b' * 64,
                 candidate_sha256=candidate['tree_sha256'])
    raw = {'raw_status': 'build_failed', 'category': 'source_failure', 'phase': 'compile',
           'log': {**hosted._ref(log), 'completeness': 'public_excerpt'},
           'evidence_context': {'excerpt': log.read_text().strip(), 'reason': 'fixture compiler error'},
           'structured_evidence': {'kind': 'compiler_diagnostic', 'source': 'official',
                                   'phase': 'compile', 'location': location}}
    feedback = validate_feedback(check, normalize_feedback(check, raw), [root])
    return {'case_id': CASE, 'round': number, 'original_sha256': request['original_sha256'],
            'candidate': candidate, 'feedback': feedback, 'validation_attempt': 1}


@unittest.skipUnless(os.name == 'posix' and shutil.which('dpkg-source') and os.getenv('BB_TEST_ARCHIVED_HOSTED_NATIVE'),
                     'needs Linux dpkg-source and sealed native source path')
class HostedRoundNativeLinuxTest(unittest.TestCase):
    @staticmethod
    def native():
        path = Path(os.environ['BB_TEST_ARCHIVED_HOSTED_NATIVE']).resolve()
        return hosted.load_archived_native({'path': str(path), 'bytes': path.stat().st_size,
                                            'sha256': SEALED_NATIVE_SHA}, [path.parent])

    @staticmethod
    def config(root, materials):
        return {'experiment_id': EXPERIMENT, 'max_rounds': 3, 'max_validation_attempts': 2,
                'allowed_roots': [root], 'hosted_rounds': {'agent_root': str(root)},
                'cases': [{'case_id': CASE, 'original_sha256': materials['source_archive']['sha256'],
                           'input_materials': materials}]}

    def test_three_quilt_rounds_use_exact_dsc_and_official_log(self):
        with tempfile.TemporaryDirectory(prefix='hosted-round-fixture-') as scratch:
            root = Path(scratch)
            native = self.native()
            materials = package_fixture(root)
            config = self.config(root, materials)
            history = []
            for number in (1, 2, 3):
                request = request_for(materials, history)
                stage = root / f'r{number}'
                prepared = hosted.prepare_workspace(config, request, stage, native)
                workspace = stage / 'workspace'
                source = workspace / 'work' / 'repo' / 'input'
                expected = 'base\n' + ''.join(f'round {index}\n' for index in range(1, number))
                self.assertEqual((source / 'hello.txt').read_text(), expected)
                self.assertEqual(os.readlink(source / 'hello-link'), 'hello.txt')
                if history:
                    feedback = history[-1]['feedback']
                    self.assertEqual(prepared['source_tree_sha256'], history[-1]['candidate']['tree_sha256'])
                    self.assertEqual((source / 'new-directory' / 'new-file.txt').read_text(), 'added in R1\n')
                    self.assertEqual((workspace / 'input' / 'initial-build.log').read_bytes(),
                                     Path(feedback['log']['path']).read_bytes())
                    self.assertEqual(catalog.read(workspace / 'input' / 'log-input.json')['scope'], 'public_excerpt')
                verified, _ = hosted.verify_workspace(config, request, workspace, native_module=native)
                self.assertEqual(verified['request_sha256'], catalog.digest(request))
                self.assertIsNone(hosted.export_workspace(config, request, workspace, stage / 'no-op', native))
                (source / 'hello.txt').write_text(expected + f'round {number}\n')
                if number == 1:
                    (source / 'new-directory').mkdir()
                    (source / 'new-directory' / 'new-file.txt').write_text('added in R1\n')
                    with self.assertRaisesRegex(ValueError, 'hosted_launch_source_tree_changed'):
                        hosted.verify_workspace(config, request, workspace, native_module=native)
                candidate = hosted.export_workspace(config, request, workspace, stage / 'export', native)
                self.assertEqual(candidate['round'], number)
                self.assertEqual(candidate['tree_sha256'], candidate['delivery']['roundtrip_tree_sha256'])
                self.assertEqual(candidate['archive']['sha256'], hashlib.sha256(Path(candidate['archive']['path']).read_bytes()).hexdigest())
                if number == 1:
                    self.assertIn('input/new-directory', candidate['native_changed_paths'])
                    self.assertNotIn('input/new-directory', candidate['changed_paths'])
                    self.assertIn('input/new-directory/new-file.txt', candidate['changed_paths'])
                history.append(failed_feedback(root, request, candidate))
                if number == 1:
                    wrong = copy.deepcopy(history)
                    wrong[0]['validation_attempt'] = 0
                    with self.assertRaisesRegex(ValueError, 'hosted_feedback_attempt_required'):
                        hosted.prepare_workspace(config, request_for(materials, wrong), root / 'wrong-attempt', native)

    def test_oversized_original_log_preserves_first_error_and_declares_excerpt(self):
        with tempfile.TemporaryDirectory(prefix='hosted-round-log-fixture-') as scratch:
            root = Path(scratch)
            native = self.native()
            materials = package_fixture(root)
            original = Path(materials['initial_log']['path'])
            first_error = 'fixture.c:12: error: first failure must survive\n'
            original.write_text('original log header\n' + first_error + 'irrelevant build output\n' * 20000)
            materials['initial_log'] = hosted._ref(original)
            config = self.config(root, materials)
            config['hosted_rounds']['max_agent_log_bytes'] = 65536
            request = request_for(materials, [])
            with self.assertRaisesRegex(ValueError, 'original_log_exceeds_selected_Agent_limit'):
                hosted.prepare_workspace(config, request, root / 'disallowed', native)
            config['hosted_rounds']['allow_initial_log_excerpt'] = True
            prepared = hosted.prepare_workspace(config, request, root / 'allowed', native)
            workspace = root / 'allowed' / 'workspace'
            installed = workspace / 'input' / 'initial-build.log'
            provenance = catalog.read(workspace / 'input' / 'log-input.json')
            self.assertLessEqual(installed.stat().st_size, 65536)
            self.assertIn(first_error, installed.read_text())
            self.assertEqual(provenance['original'], materials['initial_log'])
            self.assertEqual(provenance['Agent_input'], hosted._ref(installed))
            self.assertEqual(provenance['Agent_access']['scope'], 'excerpt_only')
            self.assertEqual(catalog.read(workspace / 'input' / 'case.json')['log_scope']['scope'], 'excerpt_only')
            self.assertTrue(prepared['initial_log']['excerpted'])
