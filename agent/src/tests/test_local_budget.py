"""Explicit bounded local experiments retain defaults and durable charges."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.budget import CaseBudget, DEFAULT_CASE_TOKEN_LIMIT, MAX_CASE_TOKEN_LIMIT
from src.common import AgentError
from src.runtime_config import RuntimeConfig


class LocalBudgetTests(unittest.TestCase):
    def test_expanded_case_keeps_charges_on_restart_and_can_only_shrink(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'case.json'
            # This test checks charge persistence, not host clock resolution.
            # Clock rollback protections have their own controlled-clock tests.
            timing = {'clock':lambda:1000., 'wall_clock':lambda:1000.}
            budget = CaseBudget(token_limit=120000, state_path=path, **timing)
            pending = budget.reserve(1000, 512)
            budget.settle(pending, error='timeout')
            resumed = CaseBudget(token_limit=120000, state_path=path, **timing)
            self.assertEqual(resumed.summary()['unknown_reserved_tokens'], 2024)
            reduced = CaseBudget(token_limit=80000, state_path=path, **timing)
            self.assertEqual(reduced.summary()['token_limit'], 80000)
            self.assertEqual(CaseBudget(token_limit=120000, state_path=path, **timing).summary()['token_limit'], 80000)
        self.assertEqual(CaseBudget(token_limit=MAX_CASE_TOKEN_LIMIT).summary()["token_limit"], MAX_CASE_TOKEN_LIMIT)
        with self.assertRaises(ValueError):
            CaseBudget(token_limit=MAX_CASE_TOKEN_LIMIT + 1)
        self.assertEqual(CaseBudget().summary()['token_limit'], DEFAULT_CASE_TOKEN_LIMIT)

    def test_runtime_defaults_to_general_budget_and_enforces_configurable_ceiling(self):
        env = {'BB_AGENT_ALLOW_NETWORK': '1', 'BB_AGENT_PROVIDER': 'deepseek',
               'DEEPSEEK_API_KEY': 'synthetic-key', 'BB_AGENT_INPUT_CNY_PER_M': '2',
               'BB_AGENT_OUTPUT_CNY_PER_M': '8', 'BB_AGENT_PRICING_BASIS': 'test'}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(RuntimeConfig.from_env().token_limit, DEFAULT_CASE_TOKEN_LIMIT)
            os.environ['BB_AGENT_TOKEN_LIMIT'] = '120000'
            self.assertEqual(RuntimeConfig.from_env().token_limit, 120000)
            os.environ['BB_AGENT_TOKEN_LIMIT'] = str(MAX_CASE_TOKEN_LIMIT + 1)
            with self.assertRaises(AgentError):
                RuntimeConfig.from_env()
