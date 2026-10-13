"""Offline native-wire development regressions; no transport or build is run."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from src.budget import CaseBudget, Ledger
from src.common import digest
from src.context_manager import ContextManager
from src.controller import SYSTEM
from src.providers import Provider
from src.repair_workflow import RepairWorkflow
from src.request_planner import RequestPlanner
from src.tests import test_runtime as runtime_fixture
from src.tool_registry import specs


class DevelopmentFinishWireTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runtime_fixture.RuntimeTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_last_native_request_starts_compact_instead_of_expanding_finish_probe(self):
        # A real source receipt and native pair enter Controller -> observe ->
        # workflow -> rebuild -> planner. Only the transport is an offline script.
        source = 'int value = 1;\n' * 360
        self.fixture.file.write_bytes(source.encode('utf-8'))
        report, provider, ledger = self.fixture.run_script([
            {'action': 'read_file', 'path': 'input/main.c'},
            {'action': 'finish', 'message': 'No candidate applied. Target build not run.'}],
            protocol_profile='deepseek', native_chat=True, max_attempts=2)
        final = report['requests'][-1]
        body = json.loads(provider.bodies[-1])
        facts = json.loads(body['messages'][1]['content'])
        self.assertEqual(final['adjustments'][0]['level'], 2)
        self.assertEqual(final['max_output'], 512)
        self.assertEqual([x['function']['name'] for x in body['tools']], ['finish'])
        self.assertEqual(facts['budget']['allowed_tools'], ['finish'])
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['finish'])
        self.assertEqual(final['reserved_tokens'], len(provider.bodies[-1]) + 512 + 512)
        self.assertEqual(final['body_sha256'], digest(provider.bodies[-1]))
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(report['http_attempts'], 2)
        self.assertEqual(ledger.summary()['attempts'], 2)
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(self.fixture.file.read_text(encoding='utf-8'), source)
        audit = json.loads((self.fixture.output / 'history.json').read_text(encoding='utf-8'))
        observed = [json.loads(item['content']) for item in audit if item.get('role') == 'tool']
        self.assertEqual(observed[0]['content'], source)
        for path, ranges in final['model_visible_source_ranges'].items():
            self.assertEqual(ranges, facts['sources'][path]['model_visible_ranges'])
            for fragment in facts['sources'][path]['fragments']:
                self.assertEqual(fragment['content'], source[fragment['offset']:fragment['end_offset']])

    def test_finish_scope_rejects_body_only_and_truncated_native_calls(self):
        for protocol in ('responses', 'chat_completions'):
            for failure in ('body', 'truncated'):
                with self.subTest(protocol=protocol, failure=failure):
                    self.fixture.setUp()
                    self.addCleanup(self.fixture.doCleanups)
                    decision = {'action': 'finish', 'message': 'No candidate. Target unverified.'}
                    if failure == 'body':
                        envelope = ({'status': 'completed', 'usage': {'input_tokens': 30, 'output_tokens': 20},
                            'output': [{'type': 'message', 'role': 'assistant', 'content': [
                                {'type': 'output_text', 'text': json.dumps(decision)}]}]}
                            if protocol == 'responses' else {'usage': {'prompt_tokens': 30, 'completion_tokens': 20},
                            'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': json.dumps(decision)}}]})
                    else:
                        envelope = self.fixture.native_envelope(protocol, 0, decision, 'Closing.',
                            status='incomplete' if protocol == 'responses' else 'length')
                    report, provider, ledger = self.fixture.run_script([{'raw_envelope': envelope}],
                        protocol_profile='deepseek', native_chat=protocol == 'chat_completions', max_attempts=1)
                    self.assertNotEqual(report['termination']['kind'], 'model_finished')
                    self.assertEqual(report['requests'][0]['allowed_tools'], ['finish'])
                    self.assertFalse(report['candidate']['modified_paths'])
                    self.assertEqual(ledger.summary()['attempts'], 1)

    def test_native_finish_with_accompanying_prose_executes_only_its_declared_call(self):
        for protocol in ('responses', 'chat_completions'):
            with self.subTest(protocol=protocol):
                self.fixture.setUp()
                self.addCleanup(self.fixture.doCleanups)
                envelope = self.fixture.native_envelope(protocol, 0,
                    {'action': 'finish', 'message': 'No candidate. Target build not run.'},
                    'Narration only: read_file or apply_edits here is not an action.')
                report, provider, ledger = self.fixture.run_script([{'raw_envelope': envelope}],
                    protocol_profile='deepseek', native_chat=protocol == 'chat_completions', max_attempts=1)
                self.assertEqual(report['termination']['kind'], 'model_finished')
                self.assertEqual(report['source_versions'], {})
                self.assertEqual(report['candidate']['modified_paths'], [])
                self.assertEqual(ledger.summary()['attempts'], 1)


class DevelopmentPlannerPayloadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.ledger = Ledger(self.root / 'ledger.json')
        self.provider = Provider('https://example.invalid/v1', 'synthetic-key', 'synthetic-model',
            provider_id='deepseek', protocol='responses', mode='native', parameters={}, tool_specs=specs())

    def context(self, padding=0):
        initial = {'case': {'case_id': 'synthetic'}, 'environment': {'observed_metadata': 'x' * padding},
            'available_tools': [x['name'] for x in specs()],
            'failure_summary': {'candidates': [{'line': 1, 'text': 'unsupported flag'}]},
            'log_windows': [{'line_start': 1, 'text': '1: unsupported flag\n'}]}
        diagnosis = {'stage': 'compile', 'status': 'hypothesis', 'log_lines': [1],
            'hypothesis': 'Observed failure', 'supporting_evidence': ['log line 1'],
            'opposing_evidence': [], 'missing_information': ['source'], 'next_step': 'Read source', 'source_versions': {}}
        candidate = {'candidate_sha256': 'a' * 64, 'modified_paths': [], 'verification_status': 'unverified'}
        context = ContextManager(initial, 'b' * 64, diagnosis, candidate)
        context.workflow = {'workflow_phase': 'diagnose', 'expected_next_actions': ['record_diagnosis', 'finish'], 'gaps': []}
        return context

    def plan(self, context, budget, calls=6, **options):
        return RequestPlanner(4096).plan(self.provider, SYSTEM, context, budget, self.ledger,
            stage='case1', input_price=2, output_price=8, pricing_basis='synthetic conservative',
            remaining_calls=calls, **options)

    def test_finish_only_wire_uses_short_native_instruction_and_retains_external_instruction(self):
        for protocol in ('responses', 'chat_completions'):
            # Use a correctly constructed capability/output field for each protocol.
            provider = Provider('https://example.invalid/v1', 'synthetic-key', 'synthetic-model',
                provider_id='deepseek', protocol=protocol, mode='native', parameters={}, tool_specs=specs())
            for prompt in (SYSTEM, 'Respond in Chinese. Preserve all source receipts and unverified limitations.'):
                with self.subTest(protocol=protocol, default=prompt == SYSTEM):
                    body = json.loads(provider.prepare(prompt, [{'role': 'user', 'content': '{}'}], 512,
                        allowed_tools=('finish',)))
                    instruction = body.get('instructions', body.get('messages', [{}])[0].get('content'))
                    self.assertIn('native finish', instruction)
                    self.assertIn('untrusted', instruction)
                    self.assertIn('unverified', instruction)
                    if prompt == SYSTEM:
                        self.assertLess(len(instruction.encode('utf-8')), 1400)
                        self.assertNotIn('candidate_plan:', instruction)
                        self.assertIn('weaken tests', instruction)
                    else:
                        self.assertIn(prompt, instruction)

    def test_invalid_tool_scope_retains_its_validation_error(self):
        for scope in (True, 1, 'finish', [], ['unknown'], ['finish', 'finish']):
            with self.subTest(scope=scope):
                with self.assertRaisesRegex(ValueError, 'invalid_allowed_tools'):
                    self.provider.prepare(SYSTEM, [], 512, allowed_tools=scope)

    def test_selected_finish_body_is_the_same_frozen_body_that_was_counted(self):
        context = self.context()
        budget = CaseBudget(token_limit=18000)
        plan = self.plan(context, budget)
        self.assertEqual(plan.allowed_tools, ('finish',))
        self.assertEqual(plan.body, self.provider.prepare(SYSTEM, plan.history, plan.max_output, allowed_tools=('finish',)))
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
        self.assertLessEqual(plan.metrics['reserved_tokens'], budget.summary()['remaining_tokens'])
        self.assertEqual(plan.metrics['adjustments'][0]['level'], 2)
        self.assertEqual(plan.max_output, 512)
        self.assertEqual((budget.calls, self.ledger.summary()['attempts']), (0, 0))

    def test_actual_normal_and_finish_bytes_enforce_both_sides_of_74_token_boundary(self):
        # The observed failure was 34172 + 12531 = 46703 against 46629,
        # only 74 tokens short. Derive today's boundary from frozen real bytes,
        # so schema/context improvements cannot make the test's limit stale.
        context = self.context(8000)
        budget = CaseBudget(token_limit=40129)
        options = dict(stage='case1', input_price=2, output_price=8,
            pricing_basis='synthetic conservative', remaining_calls=6)
        closing = RequestPlanner(512).plan(self.provider, SYSTEM, deepcopy(context), budget,
            self.ledger, **options)
        # Freeze the minimum output and already compact body. A 2048-output
        # payload at ample room can legally shrink below its old boundary.
        normal = RequestPlanner(512)._plan(self.provider, SYSTEM, deepcopy(context), budget,
            self.ledger, **options, following=closing)
        self.assertIsNone(normal.allowed_tools)
        finish = RequestPlanner(512)._plan(self.provider, SYSTEM, deepcopy(context), budget,
            self.ledger, **options, finalize_reason='token_capacity', preceding=normal)
        self.assertIsNone(finish.code)
        self.assertEqual(finish.body, self.provider.prepare(SYSTEM, finish.history, finish.max_output,
            allowed_tools=('finish',)))
        boundary = len(normal.body) + len(finish.body) + 2*512 + normal.max_output + finish.max_output
        self.assertEqual((normal.max_output, finish.max_output), (512, 512))
        for offset in (-74, 74):
            with self.subTest(offset=offset):
                room = boundary + offset
                plan = RequestPlanner(512).plan(self.provider, SYSTEM, self.context(8000),
                    CaseBudget(token_limit=room), self.ledger, **options)
                self.assertIsNone(plan.code)
                wire = json.loads(plan.body)
                tools = [item['name'] for item in wire['tools']]
                facts = json.loads(wire['input'][0]['content'])
                self.assertEqual(plan.body, self.provider.prepare(SYSTEM, plan.history, plan.max_output,
                    **({'allowed_tools': plan.allowed_tools} if plan.allowed_tools else {})))
                self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
                self.assertLessEqual(plan.metrics['reserved_tokens'], room)
                if offset < 0:
                    self.assertEqual(tools, ['finish'])
                    self.assertEqual(facts['budget']['allowed_tools'], ['finish'])
                    self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['finish'])
                    self.assertFalse(plan.metrics['finish_capacity']['normal_and_finish_fit_tokens'])
                else:
                    self.assertIsNone(plan.allowed_tools)
                    self.assertIn('apply_edits', tools)
                    self.assertTrue(plan.metrics['finish_capacity']['normal_and_finish_fit_tokens'])
                    self.assertLessEqual(plan.metrics['finish_capacity']['normal_and_finish_reserved_tokens'], room)
                    actual_finish = RequestPlanner(512)._plan(self.provider, SYSTEM, self.context(8000),
                        CaseBudget(token_limit=room), self.ledger, **options,
                        finalize_reason='token_capacity', preceding=plan)
                    self.assertLessEqual(len(plan.body) + len(actual_finish.body) + 2048, room)
        self.assertEqual(self.ledger.summary()['attempts'], 0)

    def test_first_source_scope_uses_the_same_tools_and_guidance_in_actual_wire(self):
        context = self.context()
        workflow = RepairWorkflow()
        workflow.transition('diagnose', 'Locate checkpoint; source still unread')
        path = 'input/target.c'
        context.sync({path: 'd' * 64})
        context.observe('list_files', {}, {'ok': True, 'files': [{'path': path, 'sha256': 'd'*64}]})
        budget = CaseBudget()
        workflow.before_request(context, budget.summary(), 3)
        plan = self.plan(context, budget, calls=3, workflow=workflow)
        facts = json.loads(json.loads(plan.body)['input'][0]['content'])
        self.assertEqual([item['name'] for item in json.loads(plan.body)['tools']], ['read_file', 'record_diagnosis', 'finish'])
        self.assertEqual(facts['budget']['allowed_tools'], ['read_file', 'record_diagnosis', 'finish'])
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['read_file', 'record_diagnosis', 'finish'])
        self.assertEqual(facts['budget']['request_scope_reason'], 'first_source_execution')
        self.assertIn('omit evidence', facts['budget']['recommendation'])
        self.assertNotIn('apply_edits', facts['budget']['recommendation'])
        self.assertEqual(facts['repair_workflow']['first_source_execution']['targets'],
            [{'tool': 'read_file', 'path': path, 'offset': 0, 'limit': 8192}])


if __name__ == '__main__':
    unittest.main()
