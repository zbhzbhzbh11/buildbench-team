import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.fullfile_validate import build_profile, classify_exit, replay_patch, pending_cases


class ValidationTests(unittest.TestCase):
    def test_profile_uses_case_target_and_rejects_shell_fragments(self):
        case = {'platform': {'distribution': 'ubuntu', 'series': 'mantic', 'target_arch': 'aarch64'}}
        self.assertEqual(build_profile(case), {'image': 'ubuntu:23.10', 'platform': 'linux/arm64',
                                              'series': 'mantic', 'architecture': 'arm64'})
        case['platform']['series'] = 'noble; cat /secret'
        with self.assertRaises(ValueError):
            build_profile(case)

    def test_failure_classification_keeps_dependency_failures_out_of_build_success(self):
        self.assertEqual(classify_exit(12, 'dependencies', False), 'environment_error')
        self.assertEqual(classify_exit(2, 'build', False), 'build_failed')
        self.assertEqual(classify_exit(0, 'artifacts', False), 'invalid_patch')
        self.assertEqual(classify_exit(0, 'artifacts', True), 'success')
        self.assertEqual(classify_exit(124, 'build', False), 'environment_error')

    def test_replay_preserves_symlinks_modes_and_file_without_final_newline(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original, repaired, out = root / 'original', root / 'repaired', root / 'out'
            for tree, content in ((original, 'old'), (repaired, 'new')):
                (tree / 'debian').mkdir(parents=True)
                (tree / 'debian/rules').write_text(content)
                (tree / 'debian/rules').chmod(0o755)
                (tree / 'link').symlink_to('debian/rules')
            replay = replay_patch(original, repaired, out)
            self.assertEqual(replay['status'], 'passed')
            self.assertEqual(replay['changed_paths'], ['debian/rules'])
            self.assertEqual((out / 'replay/debian/rules').read_bytes(), b'new')
            self.assertEqual(os.readlink(out / 'replay/link'), 'debian/rules')
            self.assertEqual((out / 'replay/debian/rules').stat().st_mode & 0o777, 0o755)

    def test_replay_rejects_test_bypass_without_changing_candidate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original, repaired = root / 'original', root / 'repaired'
            for tree, content in ((original, 'dh $@\n'), (repaired, 'dh $@\noverride_dh_auto_test:\n\techo skipped\n')):
                (tree / 'debian').mkdir(parents=True)
                (tree / 'debian/rules').write_text(content)
            with self.assertRaisesRegex(ValueError, 'test_override_requires_review'):
                replay_patch(original, repaired, root / 'out')
            self.assertIn('echo skipped', (repaired / 'debian/rules').read_text())

    def test_resume_keeps_failures_and_selects_new_attempts(self):
        with tempfile.TemporaryDirectory() as temp:
            runs = Path(temp)
            cases = [{'case_id': name} for name in ('waiting', 'failed', 'new-attempt', 'verified', 'not-run')]
            for case in cases[:4]:
                directory = runs / case['case_id']
                directory.mkdir()
                result = {'baseline_status': 'unverified_patch', 'workspace': str(directory / 'attempt-002')}
                if case['case_id'] in ('failed', 'new-attempt'):
                    result['validation'] = {'workspace': str(directory / ('attempt-002' if case['case_id'] == 'failed' else 'attempt-001')),
                                            'scope': 'local_target_build_queue', 'status': 'build_failed'}
                    result['final_status'] = 'build_failed'
                elif case['case_id'] == 'verified':
                    result['validation'] = {'workspace': str(directory / 'attempt-001'),
                                            'scope': 'local_target_build', 'status': 'success'}
                    result['final_status'] = 'success'
                (directory / 'result.json').write_text(json.dumps(result))
            self.assertEqual([case['case_id'] for case in pending_cases(cases, runs)], ['waiting', 'new-attempt'])


if __name__ == '__main__':
    unittest.main()
