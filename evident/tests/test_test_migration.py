import unittest
from tools.repair.edit_guard import review_change,EditRejected


class TestMigrationTests(unittest.TestCase):
    def test_standalone_test_module_cannot_disable_a_backend_fixture(self):
        before='BACKENDS = [python_backend, c_backend]\ndef test_algorithm():\n assert distance("a", "b") == 1\n'
        after='BACKENDS = [python_backend]\ndef test_algorithm():\n assert distance("a", "b") == 1\n'
        for name in ['library/test.py','library/tests.py']:
            with self.subTest(name=name), self.assertRaises(EditRejected):
                review_change(name,before,after)

    def test_mock_kwargs_match_original_not_changed_production(self):
        before='lock.acquire.assert_called_with()\n'
        after='lock.acquire.assert_called_with(blocking=False)\n'
        review_change('tests/test_lock.py',before,after,migration_evidence={'original_source':'lock.acquire(blocking=False)\n'})
        with self.assertRaises(EditRejected):
            review_change('tests/test_lock.py',before,after,migration_evidence={'original_source':'lock.acquire()\n'})

    def test_argument_or_assertion_deletion_not_compatible(self):
        with self.assertRaises(EditRejected):
            review_change('tests/test_lock.py','lock.acquire.assert_called_with(1)\n','lock.acquire.assert_called_with(blocking=False)\n',migration_evidence={'original_source':'lock.acquire(blocking=False)'})
        with self.assertRaises(EditRejected):
            review_change('tests/test_x.py','assert x == 3','assert x',migration_evidence={'original_source':'x=3'})

    def test_conflicting_original_calls_do_not_authorize(self):
        with self.assertRaises(EditRejected):
            review_change('tests/test_lock.py','lock.acquire.assert_called_with()','lock.acquire.assert_called_with(blocking=False)',migration_evidence={'original_source':'lock.acquire(blocking=False)\nlock.acquire(blocking=True)'})
