import unittest

from src.common import AgentError
from src.policy_guard import reject_test_weakening


class TestPolicyIntegration(unittest.TestCase):
    def test_embedded_renamed_test_is_guarded(self):
        with self.assertRaises(AgentError):
            reject_test_weakening('lib/ordinary.rs', '#[test] fn a() { assert!(answer()); }', '')

    def test_trusted_build_reference_protects_renamed_ml(self):
        with self.assertRaises(AgentError):
            reject_test_weakening('lib/probe.ml', 'run_real_check ();', 'Disabled "unsupported"',
                                  {'lib/dune': '(test (name probe))'})

    def test_ordinary_production_compatibility_is_allowed(self):
        reject_test_weakening('lib/ordinary.c', 'int x = 1;', 'int x = 2;')

    def test_python_import_compatibility_is_allowed(self):
        reject_test_weakening('test_api.py', 'from old_api import answer\ndef test_a():\n    assert answer()\n',
                              'from new_api import answer\ndef test_a():\n    assert answer()\n')
