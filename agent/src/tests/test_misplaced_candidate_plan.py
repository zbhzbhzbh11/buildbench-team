"""Real native misplaced-plan refusal and correction, without HTTP or builds."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from src.tests import test_inline_schema_recovery as inline_fixture
from src.tests.test_providers import provider
from src.tool_registry import specs


FIXTURE = Path(__file__).parent / 'fixtures/misplaced-candidate-plan-native.json'


class MisplacedCandidatePlanTests(unittest.TestCase):
    def setUp(self):
        self.saved = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.call = deepcopy(self.saved['native_call'])
        self.pipeline = inline_fixture.InlineSchemaRecoveryTests(methodName='runTest')
        self.pipeline.setUp()
        self.addCleanup(self.pipeline.doCleanups)

    def envelope(self, *, arguments=None, usage=None):
        call = deepcopy(self.call)
        if arguments is not None:
            call['arguments'] = json.dumps(arguments)
        return {'status': 'completed', 'output': [call],
                'usage': usage or {'input_tokens': 30, 'output_tokens': 20}}

    def legal_record(self):
        # This is a new model action in an offline script. Production must not
        # move the rejected value or turn it into an accepted diagnosis.
        arguments = json.loads(self.call['arguments'])
        arguments['diagnosis']['candidate_plan'] = arguments.pop('candidate_plan')
        return {'action': 'record_diagnosis', **arguments}

    def assert_shape_correction(self, receipt):
        self.assertEqual(receipt['error_code'], 'invalid_tool_parameters')
        self.assertEqual(receipt['field'], 'candidate_plan')
        correction = receipt.get('schema_correction', {})
        self.assertEqual(correction.get('field'), 'diagnosis.candidate_plan')
        self.assertEqual(correction.get('misplaced_field'), 'candidate_plan')
        self.assertEqual(correction.get('expected_type'), 'object')
        self.assertEqual(correction.get('action'), 'record_diagnosis')
        self.assertTrue(correction.get('submit_alone'))
        self.assertFalse(correction.get('rejected_gaps_registered', True))
        self.assertNotIn('corrected_arguments', receipt)

    def assert_next_correction_request(self, provider):
        tools, facts = self.pipeline.request(provider, 2)
        self.assertEqual(tools, ['record_diagnosis', 'apply_edits', 'finish'])
        self.assertEqual(facts['budget']['allowed_tools'], tools)
        self.assertEqual(facts['initial']['available_tools'], tools)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], tools)
        self.assertEqual(facts['budget']['request_scope_reason'], 'diagnosis_schema_correction')
        correction = facts['repair_workflow']['schema_correction']
        self.assertEqual(correction['field'], 'diagnosis.candidate_plan')
        self.assertEqual(correction['misplaced_field'], 'candidate_plan')
        self.assertEqual(facts['repair_workflow']['gaps'], [])
        self.assertIsNone(facts['repair_workflow']['active_hypothesis_id'])
        self.assertEqual(facts['sources']['input/probe.txt']['model_visible_ranges'], [[0, 7]])
        self.assertIn('before', json.dumps(facts['sources']['input/probe.txt']))
        return facts

    def test_actual_saved_call_is_rejected_with_bounded_field_location(self):
        p = provider(provider_id='deepseek', tool_specs=specs())
        parsed = p.parse(self.envelope())
        self.assertIsNone(parsed.error)
        self.assertTrue(parsed.pairable)
        self.assertIsNone(parsed.calls[0].decision)
        self.assertIsNone(parsed.calls[0].recovery_decision)
        self.assert_shape_correction(parsed.calls[0].refusal)
        self.assertNotIn('Synthetic communication-only string repair', json.dumps(parsed.calls[0].refusal))

    def test_level_two_correction_record_executes_edit_then_independent_finish(self):
        f = self.pipeline

        def corrected(history):
            self.assertEqual(f.fixture.file.read_bytes(), b'before\n')
            self.assertEqual(f.transaction_calls, 0)
            facts = json.loads(history[0]['content'])
            self.assertIsNone(facts['repair_workflow']['active_hypothesis_id'])
            self.assertEqual(f.observations[-1]['pending_recovery'], [])
            return self.legal_record()

        report, p, ledger = f.run_native([f.actions[0], {'raw_envelope': self.envelope()},
            corrected, {'action': 'apply_edits', 'edits': f.legal_inline()['edits']}, f.finish()], max_attempts=7)
        self.assert_shape_correction(f.receipts()[2])
        self.assert_next_correction_request(p)
        self.assertTrue(all(receipt['ok'] for receipt in f.receipts()[3:]))
        self.assertEqual(f.fixture.file.read_bytes(), b'after\n')
        self.assertEqual(f.transaction_calls, 1)
        self.assertEqual(report['candidate']['modified_paths'], ['input/probe.txt'])
        self.assertEqual(report['workflow']['first_effective_diagnosis']['attempt'], 3)
        self.assertEqual(report['workflow']['first_applied']['attempt'], 4)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(ledger.summary()['attempts'], 5)
        audit = json.loads((f.fixture.output / 'history.json').read_text(encoding='utf-8'))
        final = [c for c in audit if c.get('type') == 'function_call']
        self.assertEqual([c['name'] for c in final[-2:]], ['apply_edits', 'finish'])
        self.assertEqual(f.observations[-1]['action'], 'finish')

    def test_valid_inline_retry_can_edit_in_the_existing_three_tool_scope(self):
        f = self.pipeline
        action = f.legal_inline()
        action['diagnosis'] = self.legal_record()['diagnosis']
        report, p, _ = f.run_native([f.actions[0], {'raw_envelope': self.envelope()},
            action, f.finish()], max_attempts=6)
        self.assert_next_correction_request(p)
        self.assertEqual(f.fixture.file.read_bytes(), b'after\n')
        self.assertEqual(f.transaction_calls, 1)
        self.assertEqual(report['workflow']['first_applied']['attempt'], 3)
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def test_last_request_defers_shape_correction_and_keeps_finish_only(self):
        f = self.pipeline
        report, p, _ = f.run_native([f.actions[0], {'raw_envelope': self.envelope()}, f.finish()], max_attempts=3)
        self.assert_shape_correction(f.receipts()[2])
        tools, facts = f.request(p, 2)
        self.assertEqual(tools, ['finish'])
        self.assertEqual(facts['budget']['allowed_tools'], tools)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], tools)
        self.assertTrue(facts['repair_workflow']['schema_correction']['deferred_until_resumed'])
        self.assertEqual(facts['budget']['finalize_reason'], 'last_call')
        self.assertEqual(f.fixture.file.read_bytes(), b'before\n')
        self.assertEqual(f.transaction_calls, 0)
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def test_token_pressure_keeps_shape_correction_as_unresolved_finish_fact(self):
        f = self.pipeline
        report, p, _ = f.run_native([f.actions[0],
            {'raw_envelope': self.envelope(usage={'input_tokens': 60000, 'output_tokens': 20})},
            f.finish()], max_attempts=8)
        self.assert_shape_correction(f.receipts()[2])
        tools, facts = f.request(p, 2)
        self.assertEqual(tools, ['finish'])
        self.assertEqual(facts['budget']['allowed_tools'], tools)
        self.assertEqual(facts['budget']['finalize_reason'], 'token_capacity')
        self.assertGreater(facts['budget']['remaining_calls'], 1)
        self.assertTrue(facts['repair_workflow']['schema_correction']['deferred_until_resumed'])
        self.assertEqual(f.fixture.file.read_bytes(), b'before\n')
        self.assertEqual(f.transaction_calls, 0)
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def test_unknown_top_level_field_is_never_accepted_as_a_diagnosis(self):
        arguments = {k: v for k, v in self.legal_record().items() if k != 'action'}
        arguments['untrusted_extra'] = {'hypothesis': 'DO_NOT_ACCEPT'}
        p = provider(provider_id='deepseek', tool_specs=specs())
        parsed = p.parse(self.envelope(arguments=arguments))
        self.assertIsNone(parsed.calls[0].decision)
        self.assertEqual(parsed.calls[0].error, 'invalid_tool_parameters')
        self.assertNotIn('schema_correction', parsed.calls[0].refusal)
        self.assertNotIn('DO_NOT_ACCEPT', json.dumps(parsed.calls[0].refusal))

    def test_duplicate_and_incomplete_native_calls_remain_protocol_failures(self):
        for failure in ('duplicate', 'incomplete'):
            with self.subTest(failure=failure):
                envelope = self.envelope()
                if failure == 'duplicate':
                    envelope['output'].append(deepcopy(envelope['output'][0]))
                else:
                    envelope['status'] = 'incomplete'
                p = provider(provider_id='deepseek', tool_specs=specs())
                parsed = p.parse(envelope)
                self.assertEqual(parsed.error, 'invalid_or_duplicate_call_id' if failure == 'duplicate' else 'output_incomplete')
                self.assertTrue(all(call.decision is None for call in parsed.calls))


if __name__ == '__main__':
    unittest.main()
