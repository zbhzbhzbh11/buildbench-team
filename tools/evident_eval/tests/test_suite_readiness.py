"""Synthetic exact-tree and child-environment launch boundaries."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import official_suite as suite


class ExactReadiness(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def frozen_tree(self):
        tree = self.root / 'cases/toy/workspace/input'
        tree.mkdir(parents=True)
        (tree / 'file').write_bytes(b'original')
        (tree / 'empty').mkdir()
        (tree / 'link').symlink_to('file')
        expected = {'.': {'type': 'directory', 'mode': 0o755},
                    'empty': {'type': 'directory', 'mode': 0o755},
                    'file': {'type': 'file', 'mode': 0o644, 'sha256': suite.sha(tree / 'file')},
                    'link': {'type': 'symlink', 'target': 'file'}}
        for path in (tree, tree / 'empty'): path.chmod(0o755)
        (tree / 'file').chmod(0o644)
        suite.save(self.root / 'freeze.json', {'files': {}, 'trees': {tree.relative_to(self.root).as_posix(): expected}})
        return tree

    def test_freeze_rejects_membership_type_link_mode_and_content_changes(self):
        changes = ('extra', 'empty_missing', 'type', 'link', 'mode', 'content', 'pc', 'git', 'root_link')
        for change in changes:
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                self.root = Path(temp)
                tree = self.frozen_tree()
                suite.verify_freeze(self.root)
                if change == 'extra': (tree / 'extra').write_bytes(b'new')
                elif change == 'empty_missing': (tree / 'empty').rmdir()
                elif change == 'type': (tree / 'file').unlink(); (tree / 'file').mkdir()
                elif change == 'link': (tree / 'link').unlink(); (tree / 'link').symlink_to('empty')
                elif change == 'mode': (tree / 'file').chmod(0o755)
                elif change == 'content': (tree / 'file').write_bytes(b'changed')
                elif change in ('pc', 'git'): (tree / ('.' + change)).mkdir()
                else:
                    target = tree.with_name('replacement'); tree.rename(target); tree.symlink_to(target, target_is_directory=True)
                with self.assertRaisesRegex(ValueError, 'frozen_tree_changed'):
                    suite.verify_freeze(self.root)

    def test_agent_child_does_not_inherit_arbitrary_credentials(self):
        config = {'provider': 'deepseek', 'key_file': '/synthetic/reference'}
        ambient = dict(os.environ, UNRELATED_CANARY_CREDENTIAL='synthetic-only', PYTHONSTARTUP='/synthetic/startup')
        env = suite.agent_environment(self.root, config, ambient)
        code = 'import os,json;print(json.dumps({k:k in os.environ for k in ("UNRELATED_CANARY_CREDENTIAL","PYTHONSTARTUP")}))'
        result = subprocess.run([sys.executable, '-B', '-c', code], env=env, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout), {'UNRELATED_CANARY_CREDENTIAL': False, 'PYTHONSTARTUP': False})
        self.assertEqual(env['DEEPSEEK_API_KEY_FILE'], '/synthetic/reference')

    def test_each_case_rechecks_frozen_input_before_launch(self):
        tree = self.frozen_tree()
        repo = tree.parent / 'work/repo'; repo.mkdir(parents=True)
        row = {'case_id': 'toy', 'workspace': str(tree.parent), 'initial_tree': {},
               'profile': {'bundle_root': str(self.root)}}
        config = {'provider': 'deepseek', 'model': 'deepseek-flash', 'key_file': '/synthetic/reference', 'cases': [row]}
        suite.save(self.root / 'progress.json', [{'case_id': 'toy', 'phase': 'prepared'}])
        suite.save(self.root / 'results.json', [])
        (tree / 'extra').write_bytes(b'changed after initial readiness')
        def completed_phase(*args):
            suite.save(Path(args[5]) / 'feedback.json', {'status': 'success'})
            return 0
        with patch.object(suite.official, 'verify_profile', return_value={'build': {'timeout_seconds': 1}}), patch.object(suite, 'phase', side_effect=completed_phase) as phase:
            with self.assertRaisesRegex(ValueError, 'frozen_tree_changed'):
                suite._execute(self.root, config, None)
        phase.assert_not_called()

    def test_unstarted_candidate_exact_tree_rejects_metadata_and_alias_changes(self):
        for change in ('empty', 'pc', 'git', 'parent_alias'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                workspace = Path(temp)
                tree = workspace / 'work/repo'; tree.mkdir(parents=True)
                (tree / 'file').write_bytes(b'original')
                row = {'case_id': 'toy', 'workspace': str(workspace),
                       'initial_tree': suite.inventory(tree), 'initial_exact_tree': suite.exact_inventory(tree)}
                suite.verify_prepared_case(row)
                if change == 'parent_alias':
                    (workspace / 'work').rename(workspace / 'alternate')
                    (workspace / 'work').symlink_to('alternate', target_is_directory=True)
                else: (tree / {'empty': 'empty', 'pc': '.pc', 'git': '.git'}[change]).mkdir()
                with self.assertRaisesRegex(ValueError, 'prepared_candidate_changed'):
                    suite.verify_prepared_case(row)


if __name__ == '__main__': unittest.main()
