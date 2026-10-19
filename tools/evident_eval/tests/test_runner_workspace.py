import pathlib
import subprocess
import unittest
import tempfile
from unittest.mock import patch

from tools.evident_eval import runner


class RunnerWorkspace(unittest.TestCase):
    def test_main_checkout_git_identity_is_read_without_a_worktree_marker_file(self):
        # This test concerns a main checkout, regardless of whether the test
        # suite itself runs in a Windows-created linked WSL worktree.
        with tempfile.TemporaryDirectory() as directory:
            repo=pathlib.Path(directory)
            subprocess.run(['git','init','-q',str(repo)],check=True)
            subprocess.run(['git','-C',str(repo),'-c','user.name=Offline Fixture','-c','user.email=fixture@example.invalid',
                            'commit','--allow-empty','-qm','fixture'],check=True)
            expected=subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,text=True).strip()
            with patch.object(runner,'REPO',repo):self.assertEqual(runner.git('rev-parse','HEAD'),expected)

    def test_workspace_root_resolves_dataset_in_main_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace=pathlib.Path(directory)
            for name in ('数据集','文档'):(workspace/name).mkdir()
            self.assertEqual(runner.workspace_root(workspace/'buildbench-team'),workspace)
            self.assertEqual(runner.workspace_root(workspace/'tmp/evident-baseline'),workspace)
