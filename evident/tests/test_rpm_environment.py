"""Execute build-environment guards in the actual pinned Linux shell, opt-in."""
import os
import subprocess
import unittest
from tools.validation.docker_build import _environment_setup_script

IMAGE = 'sha256:d5ab38cbbae6bdd93f70f2767e36fb384a1150bda3269aa1e82f4da3e02bd228'


class DefaultEnvironmentConfigTests(unittest.TestCase):
    def test_default_docker_config_selects_target_python(self):
        from config_utils import load_config
        from tools.validation.docker_build import _cfg
        from unittest.mock import patch
        with patch.dict(os.environ, {}, clear=True):
            config = load_config()
        self.assertEqual(_cfg(config, 'target_python'), '/usr/bin/python3.13')
        self.assertEqual(_cfg(config, 'target_python_version'), '3.13')


@unittest.skipUnless(os.getenv('EVIDENT_TEST_DOCKER_GUARDS') == '1', 'requires local pinned Docker image')
class EnvironmentGuardTests(unittest.TestCase):
    def run_shell(self, setup, target='/tmp/fixture/python3'):
        script = 'set -e\nmkdir -p /tmp/fixture\n' + setup + '\n' + _environment_setup_script(target, '3.13', True)
        return subprocess.run(['docker', 'run', '--rm', '--pull', 'never', '--platform', 'linux/riscv64',
            IMAGE, 'bash', '-c', script], capture_output=True, encoding='utf-8', errors='replace', timeout=40)

    def test_wrong_python_is_environment_error_before_build(self):
        proc = self.run_shell("printf '#!/bin/sh\\necho 3.14\\n' > /tmp/fixture/python3\nchmod +x /tmp/fixture/python3")
        self.assertEqual(proc.returncode, 88)
        self.assertIn('Target Python mismatch', proc.stdout)

    def test_missing_python_is_not_a_source_failure(self):
        proc = self.run_shell('true', '/tmp/fixture/missing-python')
        self.assertEqual(proc.returncode, 88)
        self.assertIn('Target Python unavailable', proc.stdout)

    def test_broken_magic_is_environment_error(self):
        setup = "printf '#!/bin/sh\\necho 3.13\\n' > /tmp/fixture/python3\nprintf '#!/bin/sh\\nexit 1\\n' > /tmp/fixture/file\nchmod +x /tmp/fixture/*\nexport PATH=/tmp/fixture:$PATH"
        proc = self.run_shell(setup)
        self.assertEqual(proc.returncode, 88)
        self.assertIn('Magic environment check failed', proc.stdout)


if __name__ == '__main__':
    unittest.main()
