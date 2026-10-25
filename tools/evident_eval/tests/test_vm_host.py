"""Native host infrastructure tests. No Agent or VM commands."""
import os
import pathlib
import tempfile
import unittest
from tools.evident_eval import platform_rounds, runner


class VMHostTests(unittest.TestCase):
    def test_runner_git_reads_normal_clone_without_treating_git_dir_as_file(self):
        head=runner.git('rev-parse','HEAD')
        self.assertRegex(head,r'^[0-9a-f]{40}$')

    def test_writer_is_portable_and_refuses_simultaneous_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            with platform_rounds.writer(pathlib.Path(tmp)):
                with self.assertRaises(ValueError):
                    with platform_rounds.writer(pathlib.Path(tmp)): self.fail('second owner entered')
            with platform_rounds.writer(pathlib.Path(tmp)): pass


if __name__=='__main__': unittest.main()
