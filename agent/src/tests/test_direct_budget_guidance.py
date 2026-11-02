"""Request-local capacity guidance with real parsing and accounting, no network."""
import json
import unittest
from unittest.mock import patch

from src.providers import Provider
from src.tests import test_direct_controller as direct_tests


def budget_status(body):
    history = json.loads(body)['input']
    return json.loads(history[-1]['content'])['budget']


class DirectBudgetGuidanceTests(unittest.TestCase):
    setUp = direct_tests.DirectTests.setUp
    run_script = direct_tests.DirectTests.run_script
    edit = direct_tests.DirectTests.edit

    def assert_exact_reservation(self, report, provider, ledger):
        records = json.loads((self.root / 'output/ledger.json').read_text())['records']
        self.assertEqual(len(records), len(provider.bodies))
        for request, body, record in zip(report['requests'], provider.bodies, records):
            status = budget_status(body)
            reservation = len(body) + 512 + request['max_output']
            self.assertEqual(status['reservation_accuracy'], 'exact')
            self.assertEqual(status['current_request_reserved_tokens'], reservation)
            self.assertEqual(request['reserved_tokens'], reservation)
            self.assertEqual(request['body_bytes'], len(body))
            self.assertEqual(record['input_bytes'], len(body))
            self.assertEqual(record['reserved_input_tokens'] + record['max_output'], reservation)

    def test_ample_capacity_has_exact_reservation_without_last_request_pressure(self):
        report, provider, ledger = self.run_script([{'action': 'finish'}])
        self.assert_exact_reservation(report, provider, ledger)
        status = budget_status(provider.bodies[0])
        self.assertEqual(status['remaining_tokens'], 120000)
        self.assertEqual(status['current_context_headroom'], 'higher')
        self.assertTrue(status['continuation_not_guaranteed'])
        self.assertFalse(status['may_be_last_request'])

    def test_tight_capacity_compares_remaining_with_complete_request_reservation(self):
        initial, _, _ = self.run_script([{'action': 'finish'}])
        limit = 2 * initial['requests'][0]['reserved_tokens'] - 100
        self.setUp()  # A separate synthetic case with independent ledgers.
        report, provider, ledger = self.run_script([{'action': 'finish'}], tokens=limit)
        self.assert_exact_reservation(report, provider, ledger)
        status = budget_status(provider.bodies[0])
        self.assertLess(status['remaining_tokens'], 2 * status['current_request_reserved_tokens'])
        self.assertEqual(status['current_context_headroom'], 'tight')
        self.assertTrue(status['may_be_last_request'])
        self.assertEqual(report['candidate']['modified_paths'], [])

    def test_last_call_warns_even_when_token_capacity_is_ample(self):
        report, provider, ledger = self.run_script([{'action': 'finish'}], max_calls=1)
        self.assert_exact_reservation(report, provider, ledger)
        status = budget_status(provider.bodies[0])
        self.assertGreater(status['remaining_tokens'], 2 * status['current_request_reserved_tokens'])
        self.assertEqual(status['remaining_calls'], 1)
        self.assertTrue(status['may_be_last_request'])
        self.assertEqual(status['current_context_headroom'], 'tight')

    def test_history_growth_recomputes_exact_metadata_without_extra_http_or_history_loss(self):
        prepare, prepared = Provider.prepare, []
        def trace(provider, *args, **kwargs):
            body = prepare(provider, *args, **kwargs)
            prepared.append(body)
            return body
        with patch.object(Provider, 'prepare', trace):
            report, provider, ledger = self.run_script([
                {'action': 'read_file', 'path': 'input/value.c'}, {'action': 'finish'}])
        self.assert_exact_reservation(report, provider, ledger)
        self.assertEqual(len(provider.bodies), 2)
        self.assertLessEqual(len(prepared), 6)
        self.assertNotEqual(report['requests'][0]['reserved_tokens'], report['requests'][1]['reserved_tokens'])
        final_history = json.loads(provider.bodies[-1])['input']
        self.assertIn('int value = 1;', json.dumps(final_history))
        self.assertEqual(json.loads(provider.bodies[0])['input'][0], final_history[0])
        statuses = [x for x in final_history if x.get('role') == 'user'
                    and isinstance(x.get('content'), str) and '"budget"' in x['content']]
        self.assertEqual(len(statuses), 1)
        self.assertCountEqual([x['call_id'] for x in final_history if x.get('type') == 'function_call'],
                              [x['call_id'] for x in final_history if x.get('type') == 'function_call_output'])

    def test_capacity_pressure_does_not_authorize_unread_source_or_force_a_patch(self):
        report, provider, ledger = self.run_script([self.edit()], max_calls=1)
        self.assert_exact_reservation(report, provider, ledger)
        self.assertTrue(budget_status(provider.bodies[0])['may_be_last_request'])
        self.assertFalse(report['tool_results'][0]['ok'])
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(self.file.read_bytes(), b'int value = 1;\n')

    def test_preflight_failure_creates_no_http_attempt_or_reservation(self):
        prepare, prepared = Provider.prepare, []
        def trace(provider, *args, **kwargs):
            body = prepare(provider, *args, **kwargs)
            prepared.append(body)
            return body
        with patch.object(Provider, 'prepare', trace):
            report, provider, ledger = self.run_script([], tokens=10)
        self.assertEqual(provider.bodies, [])
        self.assertEqual(ledger.summary()['attempts'], 0)
        self.assertEqual(report['case_budget']['attempts'], 0)
        self.assertEqual(report['termination']['code'], 'next_request_reservation_insufficient')
        self.assertTrue(prepared)  # Multiple local compaction previews never send or charge HTTP.
        self.assertGreater(report['requests'][0]['reserved_tokens'], 10)

    def test_unstable_preparation_uses_explicit_lower_bound_and_actual_sent_body_accounting(self):
        prepare, prepared = Provider.prepare, []
        def changing(provider, *args, **kwargs):
            payload = json.loads(prepare(provider, *args, **kwargs))
            payload['synthetic_padding'] = 'x' * (13 * (len(prepared) + 1))
            body = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
            prepared.append(body)
            return body
        with patch.object(Provider, 'prepare', changing):
            report, provider, ledger = self.run_script([{'action': 'finish'}])
        self.assertEqual(len(prepared), 3)
        self.assertEqual(len(provider.bodies), 1)
        self.assertEqual(provider.bodies[0], prepared[0])
        status = budget_status(provider.bodies[0])
        self.assertEqual(status['reservation_accuracy'], 'lower_bound')
        self.assertEqual(status['money']['reservation_accuracy'], 'lower_bound')
        self.assertNotEqual(status['money']['accounting'], 'estimated_ceiling')
        self.assertEqual(status['current_context_headroom'], 'uncertain')
        self.assertTrue(status['may_be_last_request'])
        self.assertLessEqual(status['current_request_reserved_tokens'], report['requests'][0]['reserved_tokens'])
        self.assertEqual(report['requests'][0]['reserved_tokens'], len(provider.bodies[0]) + 512 + 4096)
        record = json.loads((self.root / 'output/ledger.json').read_text())['records'][0]
        self.assertEqual(record['input_bytes'], len(provider.bodies[0]))
        self.assertEqual(ledger.summary()['attempts'], 1)


if __name__ == '__main__':
    unittest.main()
