import csv
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.fullfile_report import (build_report, export_report, sanitize_provider_url,
                                   verify_fixed_case_snapshot)


class FullFileReportTests(unittest.TestCase):
    def test_provider_url_export_removes_credentials_and_query_data(self):
        self.assertEqual(sanitize_provider_url(
            'https://user:password@api.example.invalid/v1?token=private'),
            'https://api.example.invalid/v1')

    def test_report_rejects_a_case_list_that_differs_from_the_frozen_snapshot(self):
        suite = {'archive_sha256': 'a' * 64, 'manifest_sha256': 'b' * 64}
        case = {'case_id': 'case-a', 'platform': {'direction': 'x86_64-to-aarch64'},
                'integrity': {'source_input_aggregate_sha256': 'c' * 64}}
        frozen = {'archive_sha256': 'a' * 64, 'manifest_sha256': 'b' * 64,
                  'cases': [{'case_id': 'case-a', 'direction': 'x86_64-to-aarch64',
                             'source_input_aggregate_sha256': 'c' * 64}]}
        verify_fixed_case_snapshot(suite, [case], frozen)
        changed = {'case_id': 'case-a', 'platform': {'direction': 'x86_64-to-aarch64'},
                   'integrity': {'source_input_aggregate_sha256': 'd' * 64}}
        with self.assertRaisesRegex(ValueError, 'frozen_full_case_list_mismatch'):
            verify_fixed_case_snapshot(suite, [changed], frozen)

    def _make_success_case(self, root, case_id='valid-case', target='amd64'):
        case_dir = root / case_id
        workspace = case_dir / 'attempt-001'
        evidence_dir = workspace / 'output/validation-001'
        artifacts_dir = evidence_dir / 'artifacts'
        artifacts_dir.mkdir(parents=True)
        package_root = root / 'package-root'
        control = package_root / 'DEBIAN/control'
        control.parent.mkdir(parents=True)
        control.write_text(
            f'Package: sample\nVersion: 1\nArchitecture: {target}\n'
            'Maintainer: Test <test@example.invalid>\nDescription: sample\n')
        package = artifacts_dir / f'sample_1_{target}.deb'
        subprocess.run(['dpkg-deb', '--build', str(package_root), str(package)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        package_hash = hashlib.sha256(package.read_bytes()).hexdigest()
        build_log = evidence_dir / 'target-build.log'
        build_log.write_text('dpkg-buildpackage completed\n')
        log_hash = hashlib.sha256(build_log.read_bytes()).hexdigest()
        changes = artifacts_dir / f'sample_1_{target}.changes'
        changes.write_text(
            f'Source: sample\nVersion: 1\nArchitecture: {target}\n'
            f'Checksums-Sha256:\n {package_hash} {package.stat().st_size} {package.name}\nFiles:\n')
        changes_hash = hashlib.sha256(changes.read_bytes()).hexdigest()
        validation = {
            'schema_version': 'fullfile.local-validation.1',
            'case_id': case_id,
            'status': 'success', 'exit_code': 0,
            'replay': {'status': 'passed', 'changed_paths': ['debian/rules']},
            'source_package': {'status': 'repacked', 'changed_paths': ['debian/rules']},
            'build': {
                'status': 'success', 'exit_code': 0, 'target_arch': target,
                'changes_sha256': changes_hash, 'build_log_sha256': log_hash,
                'artifacts': [{'name': package.name, 'bytes': package.stat().st_size,
                               'sha256': package_hash}],
            },
        }
        evidence_path = evidence_dir / 'validation.json'
        evidence_path.write_text(json.dumps(validation))
        result = {
            'case_id': case_id, 'baseline_status': 'unverified_patch',
            'final_status': 'success', 'workspace': str(workspace),
            'changed_paths': ['debian/rules'], 'validation': {
                'scope': 'local_target_build_queue', 'status': 'success',
                'evidence': str(evidence_path),
            },
        }
        case_dir.mkdir(exist_ok=True)
        (case_dir / 'result.json').write_text(json.dumps(result))
        (case_dir / 'attempt-001.json').write_text(json.dumps({
            'baseline_status': 'unverified_patch', 'usage': {
                'currency': 'CNY', 'model_calls': 3, 'total_tokens': 25,
                'cost': 0.2, 'unmetered_reserved_cost': 0.1},
            'elapsed_seconds': 12,
        }))
        return evidence_path, changes

    def test_report_verifies_complete_build_evidence_and_exports_consistent_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case = {'case_id': 'valid-case', 'platform': {
                        'direction': 'x86_64-to-aarch64', 'target_arch': 'aarch64'},
                    'package': {'name': 'sample', 'version': '1'},
                    'integrity': {'source_input_aggregate_sha256': 'a' * 64}}
            self._make_success_case(root, target='arm64')
            source_audit = {'valid-case': {'status': 'repacked', 'dsc_sha256': 'b' * 64}}
            report = build_report([case], root, source_audit)
            self.assertEqual(report['cases'][0]['status'], 'success')
            self.assertTrue(report['cases'][0]['success_evidence']['valid'])
            self.assertEqual(report['summary']['x86_64-to-aarch64']['success'], 1)
            self.assertEqual(report['summary']['x86_64-to-aarch64']['denominator'], 1)
            output = root / 'export'
            export_report(report, output)
            audit_rows = json.loads((output / 'source-audit.json').read_text())
            self.assertEqual(audit_rows['valid-case']['status'], 'repacked')
            case_rows = json.loads((output / 'cases.json').read_text())
            with (output / 'cases.csv').open(encoding='utf-8-sig', newline='') as stream:
                csv_rows = list(csv.DictReader(stream))
            self.assertEqual(len(case_rows), 1)
            self.assertEqual(csv_rows[0]['case_id'], case_rows[0]['case_id'])
            self.assertEqual(csv_rows[0]['status'], 'success')

    def test_success_without_matching_changes_artifact_is_unverified(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case = {'case_id': 'bad-case', 'platform': {
                        'direction': 'aarch64-to-x86_64', 'target_arch': 'x86_64'},
                    'package': {'name': 'sample', 'version': '1'},
                    'integrity': {'source_input_aggregate_sha256': 'c' * 64}}
            _, changes = self._make_success_case(root, 'bad-case', 'amd64')
            changes.write_text(changes.read_text() + '#tampered\n')
            report = build_report([case], root, {
                'bad-case': {'status': 'repacked', 'dsc_sha256': 'd' * 64}})
            row = report['cases'][0]
            self.assertEqual(row['status'], 'unverified_patch')
            self.assertFalse(row['success_evidence']['valid'])
            self.assertIn('changes_sha256_mismatch', row['success_evidence']['reason'])
            direction = report['summary']['aarch64-to-x86_64']
            self.assertEqual(direction['success'], 0)
            self.assertIsNone(direction['success_wilson_95'])

    def test_success_without_clean_replay_is_unverified(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case = {'case_id': 'no-replay', 'platform': {
                        'direction': 'x86_64-to-aarch64', 'target_arch': 'aarch64'},
                    'package': {'name': 'sample', 'version': '1'},
                    'integrity': {'source_input_aggregate_sha256': 'f' * 64}}
            evidence_path, _ = self._make_success_case(root, 'no-replay', 'arm64')
            evidence = json.loads(evidence_path.read_text())
            del evidence['replay']
            evidence_path.write_text(json.dumps(evidence))
            report = build_report([case], root, {
                'no-replay': {'status': 'repacked', 'dsc_sha256': 'a' * 64}})
            self.assertEqual(report['cases'][0]['status'], 'unverified_patch')
            self.assertEqual(report['cases'][0]['success_evidence']['reason'],
                             'replay_or_source_rebuild_not_verified')

    def test_success_with_replay_for_different_paths_is_unverified(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case = {'case_id': 'wrong-replay', 'platform': {
                        'direction': 'x86_64-to-aarch64', 'target_arch': 'aarch64'},
                    'package': {'name': 'sample', 'version': '1'},
                    'integrity': {'source_input_aggregate_sha256': '7' * 64}}
            evidence_path, _ = self._make_success_case(root, 'wrong-replay', 'arm64')
            evidence = json.loads(evidence_path.read_text())
            evidence['replay']['changed_paths'] = ['different/file.c']
            evidence['source_package']['changed_paths'] = ['different/file.c']
            evidence_path.write_text(json.dumps(evidence))
            report = build_report([case], root, {})
            self.assertEqual(report['cases'][0]['status'], 'unverified_patch')
            self.assertEqual(report['cases'][0]['success_evidence']['reason'],
                             'replay_changed_paths_mismatch')

    def test_model_error_attempt_usage_is_summed_without_counting_it_as_success(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_id = 'provider-failure'
            (root / case_id).mkdir()
            (root / case_id / 'result.json').write_text(json.dumps({
                'case_id': case_id, 'baseline_status': 'model_error',
                'final_status': 'model_error', 'error': 'TimeoutError: hidden details',
            }))
            (root / case_id / 'attempt-001.json').write_text(json.dumps({
                'baseline_status': 'model_error', 'usage': {'currency': 'CNY',
                    'model_calls': 2, 'total_tokens': 15, 'cost': 0.3},
                'elapsed_seconds': 5,
                'code_commit': 'abc123', 'model': 'test-model',
                'provider_base_url': 'https://user:password@api.example.invalid/v1?token=private',
                'prompt_version': 'full-file-v1', 'prompt_sha256': 'f' * 64,
            }))
            case = {'case_id': case_id, 'platform': {
                'direction': 'aarch64-to-x86_64'},
                'integrity': {'source_input_aggregate_sha256': 'e' * 64}}
            report = build_report([case], root, {})
            row = report['cases'][0]
            direction = report['summary']['aarch64-to-x86_64']
            self.assertEqual(row['status'], 'model_error')
            self.assertEqual(row['error_class'], 'TimeoutError')
            self.assertNotIn('hidden details', json.dumps(report))
            self.assertNotIn('password', json.dumps(report))
            self.assertNotIn('private', json.dumps(report))
            self.assertEqual(report['run_profiles'][0]['code_commit'], 'abc123')
            self.assertEqual(report['run_profiles'][0]['provider_base_url'],
                             'https://api.example.invalid/v1')
            self.assertEqual(direction['model_calls'], 2)
            self.assertEqual(direction['total_tokens'], 15)
            self.assertEqual(direction['success'], 0)

    def test_build_diagnostics_prioritize_errors_over_warnings(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_id = 'build-diagnostic'
            validation_dir = root / case_id / 'attempt-001/output/validation-001'
            validation_dir.mkdir(parents=True)
            (validation_dir / 'validation.json').write_text('{}')
            (validation_dir / 'target-build.log').write_text(
                'WARNING: failed to import optional documentation module\n'
                'ImportError: missing build module\n')
            (root / case_id / 'result.json').write_text(json.dumps({
                'case_id': case_id, 'baseline_status': 'unverified_patch',
                'final_status': 'build_failed', 'workspace': str(root / case_id / 'attempt-001'),
                'validation': {'evidence': str(validation_dir / 'validation.json'),
                               'reason': 'target_build_exit_2:build'},
            }))
            case = {'case_id': case_id, 'platform': {
                        'direction': 'x86_64-to-aarch64', 'target_arch': 'aarch64'},
                    'integrity': {'source_input_aggregate_sha256': '9' * 64}}
            report = build_report([case], root, {})
            self.assertEqual(report['cases'][0]['failure_diagnostics'],
                             ['ImportError: missing build module'])

    def test_unfinished_case_keeps_attempt_usage_and_log_references(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_id = 'unfinished-case'
            case_dir = root / case_id
            output = case_dir / 'attempt-001/output'
            output.mkdir(parents=True)
            (output / 'entrypoint.log').write_text('model call started\n')
            (case_dir / 'attempt-001.json').write_text(json.dumps({
                'baseline_status': 'environment_error', 'usage': {'currency': 'CNY',
                    'model_calls': 2, 'total_tokens': 7, 'cost': 0.1},
                'elapsed_seconds': 3,
            }))
            case = {'case_id': case_id, 'platform': {
                        'direction': 'x86_64-to-aarch64'},
                    'integrity': {'source_input_aggregate_sha256': '8' * 64}}
            report = build_report([case], root, {})
            row = report['cases'][0]
            self.assertEqual(row['status'], 'not_run')
            self.assertEqual(row['reason'], 'attempt_records_without_result')
            self.assertEqual(row['attempts'], 1)
            self.assertEqual(row['model_calls'], 2)
            self.assertTrue(any(ref.endswith('entrypoint.log') for ref in row['log_refs']))


if __name__ == '__main__':
    unittest.main()
