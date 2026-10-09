import json
import hashlib
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tools.fullfile_eval import prepare_case, summarize, case_rows, interleave_by_direction, make_bundle, check_bundle, record_build, check_source_package, _preflight, run_cases
from tools.fixed_regression import load


REPO = Path(__file__).resolve().parents[2]
ARCHIVE = REPO.parent / '数据集/buildbench-development-cases-v0.1.zip'
SUITE = REPO / 'regression/suite.json'


class EvalTests(unittest.TestCase):
    def test_uncertain_child_usage_reserves_assigned_budget_and_stops_batch(self):
        env = {'BB_FULLFILE_MAX_USD': '1', 'BB_FULLFILE_INPUT_USD_PER_M': '1',
               'BB_FULLFILE_OUTPUT_USD_PER_M': '1', 'BB_FULLFILE_BATCH_MAX_USD': '5',
               'BB_FULLFILE_BATCH_MAX_CALLS': '4', 'BB_FULLFILE_MAX_ROUNDS': '2'}
        with tempfile.TemporaryDirectory() as temp:
            runs = Path(temp)
            def prepare(_archive, _case, workspace):
                (workspace / 'output').mkdir(parents=True)
            with patch.dict('os.environ', env, clear=True), patch('tools.fullfile_eval._preflight'), \
                 patch('tools.fullfile_eval.subprocess.check_output', return_value='offline-commit'), \
                 patch('tools.fullfile_eval.prepare_case', prepare), \
                 patch('tools.fullfile_eval.subprocess.run', side_effect=subprocess.TimeoutExpired('synthetic-child', 1)):
                run_cases(Path('synthetic.zip'), [{'case_id': 'one'}, {'case_id': 'two'}], runs, False)
            result = json.loads((runs / 'one/result.json').read_text())
            self.assertEqual(result['method_id'], 'paper-fullfile-reliability.2')
            self.assertEqual(result['usage']['unmetered_reserved_cost'], 1)
            self.assertEqual(result['usage']['model_calls'], 2)
            self.assertFalse((runs / 'two').exists())
            self.assertEqual(result['error_details']['stage'], 'batch_child_usage_unknown')
    def test_interleaving_preserves_order_within_each_direction(self):
        cases = [{'case_id': name, 'platform': {'direction': direction}} for name, direction in (
            ('reverse-1', 'aarch64-to-x86_64'), ('reverse-2', 'aarch64-to-x86_64'),
            ('forward-1', 'x86_64-to-aarch64'), ('forward-2', 'x86_64-to-aarch64'))]
        self.assertEqual([case['case_id'] for case in interleave_by_direction(cases)],
                         ['reverse-1', 'forward-1', 'reverse-2', 'forward-2'])

    def test_case_rows_keep_all_fixed_cases_and_missing_reasons(self):
        rows = [{'case_id': 'a', 'platform': {'direction': 'x86_64-to-aarch64'},
                 'integrity': {'source_input_aggregate_sha256': 'a' * 64}},
                {'case_id': 'b', 'platform': {'direction': 'aarch64-to-x86_64'},
                 'integrity': {'source_input_aggregate_sha256': 'b' * 64}}]
        with tempfile.TemporaryDirectory() as temp:
            case = Path(temp) / 'a'
            case.mkdir()
            (case / 'result.json').write_text(json.dumps({'baseline_status': 'unverified_patch',
                'changed_paths': ['debian/rules'], 'usage': {'model_calls': 2, 'total_tokens': 25}}))
            (case / 'attempt-001.json').write_text(json.dumps({'usage': {'model_calls': 2, 'total_tokens': 25}}))
            actual = case_rows(rows, Path(temp), 'batch_cap_reached')
            self.assertEqual(len(actual), 2)
            self.assertEqual(actual[0]['status'], 'unverified_patch')
            self.assertEqual(actual[0]['attempts'], 1)
            self.assertEqual(actual[1]['status'], 'not_run')
            self.assertEqual(actual[1]['reason'], 'batch_cap_reached')

    @unittest.skipUnless(ARCHIVE.is_file(), 'public dataset ZIP unavailable')
    def test_source_check_roundtrips_upstream_full_file_change(self):
        _, _, by_id = load(ARCHIVE, SUITE)
        case = by_id['launchpad-focal-arm64-amd64-cysignals-efa90da21cf9']
        with tempfile.TemporaryDirectory() as temp:
            runs = Path(temp)
            workspace = runs / case['case_id'] / 'attempt-001'
            prepare_case(ARCHIVE, case, workspace)
            path = workspace / 'work/repo/src/scripts/cysignals-CSI'
            path.write_text(path.read_text().replace('#!/usr/bin/env python\n', '#!/usr/bin/env python3\n', 1))
            result = {'baseline_status': 'unverified_patch', 'workspace': str(workspace),
                      'changed_paths': ['src/scripts/cysignals-CSI']}
            (runs / case['case_id'] / 'result.json').write_text(json.dumps(result))
            evidence = check_source_package(runs, case)
            self.assertEqual(evidence['status'], 'repacked')
            self.assertTrue((workspace / 'output/source-package-check.json').is_file())
            self.assertEqual(json.loads((runs / case['case_id'] / 'result.json').read_text()), result)

    def test_source_check_uses_dsc_format_when_native_format_file_is_omitted(self):
        with tempfile.TemporaryDirectory() as temp:
            runs = Path(temp)
            case_id = 'native-default-format'
            workspace = runs / case_id / 'attempt-001'
            repo = workspace / 'work/repo'
            debian = repo / 'debian'
            (debian / 'source').mkdir(parents=True)
            (workspace / 'input/source').mkdir(parents=True)
            (workspace / 'output').mkdir(parents=True)
            (debian / 'control').write_text(
                'Source: native-default-format\nSection: misc\nPriority: optional\n'
                'Maintainer: Test <test@example.invalid>\nStandards-Version: 4.6.0\n\n'
                'Package: native-default-format\nArchitecture: all\nDescription: test\n')
            (debian / 'changelog').write_text(
                'native-default-format (0.10) unstable; urgency=medium\n\n  * Test.\n\n'
                ' -- Test <test@example.invalid>  Tue, 01 Jan 2025 00:00:00 +0000\n')
            rules = debian / 'rules'
            rules.write_text('#!/usr/bin/make -f\n%:\n\tdh $@\n')
            rules.chmod(0o755)
            (workspace / 'input/source/native-default-format_0.10.dsc').write_text('Format: 1.0\n')
            result = {'baseline_status': 'unverified_patch', 'workspace': str(workspace),
                      'changed_paths': ['debian/rules']}
            (runs / case_id / 'result.json').write_text(json.dumps(result))
            case = {'case_id': case_id}
            evidence = check_source_package(runs, case)
            self.assertEqual(evidence['status'], 'repacked', evidence)

    def test_record_build_requires_matching_artifact_and_preserves_agent_status(self):
        with tempfile.TemporaryDirectory() as temp:
            runs = Path(temp)
            case_id = 'case-a'
            output = runs / case_id / 'attempt-001/output/artifacts'
            output.mkdir(parents=True)
            result_path = runs / case_id / 'result.json'
            result_path.write_text(json.dumps({'baseline_status': 'unverified_patch',
                                                'workspace': str(output.parent.parent)}))
            (output / 'target-build.log').write_text('dpkg-buildpackage finished\n')
            package = output / 'example_1_amd64.deb'
            control = runs / 'control/DEBIAN'
            control.mkdir(parents=True)
            (control / 'control').write_text('Package: example\nVersion: 1\nArchitecture: amd64\nMaintainer: test <test@example.com>\nDescription: test package\n')
            subprocess.run(['dpkg-deb', '--build', str(control.parent), str(package)],
                           check=True, stdout=subprocess.PIPE)
            checksum = hashlib.sha256(package.read_bytes()).hexdigest()
            (control / 'control').write_text('Package: docs\nVersion: 1\nArchitecture: all\nMaintainer: test <test@example.com>\nDescription: test docs\n')
            docs = output / 'docs_1_all.deb'
            subprocess.run(['dpkg-deb', '--build', str(control.parent), str(docs)],
                           check=True, stdout=subprocess.PIPE)
            docs_hash = hashlib.sha256(docs.read_bytes()).hexdigest()
            changes = output / 'example_1_amd64.changes'
            changes.write_text('Source: example\nVersion: 1\nArchitecture: all amd64\nChecksums-Sha256:\n'
                               f' {checksum} {package.stat().st_size} {package.name}\n'
                               f' {docs_hash} {docs.stat().st_size} {docs.name}\nFiles:\n')
            case = {'case_id': case_id, 'package': {'name': 'example', 'version': '1'},
                    'platform': {'target_arch': 'x86_64'}}
            with patch('tools.fullfile_eval.subprocess.check_output', return_value='exited 0 sha256:fake ubuntu:20.04\n'):
                evidence = record_build(runs, case, 'container', changes, output / 'target-build.log')
            self.assertEqual(evidence['status'], 'success')
            self.assertEqual(json.loads(result_path.read_text())['baseline_status'], 'unverified_patch')
            self.assertEqual(json.loads(result_path.read_text())['final_status'], 'success')
            # A cached container can build another source package successfully.
            # Architecture and artifact hashes alone must not count it as this Case.
            changes.write_text(changes.read_text().replace('Source: example', 'Source: unrelated'))
            with patch('tools.fullfile_eval.subprocess.check_output', return_value='exited 0 sha256:fake ubuntu:20.04\n'):
                with self.assertRaisesRegex(ValueError, 'build_source_identity_mismatch'):
                    record_build(runs, case, 'container', changes, output / 'target-build.log')
            changes.write_text(changes.read_text().replace('Source: unrelated', 'Source: example'))
            changes.write_text(changes.read_text().replace(checksum, '0' * 64))
            with patch('tools.fullfile_eval.subprocess.check_output', return_value='exited 0 sha256:fake ubuntu:20.04\n'):
                with self.assertRaises(ValueError):
                    record_build(runs, case, 'container', changes, output / 'target-build.log')

    def test_preflight_accepts_existing_dev_model_names(self):
        # Explicit provider/mode keep legacy OpenAI credentials bound to their vendor.
        values = {'BB_FULLFILE_PROVIDER': 'openai', 'BB_FULLFILE_MODE': 'json', 'BB_FULLFILE_PROTOCOL': 'responses',
                  'BB_DEV_MODEL_BASE_URL': 'https://example.invalid/v1', 'BB_DEV_MODEL_NAME': 'model',
                  'BB_DEV_MODEL_API_KEY': 'injected-key', 'BB_FULLFILE_MAX_USD': '1',
                  'BB_FULLFILE_INPUT_USD_PER_M': '1', 'BB_FULLFILE_OUTPUT_USD_PER_M': '1',
                  'BB_FULLFILE_BATCH_MAX_USD': '2', 'BB_FULLFILE_BATCH_MAX_CALLS': '4'}
        with patch.dict('os.environ', values, clear=True):
            _preflight()

    def test_preflight_rejects_unbound_provider_before_spawning_model(self):
        values = {'BB_DEV_MODEL_BASE_URL': 'https://example.invalid/v1', 'BB_DEV_MODEL_NAME': 'model',
                  'BB_DEV_MODEL_API_KEY': 'synthetic-key', 'BB_FULLFILE_MAX_USD': '1',
                  'BB_FULLFILE_INPUT_USD_PER_M': '1', 'BB_FULLFILE_OUTPUT_USD_PER_M': '1',
                  'BB_FULLFILE_BATCH_MAX_USD': '2', 'BB_FULLFILE_BATCH_MAX_CALLS': '4'}
        with patch.dict('os.environ', values, clear=True):
            with self.assertRaisesRegex(ValueError, 'choose_explicit_fullfile_provider'):
                _preflight()
        cny = {key: value for key, value in values.items() if not key.endswith('_USD') and '_USD_' not in key}
        cny.update(BB_FULLFILE_PROVIDER='openai', BB_FULLFILE_MODE='json', BB_FULLFILE_PROTOCOL='responses')
        for old, new in (('BB_FULLFILE_MAX_USD', 'BB_FULLFILE_MAX_CNY'),
                         ('BB_FULLFILE_INPUT_USD_PER_M', 'BB_FULLFILE_INPUT_CNY_PER_M'),
                         ('BB_FULLFILE_OUTPUT_USD_PER_M', 'BB_FULLFILE_OUTPUT_CNY_PER_M'),
                         ('BB_FULLFILE_BATCH_MAX_USD', 'BB_FULLFILE_BATCH_MAX_CNY')):
            cny[new] = values[old]
        with patch.dict('os.environ', cny, clear=True):
            _preflight()

    @unittest.skipUnless(ARCHIVE.is_file(), 'public dataset ZIP unavailable')
    def test_real_dsc_is_unpacked_in_isolated_workspace(self):
        _, _, by_id = load(ARCHIVE, SUITE)
        case = by_id['launchpad-focal-arm64-amd64-cysignals-efa90da21cf9']
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'case'
            prepare_case(ARCHIVE, case, root)
            self.assertTrue((root / 'work/repo/debian/rules').is_file())
            self.assertTrue((root / 'input/case.json').is_file())
            self.assertTrue((root / 'input/initial-build.log').is_file())
            self.assertEqual(json.loads((root / 'input/case.json').read_text())['case_id'], case['case_id'])

    def test_summary_never_calls_unverified_patch_success(self):
        rows = [{'case_id': 'a', 'platform': {'direction': 'x86_64-to-aarch64'}},
                {'case_id': 'b', 'platform': {'direction': 'aarch64-to-x86_64'}}]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'a').mkdir()
            (root / 'a/result.json').write_text(json.dumps({'baseline_status': 'unverified_patch',
                'usage': {'total_tokens': 10, 'cost_usd': 0.1}, 'elapsed_seconds': 2}))
            summary = summarize(rows, root)
            self.assertEqual(summary['x86_64-to-aarch64']['success'], 0)
            self.assertEqual(summary['x86_64-to-aarch64']['unverified_patch'], 1)
            self.assertEqual(summary['aarch64-to-x86_64']['not_run'], 1)
            self.assertIsNone(summary['x86_64-to-aarch64']['success_wilson_95'])

    def test_summary_includes_retry_resources_once(self):
        rows = [{'case_id': 'a', 'platform': {'direction': 'x86_64-to-aarch64'}}]
        with tempfile.TemporaryDirectory() as temp:
            case = Path(temp) / 'a'
            case.mkdir()
            first = {'baseline_status': 'model_error', 'usage': {'currency': 'CNY',
                'model_calls': 1, 'total_tokens': 0, 'cost': 0, 'unmetered_reserved_cost': 0.1},
                'elapsed_seconds': 10}
            second = {'baseline_status': 'no_repair', 'usage': {'currency': 'CNY',
                'model_calls': 2, 'total_tokens': 20, 'cost': 0.2, 'unmetered_reserved_cost': 0},
                'elapsed_seconds': 20}
            (case / 'attempt-001.json').write_text(json.dumps(first))
            (case / 'attempt-002.json').write_text(json.dumps(second))
            (case / 'result.json').write_text(json.dumps(second))
            summary = summarize(rows, Path(temp))['x86_64-to-aarch64']
            self.assertEqual(summary['run_count'], 1)
            self.assertEqual(summary['attempt_count'], 2)
            self.assertEqual(summary['model_calls'], 3)
            self.assertEqual(summary['total_tokens'], 20)
            self.assertEqual(summary['total_seconds'], 30)
            self.assertEqual(summary['costs_by_currency']['CNY']['unmetered_reserved_cost'], 0.1)

    def test_bundle_has_official_layout(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_id = 'case-a'
            workspace = root / case_id / 'attempt-001'
            repo = workspace / 'work/repo/debian'
            repo.mkdir(parents=True)
            for name in ('control', 'changelog', 'rules'):
                (repo / name).write_text(name)
            (root / case_id / 'result.json').write_text(json.dumps({'baseline_status': 'unverified_patch',
                'workspace': str(workspace)}))
            target = root / 'bundle.zip'
            make_bundle([{'case_id': case_id}], root, target, 'development-recommended-v1')
            self.assertEqual(check_bundle(target)['cases'], 1)
            import zipfile
            with zipfile.ZipFile(target) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['cases'][0]['worktree'], 'cases/case-a/worktree')
                self.assertIn('cases/case-a/worktree/input/debian/rules', archive.namelist())

    def test_bundle_checker_accepts_official_optional_client_field(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_id = 'case-a'
            workspace = root / case_id / 'attempt-001'
            repo = workspace / 'work/repo/debian'
            repo.mkdir(parents=True)
            for name in ('control', 'changelog', 'rules'):
                (repo / name).write_text(name)
            (root / case_id / 'result.json').write_text(json.dumps({
                'baseline_status': 'unverified_patch', 'workspace': str(workspace)}))
            bundle = root / 'bundle.zip'
            make_bundle([{'case_id': case_id}], root, bundle, 'development-recommended-v1')
            with zipfile.ZipFile(bundle) as archive:
                items = [(name, archive.read(name)) for name in archive.namelist()]
            updated = root / 'bundle-with-client.zip'
            with zipfile.ZipFile(updated, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for name, data in items:
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        manifest['client'] = {'name': 'buildbench-team'}
                        data = json.dumps(manifest).encode()
                    archive.writestr(name, data)
            self.assertEqual(check_bundle(updated)['cases'], 1)

    def test_bundle_preserves_source_directories_named_like_platform_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_id = 'case-source-config'
            workspace = root / case_id / 'attempt-001'
            repo = workspace / 'work/repo'
            debian = repo / 'debian'
            debian.mkdir(parents=True)
            for name in ('control', 'changelog', 'rules'):
                (debian / name).write_text(name)
            (repo / 'config').mkdir()
            (repo / 'config/project.cfg').write_text('source package configuration\n')
            (repo / 'dependencies').mkdir()
            (repo / 'dependencies/README').write_text('source dependency notes\n')
            (root / case_id / 'result.json').write_text(json.dumps({
                'baseline_status': 'unverified_patch', 'workspace': str(workspace)}))
            bundle = root / 'source-directories.zip'
            make_bundle([{'case_id': case_id}], root, bundle, 'development-recommended-v1')
            with zipfile.ZipFile(bundle) as archive:
                names = archive.namelist()
            self.assertIn(f'cases/{case_id}/worktree/input/config/project.cfg', names)
            self.assertIn(f'cases/{case_id}/worktree/input/dependencies/README', names)
            self.assertEqual(check_bundle(bundle)['cases'], 1)

    def test_bundle_clamps_pre_zip_epoch_source_timestamps(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_id = 'case-old-timestamp'
            workspace = root / case_id / 'attempt-001'
            repo = workspace / 'work/repo'
            debian = repo / 'debian'
            debian.mkdir(parents=True)
            for name in ('control', 'changelog', 'rules'):
                (debian / name).write_text(name)
            legacy = repo / 'legacy-source.c'
            legacy.write_text('int main(void) { return 0; }\n')
            os.utime(legacy, (0, 0))
            (root / case_id / 'result.json').write_text(json.dumps({
                'baseline_status': 'unverified_patch', 'workspace': str(workspace)}))
            bundle = root / 'old-timestamp.zip'
            make_bundle([{'case_id': case_id}], root, bundle, 'development-recommended-v1')
            with zipfile.ZipFile(bundle) as archive:
                info = archive.getinfo(f'cases/{case_id}/worktree/input/legacy-source.c')
            self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))
            self.assertEqual(check_bundle(bundle)['cases'], 1)

    @unittest.skipUnless(ARCHIVE.is_file(), 'public dataset ZIP unavailable')
    def test_symlink_case_bundle_rebuilds_complete_source_package(self):
        _, _, by_id = load(ARCHIVE, SUITE)
        case = by_id['launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17']
        with tempfile.TemporaryDirectory() as temp:
            runs = Path(temp)
            workspace = runs / case['case_id'] / 'attempt-001'
            prepare_case(ARCHIVE, case, workspace)
            self.assertTrue(any(p.is_symlink() for p in (workspace / 'work/repo').rglob('*')))
            rules = workspace / 'work/repo/debian/rules'
            rules.write_text(rules.read_text() + '\n# offline bundle test\n')
            readme = workspace / 'work/repo/README'
            readme.write_text(readme.read_text() + '\nOffline upstream repair.\n')
            (runs / case['case_id'] / 'result.json').write_text(json.dumps({'baseline_status': 'unverified_patch',
                'workspace': str(workspace)}))
            bundle = runs / 'symlink-bundle.zip'
            make_bundle([case], runs, bundle, 'development-recommended-v1')
            self.assertEqual(check_bundle(bundle)['cases'], 1)
            import zipfile
            with zipfile.ZipFile(bundle) as archive:
                names = archive.namelist()
                self.assertTrue(any(name.endswith('.dsc') for name in names))
                self.assertFalse(any(name.endswith('/debian/rules') for name in names))
                with tempfile.TemporaryDirectory() as extracted:
                    archive.extractall(extracted)
                    dsc = next(Path(extracted).rglob('*.dsc'))
                    rebuilt = Path(extracted) / 'rebuilt'
                    subprocess.run(['dpkg-source', '-x', str(dsc), str(rebuilt)], check=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                    self.assertTrue((rebuilt / 'README').read_text().endswith('Offline upstream repair.\n'))


if __name__ == '__main__':
    unittest.main()
