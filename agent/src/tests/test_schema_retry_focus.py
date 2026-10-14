"""Schema correction reuses current facts without turning rejected plans into authority."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from src.common import digest
from src.context_manager import ContextManager
from src.tests import test_runtime as runtime_fixture
from src.tests.test_diagnosis_schema_correction import parse_diagnosis
from src.tests.test_repair_workflow import diagnosis, gap, PATH, HASH


class SchemaRetryFocusTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    @staticmethod
    def malformed():
        data = diagnosis()
        data['candidate_plan']['risks'] = ['UNTRUSTED_RISK']
        return data

    def outputs(self):
        audit = json.loads((self.fixture.output/'history.json').read_text())
        calls = [item['call_id'] for item in audit if item.get('type') == 'function_call']
        outputs = [item for item in audit if item.get('type') == 'function_call_output']
        self.assertCountEqual(calls, [item['call_id'] for item in outputs])
        return [json.loads(item['output']) for item in outputs]

    def test_wrong_risk_type_exposes_required_string_and_local_limit_without_value(self):
        batch = parse_diagnosis(self.malformed())
        self.assertIsNone(batch.calls[0].decision)
        receipt = batch.calls[0].refusal
        correction = receipt['schema_correction']
        self.assertEqual(correction['field'], 'diagnosis.candidate_plan.risks')
        self.assertEqual(correction.get('expected_type'), 'string')
        self.assertEqual(correction.get('constraints'), {'maxLength':4000})
        self.assertNotIn('UNTRUSTED_RISK', json.dumps(receipt))
        self.assertNotIn('corrected_arguments', receipt)

    def test_wrong_log_citation_type_exposes_array_contract_without_fake_evidence(self):
        data = diagnosis()
        data['log_lines'] = 'UNTRUSTED_LINES'
        receipt = parse_diagnosis(data).calls[0].refusal
        self.assertEqual(receipt['schema_correction'].get('expected_type'), 'array')
        self.assertEqual(receipt['schema_correction'].get('constraints'), {'maxItems':100})
        self.assertNotIn('UNTRUSTED_LINES', json.dumps(receipt))

    def test_pending_type_correction_refuses_already_visible_source_and_log(self):
        def corrected(history):
            facts = json.loads(history[0]['content'])
            pending = facts['repair_workflow']['schema_correction']
            self.assertEqual(pending['field'], 'diagnosis.candidate_plan.risks')
            self.assertEqual(facts['repair_workflow']['gaps'], [])
            self.assertIsNone(facts['repair_workflow']['active_hypothesis_id'])
            return {'action':'record_diagnosis','diagnosis':diagnosis()}

        def finish(history):
            facts = json.loads(history[0]['content'])
            self.assertNotIn('schema_correction', facts['repair_workflow'])
            return {'action':'finish','message':'Plan accepted; no edit, target unverified.'}

        report, _, ledger = self.fixture.run_script([
            [{'action':'read_file','path':PATH}, {'action':'read_log_window','start':1,'count':2}],
            {'action':'record_diagnosis','diagnosis':self.malformed()},
            [{'action':'read_file','path':PATH}, {'action':'read_log_window','start':1,'count':2}],
            corrected, finish], max_attempts=8)
        outputs = self.outputs()
        for refused in outputs[3:5]:
            self.assertFalse(refused['ok'])
            self.assertEqual(refused.get('error_code'), 'schema_retry_requires_diagnosis')
            self.assertEqual(refused['schema_correction']['field'], 'diagnosis.candidate_plan.risks')
            self.assertFalse(refused['schema_correction']['rejected_gaps_registered'])
        self.assertEqual(outputs[3]['current_evidence'], {
            'path':PATH,'sha256':HASH,'model_visible_ranges':[[0,15]]})
        self.assertEqual(outputs[4]['current_evidence']['model_visible_lines'], [1,2])
        self.assertEqual(report['progress'][2]['new_source_chars'], 0)
        self.assertEqual(report['progress'][2]['new_log_lines'], 0)
        self.assertEqual(report['workflow']['read_only_rounds'], 1)
        self.assertEqual(len(report['diagnosis']), 2)
        self.assertEqual(ledger.summary()['attempts'], 5)
        self.assertEqual(self.fixture.file.read_bytes(), b'int value = 1;\n')

    def test_omitted_observed_source_can_be_rehydrated_during_schema_correction(self):
        source = b'int value = 1;\n' + b'/* filler */\n'*800
        self.fixture.file.write_bytes(source)
        malformed = self.malformed()
        malformed['source_evidence'][0]['sha256'] = digest(source)
        malformed['candidate_plan']['changes'][0]['sha256'] = digest(source)
        original = ContextManager.rebuild
        losses=[]
        # Evict actual private/model-history bytes; byte pressure must not
        # fabricate loss of a protected first source observation.
        def tight(c,level,b):
            if not losses and PATH in c.sources:
                losses.append(runtime_fixture.evict_model_original(c,PATH,0,8192))
            return original(c,2,{**b,'context_history_byte_limit':5000})
        def reread(history):
            facts=json.loads(history[0]['content'])
            ranges=facts['sources'][PATH]['model_visible_ranges']
            self.assertFalse(any(a<=0 and b>=8192 for a,b in ranges))
            self.assertNotIn(source[:8192].decode(),json.dumps(history))
            return {'action':'read_file','path':PATH,'offset':0,'limit':8192}
        with patch.object(ContextManager, 'rebuild', tight):
            report, provider, _ = self.fixture.run_script([
                {'action':'read_file','path':PATH,'offset':0,'limit':8192},
                {'action':'record_diagnosis','diagnosis':malformed},
                reread,
                {'action':'finish','message':'Unresolved schema; original rehydrated, no candidate.'}],
                max_attempts=6)
        runtime_fixture.save_body_loss_evidence(self._testMethodName,provider,report,losses)
        self.assertEqual(len(losses),1)
        self.assertEqual(losses[0]['before']['observed_ranges'],losses[0]['after']['observed_ranges'])
        self.assertEqual(losses[0]['after']['sha256'],digest(source))
        outputs = self.outputs()
        self.assertTrue(outputs[2]['ok'])
        self.assertNotIn('schema_retry_requires_diagnosis', json.dumps(outputs[2]))
        self.assertEqual(report['workflow']['rehydration_reads'], 1)
        self.assertEqual(report['progress'][2]['new_source_chars'], 0)
        self.assertEqual(self.fixture.file.read_bytes(), source)

    def test_current_registered_gap_can_read_an_unread_range_while_schema_pending(self):
        other = self.fixture.file.parent/'other.c'
        other.write_bytes(b'int other = 3;\n')
        registered = gap()
        report, _, _ = self.fixture.run_script([
            {'action':'read_file','path':PATH},
            {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[registered])},
            {'action':'record_diagnosis','diagnosis':self.malformed()},
            {'action':'read_file','path':'input/other.c','offset':0,'limit':100,
             'evidence':{'gap_id':'G1','reason':'Inspect the accepted caller discriminator.'}},
            {'action':'finish','message':'Pending diagnosis schema; caller evidence observed.'}], max_attempts=8)
        outputs = self.outputs()
        self.assertTrue(outputs[3]['ok'])
        self.assertEqual(report['progress'][3]['new_source_chars'], 15)
        self.assertEqual(report['workflow']['gaps'][0]['id'], 'G1')
        self.assertEqual(report['workflow']['gaps'][0]['status'], 'open')
        self.assertFalse(report['candidate']['modified_paths'])

    def test_new_gap_for_an_independent_question_keeps_original_validation(self):
        first = gap()
        new = gap(path=PATH)
        new['id'] = 'G2'
        new['question'] = 'Does the currently observed value select the unsupported interface?'
        new['expected_discriminator'] = 'The exact current call value answers the independent caller question.'
        report, _, _ = self.fixture.run_script([
            {'action':'read_file','path':PATH},
            {'action':'record_diagnosis','diagnosis':diagnosis('fill_gap',[first])},
            {'action':'record_diagnosis','diagnosis':self.malformed()},
            {'action':'read_file','path':PATH,'offset':0,'limit':100,
             'evidence':{'gap_id':'G2','reason':'Read the explicitly declared discriminator.','new_gap':new}},
            {'action':'finish','message':'New question registered; schema correction remains unresolved.'}],
            max_attempts=8)
        self.assertTrue(self.outputs()[3]['ok'])
        self.assertEqual([item['id'] for item in report['workflow']['gaps']], ['G1','G2'])
        self.assertEqual(report['progress'][3]['new_source_chars'], 0)
        self.assertFalse(report['candidate']['modified_paths'])

    def test_changed_source_is_not_rejected_as_current_duplicate(self):
        def rejected(history):
            self.fixture.file.write_bytes(b'int value = 7;\n')
            return {'action':'record_diagnosis','diagnosis':self.malformed()}
        report, _, _ = self.fixture.run_script([
            {'action':'read_file','path':PATH}, rejected,
            {'action':'read_file','path':PATH},
            {'action':'finish','message':'Source changed; schema and target build unresolved.'}], max_attempts=6)
        self.assertTrue(self.outputs()[2]['ok'])
        self.assertEqual(report['progress'][2]['new_source_chars'], 15)
        self.assertEqual(report['source_versions'][PATH], digest(b'int value = 7;\n'))
        self.assertEqual(report['candidate']['modified_paths'], [PATH])
        self.assertIsNone(report['workflow']['first_apply_attempt'])

    def test_last_call_finish_defers_schema_without_requiring_another_read(self):
        def finish(history):
            facts = json.loads(history[0]['content'])
            self.assertEqual(facts['final_call']['required_action'], 'finish')
            self.assertIn('unresolved_diagnosis_schema', facts['final_call']['limitations'])
            self.assertTrue(facts['repair_workflow']['schema_correction']['deferred_until_resumed'])
            return {'action':'finish','message':'No candidate; schema correction and target validation unresolved.'}
        report, _, _ = self.fixture.run_script([
            {'action':'read_file','path':PATH},
            {'action':'record_diagnosis','diagnosis':self.malformed()}, finish], max_attempts=3)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertFalse(report['candidate']['modified_paths'])


if __name__ == '__main__':
    unittest.main()
