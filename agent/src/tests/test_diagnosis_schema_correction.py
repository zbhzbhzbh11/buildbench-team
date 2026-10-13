"""Malformed gap correction must be precise and never register rejected data."""
from copy import deepcopy
import json
import unittest

from src.tests import test_runtime as runtime_fixture
from src.tests.test_repair_workflow import diagnosis, gap, PATH
from src.tests.test_providers import provider, response_call
from src.tool_registry import specs


def three_gaps():
    gaps = [gap(), gap(), gap()]
    for number, item in enumerate(gaps, 1):
        item['id'] = 'G' + str(number)
    return diagnosis('fill_gap', gaps)


def parse_diagnosis(data):
    p = provider(provider_id='deepseek', tool_specs=specs())
    return p.parse({'status':'completed','output':[
        response_call(name='record_diagnosis', arguments=json.dumps({'diagnosis':data}))]})


class DiagnosisSchemaCorrectionTests(unittest.TestCase):
    def test_missing_fields_point_to_third_gap_and_schema_values(self):
        malformed = three_gaps()
        malformed['gaps'][2].pop('expected_discriminator')
        malformed['gaps'][2].pop('status')
        malformed['gaps'][2]['question'] = 'UNTRUSTED_QUESTION'
        batch = parse_diagnosis(malformed)
        self.assertTrue(batch.pairable)
        self.assertIsNone(batch.error)
        self.assertIsNone(batch.calls[0].decision)
        receipt = batch.calls[0].refusal
        self.assertEqual(receipt['error_code'], 'invalid_tool_parameters')
        self.assertEqual(receipt['field'], 'diagnosis.gaps[]')
        correction = receipt.get('schema_correction', {})
        self.assertEqual(correction.get('field'), 'diagnosis.gaps[2]')
        self.assertEqual(correction.get('required_fields'), ['expected_discriminator','status'])
        self.assertEqual(correction.get('allowed_values', {}).get('status'),
                         ['open','answered','contradicted','still_open','unavailable'])
        self.assertEqual(correction.get('action'), 'record_diagnosis')
        self.assertTrue(correction.get('submit_alone'))
        self.assertFalse(correction.get('rejected_gaps_registered', True))
        self.assertNotIn('UNTRUSTED_QUESTION', json.dumps(receipt))
        self.assertNotIn('corrected_arguments', receipt)

    def test_wrong_target_enum_identifies_exact_gap_field_without_echo(self):
        malformed = three_gaps()
        malformed['gaps'][1]['target']['tool'] = 'UNTRUSTED_TOOL'
        receipt = parse_diagnosis(malformed).calls[0].refusal
        correction = receipt.get('schema_correction', {})
        self.assertEqual(correction.get('field'), 'diagnosis.gaps[1].target.tool')
        self.assertEqual(receipt['allowed_values'],
                         ['list_files','read_file','read_log_window','search_text','search_knowledge'])
        self.assertNotIn('UNTRUSTED_TOOL', json.dumps(receipt))

    def test_repeated_calls_still_reject_before_any_correction_execution(self):
        p = provider(provider_id='deepseek', tool_specs=specs())
        malformed = three_gaps()
        malformed['gaps'][2].pop('status')
        call = response_call(name='record_diagnosis', arguments=json.dumps({'diagnosis':malformed}))
        batch = p.parse({'status':'completed','output':[call,deepcopy(call)]})
        self.assertFalse(batch.pairable)
        self.assertEqual(batch.error, 'invalid_or_duplicate_call_id')
        self.assertTrue(all(item.decision is None for item in batch.calls))

    def test_controller_keeps_pending_correction_then_clears_only_after_valid_record(self):
        fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        correct = three_gaps()
        malformed = deepcopy(correct)
        malformed['gaps'][2].pop('expected_discriminator')
        malformed['gaps'][2].pop('status')

        def correct_next(history):
            facts = json.loads(history[0]['content'])
            workflow = facts['repair_workflow']
            correction = workflow.get('schema_correction', {})
            self.assertEqual(correction.get('field'), 'diagnosis.gaps[2]')
            self.assertEqual(correction.get('action'), 'record_diagnosis')
            self.assertEqual(workflow['gaps'], [])
            self.assertIsNone(workflow['active_hypothesis_id'])
            return {'action':'record_diagnosis','diagnosis':correct}

        def finish(history):
            facts = json.loads(history[0]['content'])
            self.assertNotIn('schema_correction', facts['repair_workflow'])
            self.assertEqual(facts['repair_workflow']['gaps_ref'], 'current_diagnosis.gaps')
            self.assertNotIn('gaps', facts['repair_workflow'])
            self.assertEqual(facts['current_diagnosis']['gaps'], correct['gaps'])
            return {'action':'finish','message':'No candidate; target validation not run.'}

        report, provider_object, ledger = fixture.run_script([
            {'action':'read_file','path':PATH},
            {'action':'record_diagnosis','diagnosis':malformed}, correct_next, finish])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(len(report['diagnosis']), 2)
        self.assertEqual(report['workflow']['gaps'], correct['gaps'])
        self.assertEqual(report['evidence_state']['current_diagnosis']['gaps'], correct['gaps'])
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(fixture.file.read_bytes(), b'int value = 1;\n')
        self.assertEqual(ledger.summary()['attempts'], 4)
        audit = json.loads((fixture.output/'history.json').read_text())
        calls = [item['call_id'] for item in audit if item.get('type') == 'function_call']
        outputs = [item['call_id'] for item in audit if item.get('type') == 'function_call_output']
        self.assertCountEqual(calls, outputs)
        rejected = [json.loads(item['output']) for item in audit if item.get('type') == 'function_call_output'][1]
        self.assertFalse(rejected['ok'])
        self.assertEqual(rejected['error_code'], 'invalid_tool_parameters')

    def test_legacy_edit_keeps_unresolved_rejected_diagnosis_as_a_finish_limitation(self):
        fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        malformed = three_gaps()
        malformed['gaps'][2].pop('status')

        def finish(history):
            facts = json.loads(history[0]['content'])
            pending = facts['repair_workflow'].get('schema_correction', {})
            self.assertEqual(pending.get('field'), 'diagnosis.gaps[2]')
            self.assertEqual(pending.get('action'), 'record_diagnosis')
            self.assertTrue(facts['final_call']['candidate_available'])
            return {'action':'finish','message':'Applied legacy edit; rejected structured diagnosis remains unresolved; target unverified.'}

        report, _, _ = fixture.run_script([
            {'action':'read_file','path':PATH},
            {'action':'record_diagnosis','diagnosis':malformed}, fixture.edit, finish], max_attempts=4)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(fixture.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(report['candidate']['verification_status'], 'unverified')
        self.assertEqual(report['target_validation'], 'not_run')


if __name__ == '__main__':
    unittest.main()
