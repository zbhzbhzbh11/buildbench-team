import pathlib
import subprocess
import unittest
import tempfile

from tools.evident_eval import runner


class RunnerWorkspace(unittest.TestCase):
    def test_main_checkout_git_identity_is_read_without_a_worktree_marker_file(self):
        expected=subprocess.check_output(['git','rev-parse','HEAD'],cwd=runner.REPO,text=True).strip()
        self.assertEqual(runner.git('rev-parse','HEAD'),expected)

    def test_workspace_root_resolves_dataset_in_main_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace=pathlib.Path(directory)
            for name in ('数据集','文档'):(workspace/name).mkdir()
            self.assertEqual(runner.workspace_root(workspace/'buildbench-team'),workspace)
            self.assertEqual(runner.workspace_root(workspace/'tmp/evident-baseline'),workspace)
