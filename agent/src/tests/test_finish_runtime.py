"""Actual controller regressions for the last advertised native tool scope."""
import json
import unittest

from src.tests import test_runtime as runtime_fixture


class FinishRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runtime_fixture.RuntimeTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def receipts(self):
        audit = json.loads((self.fixture.output / 'history.json').read_text())
        values = []
        for item in audit:
            if item.get('type') == 'function_call_output':
                values.append(json.loads(item['output']))
            elif item.get('role') == 'user':
                value = json.loads(item['content'])
                if 'ok' in value:
                    values.append(value)
        return values

    def test_last_unadvertised_read_is_paired_but_does_not_observe_source(self):
        report, provider, ledger = self.fixture.run_script([
            {'action':'read_file','path':'input/main.c'}], max_attempts=1)
        self.assertFalse(self.receipts()[0]['ok'])
        self.assertEqual(self.receipts()[0].get('error_code'), 'tool_not_available_in_request')
        self.assertEqual(self.receipts()[0].get('expected_next_actions'), ['finish'])
        self.assertFalse(report['source_versions'])
        self.assertFalse(report['progress'][0]['new_evidence'])
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(ledger.summary()['attempts'], 1)
        self.assertEqual([x['name'] for x in json.loads(provider.bodies[0])['tools']], ['finish'])

    def test_last_unadvertised_edit_never_executes_valid_current_patch(self):
        from src.common import digest
        # The valid patch comes from the earlier receipt; a finish-only request
        # may omit edit originals and still must reject this unadvertised tool.
        edit={'action':'apply_edits','edits':[{'kind':'edit','path':'input/main.c',
            'expected_sha256':digest(b'int value = 1;\n'),'old_text':'value = 1',
            'new_text':'value = 2','reason':'Observed earlier source value'}]}
        report, provider, _ = self.fixture.run_script([
            {'action':'read_file','path':'input/main.c'}, edit], max_attempts=2)
        self.assertEqual(self.fixture.file.read_bytes(), b'int value = 1;\n')
        self.assertEqual(self.receipts()[-1].get('error_code'), 'tool_not_available_in_request')
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertFalse(any(x.get('ok') for x in report['evidence_state'].get('edit_receipts', [])))
        self.assertEqual([x['name'] for x in json.loads(provider.bodies[-1])['tools']], ['finish'])
        self.assertEqual(report['termination']['kind'], 'budget_exhausted')

    def test_actual_last_finish_after_apply_keeps_stale_diagnosis_and_unverified_candidate(self):
        def finish(history):
            facts = json.loads(history[0]['content'])
            self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['finish'])
            self.assertEqual(facts['budget']['allowed_tools'], ['finish'])
            self.assertEqual(facts['current_diagnosis']['status'], 'stale_after_source_change')
            return {'action':'finish','message':'Applied candidate; target build remains unverified.'}
        report, provider, ledger = self.fixture.run_script([
            {'action':'read_file','path':'input/main.c'}, self.fixture.edit, finish], max_attempts=3)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(self.fixture.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(report['candidate']['verification_status'], 'unverified')
        self.assertEqual(report['target_validation'], 'not_run')
        self.assertEqual(report['requests'][-1]['planned_followup_reservation']['estimated_calls'], 0)
        self.assertEqual(ledger.summary()['attempts'], 3)
        calls = [x['call_id'] for x in provider.histories[-1] if x.get('type') == 'function_call']
        results = [x['call_id'] for x in provider.histories[-1] if x.get('type') == 'function_call_output']
        self.assertCountEqual(calls, results)

    def test_last_finish_without_candidate_preserves_honest_limitation(self):
        report, _, _ = self.fixture.run_script([
            {'action':'finish','message':'Insufficient source evidence; no candidate produced.'}], max_attempts=1)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(report['target_validation'], 'not_run')
        self.assertEqual(self.fixture.file.read_bytes(), b'int value = 1;\n')

    def test_json_final_scope_also_rejects_unadvertised_read(self):
        report, _, _ = self.fixture.run_script([
            {'action':'read_file','path':'input/main.c'}], max_attempts=1, protocol_profile='longcat')
        self.assertFalse(self.receipts()[0]['ok'])
        self.assertEqual(self.receipts()[0].get('error_code'), 'tool_not_available_in_request')
        self.assertFalse(report['source_versions'])


if __name__ == '__main__':
    unittest.main()
