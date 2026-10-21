import copy
import json
import pathlib
import tempfile
import unittest

from tools.evident_eval import runner
from tools.evident_eval.source import save, sha


class OutputSupplement(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.package = self.root / 'agent.zip'
        self.package.write_bytes(b'unchanged qualified agent')
        self.ids = [
            'launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502',
            'launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280',
        ]
        self.base = {
            'frozen': True, 'code_commit': 'host', 'package_sha256': sha(self.package),
            'case_ids': self.ids, 'mode': 'development', 'max_tool_rounds_per_attempt': 30,
            'max_output_tokens': 16000, 'timeout_seconds': 180, 'transport_retries': 2,
            'stagnation_rounds': 7, 'max_build_attempts': 0,
            'ledger_path': '/shared/existing-ledger.json',
            'provider': {'name': 'deepseek', 'model': 'deepseek-flash',
                         'protocol': 'responses', 'endpoint': 'https://api.deepseek.com/responses'},
            'source_archive': '/original/source.zip', 'source_archive_sha256': 'a' * 64,
            'controlled_runtime': {'delivery_policy': 'after_delivery', 'agent_total_seconds': 1200},
        }
        self.parent = self.root / 'primary-freeze.json'
        save(self.parent, {**self.base, 'case_ids': [*self.ids, 'other-primary-case']})
        self.config = {
            **copy.deepcopy(self.base), 'max_output_tokens': 196608,
            'result_scope': 'deepseek-seq-core-output-supplement',
            'output_limit_supplement': {
                'profile': 'seq-core-whole-file-v1', 'parent_freeze': str(self.parent),
                'parent_freeze_sha256': sha(self.parent),
            },
        }

    def check(self, value, frozen=None):
        runner.require_freeze(value, self.package, value['case_ids'], 'host',
                              copy.deepcopy(value) if frozen is None else frozen)

    def test_legacy_16000_is_preserved_and_cannot_silently_increase(self):
        self.check(self.base)
        with self.assertRaises(ValueError):
            self.check({**self.base, 'max_output_tokens': 196608})

    def test_explicit_separate_two_case_profile_accepts_unchanged_zip(self):
        self.check(self.config)
        self.assertEqual(json.loads(self.parent.read_text())['max_output_tokens'], 16000)
        self.assertEqual(self.package.read_bytes(), b'unchanged qualified agent')

    def test_parent_file_and_profile_are_pinned(self):
        frozen = copy.deepcopy(self.config)
        changed = copy.deepcopy(self.config)
        changed['output_limit_supplement']['profile'] = 'arbitrary'
        with self.assertRaises(ValueError): self.check(changed, frozen)
        self.parent.write_bytes(self.parent.read_bytes() + b' ')
        with self.assertRaises(ValueError): self.check(self.config)

    def test_no_other_cases_providers_budgets_or_agent_can_use_profile(self):
        changes = {
            'case_ids': [self.ids[0], 'other-primary-case'],
            'ledger_path': '/fresh/empty-ledger.json',
            'package_sha256': 'b' * 64,
            'provider': {**self.config['provider'], 'model': 'another-model'},
            'result_scope': 'deepseek-platform-rounds',
            'max_output_tokens': 393216,
            'controlled_runtime': {'delivery_policy': 'synchronous', 'agent_total_seconds': 1200},
        }
        for key, value in changes.items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.check({**self.config, key: value})

    def test_large_output_does_not_add_turns_requests_time_or_builds(self):
        for key, value in [('max_tool_rounds_per_attempt', 31), ('timeout_seconds', 600),
                           ('transport_retries', 3), ('max_build_attempts', 3)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.check({**self.config, key: value})
        changed = copy.deepcopy(self.config)
        changed['controlled_runtime']['agent_total_seconds'] = 1201
        with self.assertRaises(ValueError): self.check(changed)

    def test_larger_payload_is_reserved_before_transport_and_keeps_unknown_usage(self):
        import sys
        from unittest.mock import Mock
        sys.path.insert(0, str(runner.REPO / 'agents/evident-buildbench'))
        self.addCleanup(sys.path.remove, str(runner.REPO / 'agents/evident-buildbench'))
        from src.budget import Ledger, BudgetExceeded
        from src.provider import Provider
        ledger = Ledger(self.root / 'existing-ledger.json', limit=1)
        ledger.reserve('0.25', 'old-unknown')
        before = ledger.path.read_bytes()
        transport = Mock()
        provider = Provider('test-only', ledger, self.root / 'wire', transport=transport,
                            retries=2, max_output=196608, input_cny_per_m=1, output_cny_per_m=4)
        with self.assertRaises(BudgetExceeded): provider.request([], [], 'supplement')
        transport.assert_not_called()
        self.assertEqual(ledger.path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
