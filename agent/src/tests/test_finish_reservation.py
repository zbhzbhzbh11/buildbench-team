"""Last-call finalization contracts, using real context and wire serialization."""
from __future__ import annotations

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from src.budget import CaseBudget, Ledger
from src.common import digest
from src.context_manager import ContextManager
from src.providers import Provider
from src.request_planner import RequestPlanner
from src.tool_registry import specs


class FinishReservationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.ledger = Ledger(Path(temporary.name) / 'ledger.json')
        self.provider = self.make_provider()
        initial = {'case': {'case_id': 'synthetic'}, 'environment': {},
            'failure_summary': {'candidates': [{'line': 1, 'text': 'unsupported option'}]},
            'available_tools': [item['name'] for item in specs()],
            'log_windows': [{'line_start': 1, 'text': '1: unsupported option\n'}]}
        old_hash = digest(b'old source')
        diagnosis = {'stage': 'compile', 'status': 'hypothesis', 'log_lines': [1],
            'hypothesis': 'Observed unsupported option', 'supporting_evidence': ['log line 1'],
            'opposing_evidence': [], 'missing_information': [],
            'next_step': 'Apply the source-bound candidate', 'source_versions': {'input/main.c': old_hash}}
        candidate = {'candidate_sha256': digest(b'current source'),
            'modified_paths': ['input/main.c'], 'verification_status': 'unverified'}
        self.context = ContextManager(initial, 'b' * 64, diagnosis, candidate)
        self.context.sync({'input/main.c': candidate['candidate_sha256']})
        self.context.workflow = {'workflow_phase': 'check', 'candidate_state': 'applied',
            'expected_next_actions': ['read_file for consistency', 'finish'],
            'checkpoint_reason': 'Check the current candidate', 'gaps': [], 'candidate_plan': None}

    def make_provider(self, *, protocol='chat_completions', mode='native', provider_id='deepseek', parameters=None):
        return Provider('https://example.invalid/v1', 'synthetic-secret-key', 'synthetic-model',
            provider_id=provider_id, protocol=protocol, mode=mode,
            parameters=parameters or {}, tool_specs=specs())

    def plan(self, *, remaining_calls=1, budget=None, context=None, planner=None):
        return (planner or RequestPlanner(4096)).plan(self.provider, 'system', context or self.context,
            budget or CaseBudget(), self.ledger, stage='case1', input_price=2, output_price=8,
            pricing_basis='synthetic conservative', remaining_calls=remaining_calls)

    def test_last_native_request_advertises_only_finish_and_charges_that_frozen_body(self):
        # Advertising every source/edit tool on the final call recreates the
        # consumed-last-read failure even when the budget phase says finalize.
        original_registry = deepcopy(self.provider.specs)
        original_choice = self.provider.payload('system', [], 1024)['tool_choice']
        budget = CaseBudget(max_calls=1)
        plan = self.plan(budget=budget)
        self.assertIsNone(plan.code)
        wire = json.loads(plan.body)
        self.assertEqual([item['function']['name'] for item in wire['tools']], ['finish'])
        self.assertEqual(wire['tool_choice'], {'type': 'function', 'function': {'name': 'finish'}})
        self.assertEqual(original_choice, self.provider.capabilities.tool_choice)
        self.assertEqual(self.provider.payload('system', [], 1024)['tool_choice'], original_choice)
        self.assertEqual(plan.allowed_tools, ('finish',))
        self.assertEqual(plan.body, self.provider.prepare('system', plan.history, plan.max_output,
            allowed_tools=['finish']))
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
        self.assertEqual(self.provider.specs, original_registry)
        self.assertEqual(len(self.provider.payload('system', [], 1024)['tools']), 8)
        self.assertEqual((budget.calls, self.ledger.summary()['attempts']), (0, 0))

    def test_final_context_overrides_stale_next_step_without_refreshing_diagnosis(self):
        # Compaction must not turn the last-call instruction back into a source
        # read, and displaying finalization must not bless the stale hypothesis.
        original = deepcopy(self.context.diagnosis)
        original_workflow = deepcopy(self.context.workflow)
        for level in range(3):
            with self.subTest(level=level):
                history, _ = self.context.rebuild(level, {'remaining_calls': 1, 'phase': 'finalize',
                    'remaining_tokens': 80000, 'context_history_byte_limit': 0})
                facts = json.loads(history[0]['content'])
                self.assertEqual(facts['repair_workflow']['workflow_phase'], 'finalize')
                self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['finish'])
                self.assertEqual(facts['current_diagnosis']['status'], 'stale_after_source_change')
                self.assertEqual(facts['current_diagnosis']['next_action'], 'finish')
                self.assertIn('finish', facts['current_diagnosis']['next_step'].lower())
                self.assertEqual(facts['final_call']['required_action'], 'finish')
                self.assertTrue(facts['final_call']['alone'])
                self.assertEqual(facts['final_call']['verification_status'], 'unverified')
                self.assertIn('stale_diagnosis', facts['final_call']['limitations'])
        self.assertEqual(self.context.diagnosis, original)
        self.assertEqual(self.context.workflow, original_workflow)

    def test_last_call_without_candidate_requests_honest_finish(self):
        self.context.candidate['modified_paths'] = []
        self.context.workflow['candidate_state'] = 'none'
        plan = self.plan()
        facts = json.loads(plan.history[0]['content'])
        self.assertEqual(facts['final_call']['candidate_available'], False)
        self.assertIn('no_applied_candidate', facts['final_call']['limitations'])
        self.assertEqual(facts['current_diagnosis']['next_action'], 'finish')

    def test_last_json_request_keeps_finish_instruction_and_strict_action_parser(self):
        self.provider = self.make_provider(mode='json')
        plan = self.plan()
        facts = json.loads(plan.history[0]['content'])
        self.assertEqual(facts['final_call']['required_action'], 'finish')
        self.assertEqual(plan.allowed_tools, ('finish',))
        self.assertNotIn('tools', json.loads(plan.body))
        unknown = self.provider.parse({'choices': [{'finish_reason': 'stop',
            'message': {'content': '{"action":"shell"}'}}]})
        self.assertEqual(unknown.error, 'unknown_tool')
        malformed = self.provider.parse({'choices': [{'finish_reason': 'stop',
            'message': {'content': '{"action":"finish","unrecognized":true}'}}]})
        self.assertEqual(malformed.error, 'invalid_tool_parameters')

    def test_final_call_has_no_future_estimates_and_keeps_unknown_usage_charged(self):
        budget = CaseBudget(max_calls=2)
        unknown = budget.reserve(300, 700)
        budget.settle(unknown, error='timeout')
        global_unknown = self.ledger.reserve('deepseek', 'case1', 300, 700, 2, 8, 'synthetic conservative')
        self.ledger.settle(global_unknown, error='timeout')
        before_case, before_global = budget.summary(), self.ledger.summary()
        plan = self.plan(budget=budget)
        future = plan.metrics['planned_followup_reservation']
        self.assertEqual((future['estimated_calls'], future['estimated_tokens']), (0, 0))
        self.assertEqual(future['total_estimated_calls'], 1)
        self.assertEqual(future['total_estimated_tokens'], plan.metrics['reserved_tokens'])
        self.assertTrue(future['fits_remaining_calls'])
        self.assertEqual(budget.summary()['records'], before_case['records'])
        self.assertEqual(budget.summary()['unknown_reserved_tokens'], 1512)
        self.assertEqual(self.ledger.summary(), before_global)

    def test_followup_room_includes_current_call_in_call_and_token_budget(self):
        self.context.workflow['workflow_phase'] = 'locate'
        budget = CaseBudget(token_limit=40000)
        plan = self.plan(remaining_calls=2, budget=budget)
        future = plan.metrics['planned_followup_reservation']
        self.assertLessEqual(future['estimated_calls'], 1)
        self.assertEqual(future['total_estimated_calls'], 1 + future['estimated_calls'])
        self.assertLessEqual(future['total_estimated_calls'], 2)
        self.assertEqual(future['total_estimated_tokens'],
            plan.metrics['reserved_tokens'] + future['estimated_tokens'])
        self.assertEqual(future['fits_remaining_tokens'],
            future['total_estimated_tokens'] <= budget.summary()['remaining_tokens'])

    def test_incomplete_previous_output_cannot_reopen_tools_on_last_call(self):
        self.context.last_error = 'output_incomplete'
        planner = RequestPlanner(16000)
        planner.previous_output = 4096
        budget = CaseBudget(max_calls=1)
        plan = self.plan(planner=planner, budget=budget)
        self.assertIsNone(plan.code)
        self.assertEqual(plan.metrics['phase'], 'finalize')
        self.assertEqual(plan.max_output, min(planner.configured_cap, 4096))
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
        self.assertTrue(budget.preview(len(plan.body), plan.max_output)['fits'])
        self.assertEqual(plan.allowed_tools, ('finish',))
        self.assertEqual([item['function']['name'] for item in json.loads(plan.body)['tools']], ['finish'])
        self.assertEqual((budget.calls, self.ledger.summary()['attempts']), (0, 0))

    def test_provider_subset_is_scoped_to_one_request_and_preserves_strict_schema(self):
        # Restricting one native request must not overwrite the registry or
        # loosen the remaining tool's schema, including nullable optionals.
        self.provider = self.make_provider(protocol='responses', provider_id='openai', parameters={'strict': True})
        original = self.provider.prepare('system', [], 1024)
        subset = json.loads(self.provider.prepare('system', [], 1024, allowed_tools=['finish']))
        self.assertEqual([item['name'] for item in subset['tools']], ['finish'])
        self.assertTrue(subset['tools'][0]['strict'])
        self.assertEqual(subset['tools'][0]['parameters']['required'], ['message'])
        self.assertFalse(subset['tools'][0]['parameters']['additionalProperties'])
        self.assertEqual(self.provider.prepare('system', [], 1024), original)
        self.assertEqual(subset['tool_choice'], {'type': 'function', 'name': 'finish'})
        self.assertEqual(json.loads(original)['tool_choice'], self.provider.capabilities.tool_choice)
        for invalid in ([], ['shell'], ['finish', 'finish'], 'finish'):
            with self.subTest(allowed_tools=invalid), self.assertRaises(ValueError):
                self.provider.prepare('system', [], 1024, allowed_tools=invalid)


if __name__ == '__main__':
    unittest.main()
