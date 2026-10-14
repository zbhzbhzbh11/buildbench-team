"""Explicit bounded local experiments retain defaults and durable charges."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.budget import CaseBudget
from src.common import AgentError
from src.runtime_config import RuntimeConfig


class LocalBudgetTests(unittest.TestCase):
    def test_expanded_case_keeps_charges_on_restart_and_can_only_shrink(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'case.json'
            budget = CaseBudget(token_limit=120000, state_path=path)
            pending = budget.reserve(1000, 512)
            budget.settle(pending, error='timeout')
            resumed = CaseBudget(token_limit=120000, state_path=path)
            self.assertEqual(resumed.summary()['unknown_reserved_tokens'], 2024)
            reduced = CaseBudget(token_limit=80000, state_path=path)
            self.assertEqual(reduced.summary()['token_limit'], 80000)
            self.assertEqual(CaseBudget(token_limit=120000, state_path=path).summary()['token_limit'], 80000)
        with self.assertRaises(ValueError):
            CaseBudget(token_limit=120001)
        self.assertEqual(CaseBudget().summary()['token_limit'], 80000)

    def test_runtime_requires_explicit_increase_and_caps_it_at_120000(self):
        env = {'BB_AGENT_ALLOW_NETWORK': '1', 'BB_AGENT_PROVIDER': 'deepseek',
               'DEEPSEEK_API_KEY': 'synthetic-key', 'BB_AGENT_INPUT_CNY_PER_M': '2',
               'BB_AGENT_OUTPUT_CNY_PER_M': '8', 'BB_AGENT_PRICING_BASIS': 'test'}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(RuntimeConfig.from_env().token_limit, 80000)
            os.environ['BB_AGENT_TOKEN_LIMIT'] = '120000'
            self.assertEqual(RuntimeConfig.from_env().token_limit, 120000)
            os.environ['BB_AGENT_TOKEN_LIMIT'] = '120001'
            with self.assertRaises(AgentError):
                RuntimeConfig.from_env()
