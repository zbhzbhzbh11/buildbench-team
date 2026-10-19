import copy
import pathlib
import tempfile
import unittest
from tools.evident_eval.delivery import BuildFeedback
from tools.evident_eval.runner import require_freeze
from tools.evident_eval.source import sha


class FeedbackContract(unittest.TestCase):
    def test_zero_retry_comparison_policy_requires_explicit_freeze(self):
        with tempfile.TemporaryDirectory() as directory:
            package=pathlib.Path(directory)/'agent.zip';package.write_bytes(b'frozen')
            config=dict(frozen=True,code_commit='abc',package_sha256=sha(package),case_ids=['toy'],mode='development',
                max_tool_rounds_per_attempt=30,max_output_tokens=16000,timeout_seconds=180,transport_retries=0,
                stagnation_rounds=7,max_build_attempts=3,validation_mode='practical-v29')
            with self.assertRaisesRegex(ValueError,'frozen_parameters_changed'):
                require_freeze(config,package,['toy'],'abc',copy.deepcopy(config))
            config['transport_policy']='stop-on-first-http-error'
            require_freeze(config,package,['toy'],'abc',copy.deepcopy(config))
    def test_build_pass_and_abi_hold_remain_separate(self):
        class Builder:
            contract = {'contract_sha256': 'frozen'}
            def __call__(self, candidate):
                return {'candidate_hash': candidate, 'status': 'review_required',
                        'package_build_status': 'succeeded', 'artifacts': ['verified'],
                        'quality': {'status': 'review_required', 'findings': ['symbol_coverage_changed']},
                        'valid_repair': False}
        builder = Builder()
        result = BuildFeedback(builder)('candidate')
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['quality']['status'], 'review_required')
        self.assertFalse(result['valid_repair'])
        self.assertEqual(builder('candidate')['status'], 'review_required')
        self.assertEqual(result['acceptance_status'], 'review_required')

    def test_bypass_and_delivery_errors_never_become_build_success(self):
        for status in ('review_rejected', 'source_export_failed', 'invalid_artifacts'):
            class Builder:
                contract = {}
                def __call__(self, candidate):
                    return {'candidate_hash': candidate, 'status': status,
                            'package_build_status': 'succeeded', 'valid_repair': False}
            with self.subTest(status=status):
                self.assertEqual(BuildFeedback(Builder())('candidate')['status'], 'build_failed')

    def test_unverified_and_environment_errors_preserved(self):
        for status in ('unverified', 'environment_error', 'timeout'):
            class Builder:
                contract = {}
                def __call__(self, candidate): return {'status': status}
            self.assertEqual(BuildFeedback(Builder())('candidate')['status'], status)
