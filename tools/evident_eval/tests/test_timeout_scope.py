import unittest
from tools.evident_eval.locked_builder import timeout_scope


class TimeoutScope(unittest.TestCase):
    def test_official_policy_is_known_without_claiming_identical_local_start(self):
        for backend in ['deb-obs-build','local-frozen-image-dpkg-v1']:
            with self.subTest(backend=backend):
                scope=timeout_scope(backend)
                self.assertEqual(scope['official_new_task_seconds'],14400)
                self.assertTrue(scope['official_includes_environment_preparation'])
                self.assertEqual(scope['old_task_policy'],'saved task budget retained')
                self.assertFalse(scope['local_matches_official_scope'])
                self.assertTrue(scope['local_excluded_stages'])
