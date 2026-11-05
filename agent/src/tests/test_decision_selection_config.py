"""Offline switch parsing and entrypoint routing; no model dispatch or build."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.common import AgentError, write_json
from src.runtime_config import RuntimeConfig


class DecisionSelectionConfigTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.token = self.root / 'token'
        self.token.write_text('synthetic-platform-token', encoding='utf-8')

    def environment(self, hosted):
        if hosted:
            return {'BB_MODEL_BASE_URL': 'http://127.0.0.1:12345/v1',
                    'BB_MODEL_NAME': 'platform-alias', 'BB_MODEL_TOKEN_FILE': str(self.token)}
        return {'BB_AGENT_ALLOW_NETWORK': '1', 'BB_AGENT_PROVIDER': 'deepseek',
                'DEEPSEEK_API_KEY': 'synthetic-key', 'BB_AGENT_INPUT_CNY_PER_M': '2',
                'BB_AGENT_OUTPUT_CNY_PER_M': '8', 'BB_AGENT_PRICING_BASIS': 'offline fixture'}

    def test_switch_defaults_to_disabled_for_both_profiles(self):
        for hosted in (False, True):
            with self.subTest(hosted=hosted), patch.dict(os.environ, self.environment(hosted), clear=True):
                config = RuntimeConfig.from_env()
                self.assertIs(config.public().get('decision_evidence_selection'), False)

    def test_only_zero_and_one_are_accepted_for_both_profiles(self):
        for hosted in (False, True):
            for value, expected in (('0', False), ('1', True)):
                environment = {**self.environment(hosted), 'BB_AGENT_DECISION_EVIDENCE_SELECTION': value}
                with self.subTest(hosted=hosted, value=value), patch.dict(os.environ, environment, clear=True):
                    self.assertIs(RuntimeConfig.from_env().public().get('decision_evidence_selection'), expected)
            for value in ('', 'true', 'false', '2', ' 1', '1 '):
                environment = {**self.environment(hosted), 'BB_AGENT_DECISION_EVIDENCE_SELECTION': value}
                with self.subTest(hosted=hosted, value=value), patch.dict(os.environ, environment, clear=True):
                    with self.assertRaisesRegex(AgentError, 'invalid_decision_evidence_selection_switch'):
                        RuntimeConfig.from_env()

    def test_entrypoint_passes_the_switch_for_both_profiles(self):
        from src.main import _run_main

        for name in ('input', 'work/repo/input', 'output'):
            (self.root / name).mkdir(parents=True)
        write_json(self.root / 'input/case.json',
                   {'case_id': 'switch-fixture', 'platform': {'target_arch': 'arm64'}})
        (self.root / 'input/initial-build.log').write_text('value.c:1: error: bad value\n', encoding='utf-8')
        (self.root / 'work/repo/input/value.c').write_text('int value = 1;\n', encoding='utf-8')
        for hosted in (False, True):
            for enabled in (False, True):
                environment = {**self.environment(hosted), 'BB_WORKSPACE': str(self.root)}
                with self.subTest(hosted=hosted, enabled=enabled), patch.dict(os.environ, environment, clear=True):
                    config = RuntimeConfig.from_env()
                    # Keep the route assertion independent of env parsing failures.
                    config.decision_evidence_selection = enabled
                    with patch('src.main.run', return_value={'termination': {'kind': 'model_finished'}}) as controller, \
                            patch('src.providers.Provider.complete_prepared', side_effect=AssertionError('No model calls')), \
                            patch('subprocess.Popen', side_effect=AssertionError('No build execution')):
                        self.assertEqual(_run_main(config), 0)
                    self.assertIs(controller.call_args.kwargs.get('decision_evidence_selection'), enabled)


if __name__ == '__main__':
    unittest.main()
