"""Exercise the Runner exception boundary offline, before any Agent import."""
import contextlib
import json
from pathlib import Path
import tempfile
import time
import types
import unittest
from unittest.mock import patch

from tools.evident_eval import controlled_runtime as runtime


class ExecutionDiagnostics(unittest.TestCase):
    def fail_during_initialization(self, error):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            (workspace/'output').mkdir()
            job = dict(workspace=str(workspace), config={'controlled_runtime': {}},
                       started_monotonic=time.monotonic(), seconds=30,
                       case={'case_id': 'offline-initialization-fixture'})
            budget = types.SimpleNamespace(guard=contextlib.nullcontext)
            # Stop at the first configuration check. There is no credential
            # read, Agent import, ledger operation, process launch or HTTP call.
            with patch.object(runtime, 'WallBudget', return_value=budget), \
                 patch.object(runtime, '_provider_parameters', side_effect=error), \
                 patch.object(runtime, '_kill_owned') as cleanup, \
                 patch.object(runtime, '_callable') as factory:
                result = runtime.execute(job, 'offline-placeholder')
            factory.assert_not_called()
            cleanup.assert_called_once()
            self.assertEqual(result, json.loads(
                (workspace/'output/controlled-agent-result.json').read_bytes()))
            self.assertEqual(result['model_status'], 'environment_error')
            self.assertEqual(result['build_status'], 'unverified')
            self.assertEqual(result['model_rounds'], 0)
            self.assertEqual(result['build_attempts'], 0)
            return result

    def test_external_round_identity_error_keeps_its_specific_code(self):
        result = self.fail_during_initialization(
            ValueError('external_round_evidence_identity_mismatch'))
        self.assertEqual(result['stop_reason'], 'ValueError')
        self.assertEqual(result.get('error_code'),
                         'external_round_evidence_identity_mismatch')
        self.assertEqual(result.get('error_stage'), 'agent_initialization')

    def test_other_known_input_and_configuration_errors_remain_distinguishable(self):
        for code in ('independent_quality_feedback_binding_mismatch',
                     'initial_log_empty', 'controlled_provider_config_invalid',
                     'controlled_personal_development_provider_required',
                     'provider_pricing_invalid',
                     'controlled_case_requires_explicit_environment',
                     'broker_guest_requires_frozen_provider',
                     'credential_unavailable'):
            with self.subTest(code=code):
                result = self.fail_during_initialization(ValueError(code))
                self.assertEqual(result.get('error_code'), code)
                self.assertEqual(result.get('error_stage'), 'agent_initialization')

    def test_arbitrary_error_text_and_paths_are_not_published(self):
        messages = ('Authorization: Bearer offline-canary-token /private/local-file',
                    'external_round_evidence_identity_mismatch: private suffix',
                    'external_round_evidence_identity_mismatch\nprivate suffix')
        for message in messages:
            with self.subTest(message=message):
                result = self.fail_during_initialization(ValueError(message))
                self.assertEqual(result.get('error_code'), 'unclassified_execution_error')
                self.assertEqual(result['stop_reason'], 'ValueError')
                self.assertNotIn(message, json.dumps(result))

    def test_matching_text_from_an_unexpected_exception_type_is_unclassified(self):
        result = self.fail_during_initialization(
            RuntimeError('external_round_evidence_identity_mismatch'))
        self.assertEqual(result.get('error_code'), 'unclassified_execution_error')
        self.assertEqual(result['stop_reason'], 'RuntimeError')


if __name__ == '__main__':
    unittest.main()
