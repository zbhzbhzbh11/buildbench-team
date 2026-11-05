"""Mock development CLI startup only: no session, model, controller or build."""
from contextlib import redirect_stdout
import importlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


class DecisionSelectionDevelopmentCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.environment = self.root / 'environment.json'
        self.environment.write_text(json.dumps({'target_arch': 'aarch64'}), encoding='utf-8')
        self.env = {'BB_AGENT_ALLOW_NETWORK': '1', 'BB_AGENT_PROVIDER': 'deepseek',
            'DEEPSEEK_API_KEY': 'synthetic-key', 'BB_AGENT_INPUT_CNY_PER_M': '2',
            'BB_AGENT_OUTPUT_CNY_PER_M': '8', 'BB_AGENT_PRICING_BASIS': 'offline startup fixture',
            'BB_AGENT_MAX_OUTPUT': '1024', 'BB_AGENT_CONTEXT_BYTES': '8192',
            'BB_AGENT_RAG': '0', 'BB_AGENT_REPEATED_ACTION_LIMIT': '5'}
        # Literal baseline options protect existing development-session identity.
        self.baseline_options = {'max_output': 1024, 'input_price': 2.0, 'output_price': 8.0,
            'pricing_basis': 'offline startup fixture', 'context_bytes': 8192, 'rag_enabled': False,
            'candidate_review_enabled': True, 'transport_retries': 0, 'protocol_retries': 8,
            'repeated_action_limit': 5}

    def startup(self, switch=None):
        environment = dict(self.env)
        if switch is not None:
            environment['BB_AGENT_DECISION_EVIDENCE_SELECTION'] = switch
        with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[3]), *sys.path]):
            cli = importlib.import_module('tools.development_runner')
        argv = ['--workspace', str(self.root / 'workspace'), '--output', str(self.root / 'output'),
            '--environment', str(self.environment), '--ledger', str(self.root / 'ledger.json'),
            '--budget-cny', '1', '--seconds', '60']
        with patch.dict(os.environ, environment, clear=True), \
                patch('src.case_loader.Workspace.load', return_value=SimpleNamespace(metadata={'case_id': 'fixture'})), \
                patch('src.providers.Provider'), patch('src.budget.Ledger'), patch('src.budget.CaseBudget'), \
                patch.object(cli, 'FullBuildBackend'), patch.object(cli, 'DevelopmentRunner') as runner, \
                patch.object(cli, 'repair', side_effect=AssertionError('No controller execution')), \
                patch('subprocess.Popen', side_effect=AssertionError('No build execution')), \
                redirect_stdout(io.StringIO()):
            runner.return_value.run.return_value = {'status': 'verified_success'}
            self.assertEqual(cli.main(argv), 0)
        return runner.call_args.kwargs['run_options']

    def test_default_and_explicitly_disabled_options_keep_existing_session_identity(self):
        for switch in (None, '0'):
            with self.subTest(switch=switch):
                self.assertEqual(self.startup(switch), self.baseline_options)

    def test_enabled_switch_reaches_the_development_runner(self):
        self.assertEqual(self.startup('1'),
                         {**self.baseline_options, 'decision_evidence_selection': True})
