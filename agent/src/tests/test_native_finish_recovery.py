"""Native finish transport and bounded retry regression; offline temp ledgers only."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from src.budget import CaseBudget, Ledger
from src.common import BudgetError, digest
from src.controller import SYSTEM
from src.providers import Provider
from src.request_planner import RequestPlanner
from src.tests import test_early_finish_capacity as capacity_fixtures
from src.tests import test_runtime as fixtures
from src.tool_registry import specs


def tool_names(body):
    return [item.get('name') or item.get('function', {}).get('name') for item in body['tools']]


class NativeFinishRecoveryTests(unittest.TestCase):
    def fixture(self):
        result = fixtures.RuntimeTests('runTest')
        result.setUp()
        self.addCleanup(result.doCleanups)
        return result

    @staticmethod
    def provider(protocol):
        return Provider('http://127.0.0.1:1', 'offline-fixture-secret', 'deepseek-flash',
            provider_id='deepseek', protocol=protocol, mode='native',
            parameters={'reasoning': {'effort': 'none'}} if protocol == 'responses' else
                       {'thinking': {'type': 'disabled'}}, tool_specs=specs())

    @staticmethod
    def named_finish(protocol):
        return ({'type': 'function', 'name': 'finish'} if protocol == 'responses' else
                {'type': 'function', 'function': {'name': 'finish'}})

    @staticmethod
    def envelope(protocol, number, *, incomplete=False, invalid=False, duplicate=False):
        arguments = ('{"message":"truncated native finish' if incomplete else
                     json.dumps({'message': 7 if invalid else 'No candidate; target build remains unverified.'}))
        call = {'type': 'function_call', 'call_id': 'f' + str(number),
                'name': 'finish', 'arguments': arguments}
        if protocol == 'responses':
            return {'status': 'incomplete' if incomplete else 'completed',
                'usage': {'input_tokens': 30, 'output_tokens': 20},
                'output': [call, deepcopy(call)] if duplicate else [call]}
        call = {'id': call['call_id'], 'type': 'function',
                'function': {'name': 'finish', 'arguments': arguments}}
        return {'choices': [{'finish_reason': 'length' if incomplete else 'tool_calls',
            'message': {'role': 'assistant', 'content': None,
                        'tool_calls': [call, deepcopy(call)] if duplicate else [call]}}],
            'usage': {'prompt_tokens': 30, 'completion_tokens': 20}}

    def run_native(self, protocol, *, max_output=4096, max_attempts=None, all_incomplete=False):
        fixture = self.fixture()
        budget = CaseBudget(token_limit=10000, max_calls=None,
            state_path=fixture.root / 'output/private-case-budget.json')
        script = [{'raw_envelope': self.envelope(protocol, i, incomplete=(i < 3 or all_incomplete))}
                  for i in (1, 2, 3)]
        options = {'max_output': max_output, 'rag_enabled': False, 'instruction': None}
        if max_attempts is not None:
            options['max_attempts'] = max_attempts
        with patch('urllib.request.OpenerDirector.open',
                   side_effect=AssertionError('No HTTP is allowed by this offline regression')):
            report, provider, ledger = fixture.run_script(script, protocol_profile='deepseek',
                native_chat=protocol == 'chat_completions', case_budget_override=budget, **options)
        bodies = [json.loads(body) for body in provider.bodies]
        audit = json.loads((fixture.output / 'history.json').read_text(encoding='utf-8'))
        receipts = [json.loads(item['output']) for item in audit
                    if item.get('type') == 'function_call_output']
        receipts += [json.loads(item['content']) for item in audit
                     if item.get('role') == 'tool']
        self.assertEqual(fixture.file.read_bytes(), b'int value = 1;\n')
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(len(provider.bodies), ledger.summary()['attempts'])
        for wire, metrics in zip(bodies, report['requests']):
            history = wire.get('input', wire.get('messages', [])[1:])
            facts = json.loads(history[0]['content'])
            self.assertEqual(tool_names(wire), ['finish'])
            self.assertEqual(facts['budget']['allowed_tools'], ['finish'])
            self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['finish'])
            self.assertEqual(metrics['input_estimate_tokens'], metrics['input_bytes'] + 512)
            self.assertEqual(metrics['reserved_tokens'], metrics['input_bytes'] + 512 + metrics['max_output'])
            self.assertLessEqual(metrics['reserved_tokens'], metrics['remaining_tokens_before'])
            self.assertLessEqual(metrics['max_output'], min(max_output, 4096))
        self.assertEqual(receipts[0]['error'], 'output_incomplete')
        self.assertEqual(receipts[1]['error'], 'output_incomplete')
        destination = os.environ.get('BUILD_BENCH_NATIVE_FINISH_EVIDENCE_DIR')
        if destination:
            target = Path(destination)
            target.mkdir(parents=True, exist_ok=True)
            packet = {'schema': 'offline-native-finish-regression.1', 'method': self.id(),
                'protocol': protocol, 'real_http': 0, 'target_full_builds': 0,
                'synthetic_native_responses': len(bodies), 'wire': bodies,
                'body_sha256': [digest(body) for body in provider.bodies],
                'requests': report['requests'], 'termination': report['termination'],
                'receipts': receipts, 'case_budget': budget.summary(), 'ledger': ledger.summary()}
            (target / (self._testMethodName + '-' + protocol + '.json')).write_text(
                json.dumps(packet, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        return report, provider, ledger, receipts

    def test_responses_finish_only_selects_the_actual_named_function(self):
        wire = self.provider('responses').payload('Caller instructions', [], 512,
                                                  allowed_tools=('finish',))
        self.assertEqual(tool_names(wire), ['finish'])
        self.assertEqual(wire['tool_choice'], self.named_finish('responses'))

    def test_chat_finish_only_selects_the_actual_named_function(self):
        wire = self.provider('chat_completions').payload('Caller instructions', [], 512,
                                                         allowed_tools=('finish',))
        self.assertEqual(tool_names(wire), ['finish'])
        self.assertEqual(wire['tool_choice'], self.named_finish('chat_completions'))

    def test_other_scopes_and_custom_instruction_meaning_are_preserved(self):
        prompt = 'Preserve this caller-specific scope and never claim a target build.'
        for protocol in ('responses', 'chat_completions'):
            provider = self.provider(protocol)
            ordinary = provider.payload(prompt, [], 1024,
                allowed_tools=('record_diagnosis', 'apply_edits', 'finish'))
            self.assertEqual(ordinary['tool_choice'], provider.capabilities.tool_choice)
            finish = provider.payload(prompt, [], 512, allowed_tools=('finish',))
            actual = finish.get('instructions') if protocol == 'responses' else finish['messages'][0]['content']
            self.assertTrue(actual.startswith(prompt + '\n'))
            self.assertIn('unverified', actual)

    def test_finish_brevity_is_guidance_and_does_not_relax_or_restrict_the_schema(self):
        for protocol in ('responses', 'chat_completions'):
            provider = self.provider(protocol)
            finish = provider.payload(SYSTEM, [], 512, allowed_tools=('finish',))
            actual = finish.get('instructions') if protocol == 'responses' else finish['messages'][0]['content']
            self.assertIn('short honest message', actual)
            self.assertIn('stale/missing/pending', actual)
            self.assertIn('unverified', actual)
            long_message = 'No candidate; additional honest unresolved limitations. ' * 12
            envelope = self.envelope(protocol, 1)
            arguments = json.dumps({'message': long_message})
            if protocol == 'responses':
                envelope['output'][0]['arguments'] = arguments
            else:
                envelope['choices'][0]['message']['tool_calls'][0]['function']['arguments'] = arguments
            parsed = provider.parse(envelope)
            self.assertIsNone(parsed.error)
            self.assertEqual(parsed.calls[0].decision, {'action': 'finish', 'message': long_message})

    def assert_recovery(self, protocol):
        report, provider, _, receipts = self.run_native(protocol)
        self.assertEqual(provider.output_limits, [512, 1024, 2048])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertTrue(receipts[-1]['finished'])
        for body in provider.bodies:
            self.assertEqual(json.loads(body)['tool_choice'], self.named_finish(protocol))

    def test_responses_truncated_native_finish_grows_and_closes_in_real_wire(self):
        self.assert_recovery('responses')

    def test_chat_truncated_native_finish_grows_and_closes_in_real_wire(self):
        self.assert_recovery('chat_completions')

    def test_last_call_remains_finish_only_and_retains_bounded_truncation_growth(self):
        report, provider, _, _ = self.run_native('responses', max_attempts=3)
        self.assertEqual(provider.output_limits, [512, 1024, 2048])
        self.assertEqual(report['requests'][-1]['finalize_reason'], 'last_call')
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def planning_fixture(self):
        fixture = capacity_fixtures.EarlyFinishCapacityTests('runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.context.last_error = 'output_incomplete'
        fixture.context.workflow['workflow_phase'] = 'finalize'
        planner = RequestPlanner(4096)
        planner.previous_output = 1024
        return fixture, planner

    def plan_finish(self, fixture, planner, budget, ledger=None):
        return planner.plan(fixture.provider, SYSTEM, fixture.context, budget,
            ledger or fixture.ledger, stage='case1', input_price=2, output_price=8,
            pricing_basis='synthetic conservative', remaining_calls=1)

    def test_retry_growth_does_not_bypass_exact_remaining_token_capacity(self):
        fixture, planner = self.planning_fixture()
        ample = self.plan_finish(fixture, planner, CaseBudget(token_limit=80000))
        self.assertEqual(ample.max_output, 2048)
        planner.previous_output = 1024
        tight = CaseBudget(token_limit=ample.metrics['reserved_tokens'] - 256)
        plan = self.plan_finish(fixture, planner, tight)
        self.assertIsNone(plan.code)
        self.assertLess(plan.max_output, 2048)
        self.assertGreaterEqual(plan.max_output, 512)
        self.assertEqual(plan.allowed_tools, ('finish',))
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
        self.assertLessEqual(plan.metrics['reserved_tokens'], tight.summary()['remaining_tokens'])
        self.assertEqual(tight.summary()['attempts'], 0)

    def test_retry_growth_does_not_bypass_fee_capacity_or_reserve_an_unsent_plan(self):
        fixture, planner = self.planning_fixture()
        ample = self.plan_finish(fixture, planner, CaseBudget(token_limit=80000))
        full_cost = (ample.metrics['input_estimate_tokens'] * 2 + 2048 * 8) / 1000000
        short_cost = (ample.metrics['input_estimate_tokens'] * 2 + 512 * 8) / 1000000
        bounded = Ledger(fixture.root / 'bounded-fee.json', max_cny=(full_cost + short_cost) / 2)
        planner.previous_output = 1024
        plan = self.plan_finish(fixture, planner, CaseBudget(token_limit=80000), bounded)
        self.assertIsNone(plan.code)
        self.assertEqual(plan.allowed_tools, ('finish',))
        self.assertEqual(plan.max_output, 512)
        self.assertTrue(bounded.preview('deepseek', 'case1', len(plan.body), plan.max_output,
                                      2, 8, 'synthetic conservative')['fits'])
        self.assertEqual(bounded.summary()['attempts'], 0)
        depleted = Ledger(fixture.root / 'depleted-fee.json', max_cny='0.000001')
        refused = self.plan_finish(fixture, planner, CaseBudget(token_limit=80000), depleted)
        self.assertIsNone(refused.body)
        self.assertEqual(refused.code, 'next_request_cost_reservation_insufficient')
        self.assertEqual(depleted.summary()['attempts'], 0)

    def test_unknown_usage_remains_reserved_and_cannot_fund_a_finish_retry(self):
        fixture = self.fixture()
        budget = CaseBudget(token_limit=7000, state_path=fixture.root / 'output/unknown-case.json')
        incomplete = self.envelope('responses', 1, incomplete=True)
        incomplete.pop('usage')
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('Offline only')):
            report, provider, ledger = fixture.run_script([
                {'raw_envelope': incomplete}, {'raw_envelope': self.envelope('responses', 2)}],
                protocol_profile='deepseek', case_budget_override=budget,
                max_output=4096, rag_enabled=False, instruction=None)
        self.assertEqual(len(provider.bodies), 1)
        self.assertNotEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(report['candidate']['modified_paths'], [])
        summary = budget.summary()
        self.assertEqual(summary['unknown_reserved_tokens'], summary['records'][0]['reserved_tokens'])
        self.assertEqual(summary['known_actual_tokens'], 0)
        self.assertGreater(ledger.summary()['unknown_reserved_cny'], 0)
        self.assertEqual(ledger.summary()['attempts'], 1)

    def test_expired_case_stops_before_finish_retry_and_never_creates_an_attempt(self):
        fixture, planner = self.planning_fixture()
        now = [100.0]
        budget = CaseBudget(seconds=1, token_limit=80000, clock=lambda: now[0])
        now[0] = 102.0
        with self.assertRaises(BudgetError) as caught:
            self.plan_finish(fixture, planner, budget)
        self.assertEqual(str(caught.exception), 'time_budget_exhausted')
        self.assertEqual(budget.summary()['attempts'], 0)
        self.assertEqual(fixture.ledger.summary()['attempts'], 0)

    def test_retry_growth_stops_at_the_configured_output_cap(self):
        report, provider, _, _ = self.run_native('responses', max_output=1024)
        self.assertEqual(provider.output_limits, [512, 1024, 1024])
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def test_three_incomplete_responses_are_not_an_infinite_retry_or_fake_finish(self):
        report, provider, _, receipts = self.run_native('responses', all_incomplete=True)
        self.assertEqual(provider.output_limits, [512, 1024, 2048])
        self.assertEqual(report['termination']['kind'], 'protocol_failure')
        self.assertEqual(report['termination']['code'], 'output_incomplete')
        self.assertFalse(any(receipt.get('finished') for receipt in receipts))

    def test_native_plaintext_parameters_and_duplicate_ids_still_fail_strictly(self):
        for protocol in ('responses', 'chat_completions'):
            provider = self.provider(protocol)
            incomplete = provider.parse(self.envelope(protocol, 1, incomplete=True))
            self.assertEqual(incomplete.error, 'output_incomplete')
            self.assertIsNone(incomplete.calls[0].decision)
            invalid = provider.parse(self.envelope(protocol, 2, invalid=True))
            self.assertEqual(invalid.calls[0].error, 'invalid_tool_parameters')
            self.assertIsNone(invalid.calls[0].decision)
            duplicate = provider.parse(self.envelope(protocol, 3, duplicate=True))
            self.assertEqual(duplicate.error, 'invalid_or_duplicate_call_id')
            if protocol == 'responses':
                plain = {'status': 'completed', 'output': [{'type': 'message', 'role': 'assistant',
                    'content': [{'type': 'output_text', 'text': 'Finished without a native tool.'}]}]}
            else:
                plain = {'choices': [{'finish_reason': 'stop', 'message': {
                    'role': 'assistant', 'content': 'Finished without a native tool.'}}]}
            self.assertEqual(provider.parse(plain).error, 'body_text_in_native_mode')


if __name__ == '__main__':
    unittest.main()
