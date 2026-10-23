import unittest


class PrepareEnvironmentTests(unittest.TestCase):
    def test_preparation_checks_release_and_keeps_repository_verification(self):
        try:
            from tools.evident_eval.prepare_environment import preparation_script
        except ImportError:
            self.fail('reproducible local-image environment preparation is missing')
        script=preparation_script('https://mirrors.tuna.tsinghua.edu.cn',True)
        self.assertIn('VERSION_ID',script)
        self.assertIn('APT::Update::Error-Mode=any',script)
        self.assertIn('installed-packages.txt',script)
        self.assertNotIn('--allow-unauthenticated',script)
        self.assertNotIn('Verify-Peer=false',script)
        for value in ('http://mirror.invalid','https://user:pass@mirror.invalid','https://mirror.invalid/a'):
            with self.assertRaises(ValueError):preparation_script(value,False)

