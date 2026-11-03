"""Real provider parsing and model-visible recovery receipts in formal mode."""
import json
import unittest

from src.tests import test_direct_controller as direct_tests


class DirectFeedbackTests(unittest.TestCase):
    setUp = direct_tests.DirectTests.setUp
    run_script = direct_tests.DirectTests.run_script
    edit = direct_tests.DirectTests.edit

    def latest_receipt(self, history):
        outputs = [item for item in history if item.get('type') == 'function_call_output']
        return json.loads(outputs[-1]['output'])

    def test_unmatched_edit_has_recovery_without_granting_observation(self):
        invalid = self.edit()
        invalid['edits'][0]['old_text'] = 'invented missing source'
        def inspect(history):
            receipt = self.latest_receipt(history)
            self.assertFalse(receipt['ok'])
            self.assertEqual(receipt['error_code'], 'source_edit_match_not_unique')
            self.assertEqual(receipt['match_count'], 0)
            self.assertEqual(receipt['recovery']['tool'], 'read_file')
            self.assertEqual(receipt['recovery']['arguments']['path'], 'input/value.c')
            self.assertEqual(self.file.read_bytes(), b'int value = 1;\n')
            return self.edit()
        report, _, _ = self.run_script([
            {'action': 'read_file', 'path': 'input/value.c'}, invalid, inspect, {'action': 'finish'}])
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')

    def test_missing_edit_reason_is_visible_and_correctable_without_applying_rejected_edit(self):
        rejected = self.edit()
        del rejected['edits'][0]['reason']
        rejected['edits'][0]['new_text'] = 'value = 31337 /* private-rejected-value */'

        def correct_from_feedback(history):
            self.assertEqual(self.file.read_bytes(), b'int value = 1;\n')
            receipt = self.latest_receipt(history)
            self.assertEqual(receipt['error'], 'invalid_tool_parameters')
            self.assertEqual(receipt.get('error_code'), 'invalid_tool_parameters')
            self.assertEqual(receipt.get('field'), 'edits[]')
            self.assertEqual(receipt.get('required_fields'), ['reason'])
            self.assertTrue(receipt.get('retryable'))
            self.assertIn('Correct', receipt.get('suggested_next_action', ''))
            self.assertNotIn('private-rejected-value', json.dumps(receipt))
            self.assertNotIn('Only independent reads', receipt.get('guidance', ''))
            return self.edit()

        report, _, _ = self.run_script([
            {'action': 'read_file', 'path': 'input/value.c'}, rejected,
            correct_from_feedback, {'action': 'finish'}])
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(sum(not item['ok'] for item in report['tool_results']), 1)

    def test_missing_search_query_uses_the_same_structured_recovery(self):
        def correct_from_feedback(history):
            receipt = self.latest_receipt(history)
            self.assertEqual(receipt['error'], 'invalid_tool_parameters')
            self.assertEqual(receipt.get('field'), 'arguments')
            self.assertEqual(receipt.get('required_fields'), ['query'])
            self.assertNotIn('private-filter', json.dumps(receipt))
            return {'action': 'search_text', 'query': 'value', 'pattern': 'input/*'}

        report, _, _ = self.run_script([
            {'action': 'search_text', 'pattern': 'private-filter'},
            correct_from_feedback, {'action': 'finish'}])
        self.assertEqual(report['tool_results'][1]['matches'][0]['path'], 'input/value.c')
        self.assertEqual(report['candidate']['modified_paths'], [])

    def test_mixed_batch_still_rejects_every_call_with_batch_guidance(self):
        report, provider, _ = self.run_script([
            {'action': 'read_file', 'path': 'input/value.c'},
            [{'action': 'read_file', 'path': 'input/value.c'}, self.edit()],
            {'action': 'finish'}])
        outputs = [item for item in json.loads(provider.bodies[-1])['input']
                   if item.get('type') == 'function_call_output']
        for item in outputs[-2:]:
            receipt = json.loads(item['output'])
            self.assertFalse(receipt['ok'])
            self.assertEqual(receipt['error'], 'conflicting_tool_batch')
            self.assertIn('alone', receipt['guidance'])
        self.assertEqual(self.file.read_bytes(), b'int value = 1;\n')
        self.assertEqual(report['candidate']['modified_paths'], [])

    def test_invalid_json_receipt_explains_json_without_echoing_the_arguments(self):
        raw = {'status': 'completed', 'output': [{'type': 'function_call', 'call_id': 'bad-json',
            'name': 'apply_edits', 'arguments': '{"private-value":'}]}

        def inspect_feedback(history):
            receipt = self.latest_receipt(history)
            self.assertEqual(receipt['error'], 'invalid_arguments_json')
            self.assertIn('JSON', receipt['guidance'])
            self.assertNotIn('private-value', json.dumps(receipt))
            return {'action': 'finish'}

        report, _, _ = self.run_script([{'raw': raw}, inspect_feedback])
        self.assertEqual(report['candidate']['modified_paths'], [])

    def test_truncated_response_never_executes_valid_looking_edit_and_requests_smaller_retry(self):
        raw = {'status': 'incomplete', 'output': [{'type': 'function_call', 'call_id': 'truncated',
            'name': 'apply_edits',
            'arguments': json.dumps({key: value for key, value in self.edit().items() if key != 'action'})}]}

        def inspect_feedback(history):
            self.assertEqual(self.file.read_bytes(), b'int value = 1;\n')
            receipt = self.latest_receipt(history)
            self.assertEqual(receipt['error'], 'output_incomplete')
            self.assertRegex(receipt['guidance'].lower(), 'smaller|shorter|reduce')
            return {'action': 'finish'}

        report, _, _ = self.run_script([
            {'action': 'read_file', 'path': 'input/value.c'}, {'raw': raw}, inspect_feedback])
        self.assertEqual(report['candidate']['modified_paths'], [])

    def test_text_only_native_response_gets_transport_specific_correction(self):
        for text, error in [('private-body-value', 'body_text_in_native_mode'),
                            ('DSML private-body-value', 'body_dsml')]:
            with self.subTest(error=error):
                raw = {'status': 'completed', 'output': [{'type': 'message', 'role': 'assistant',
                    'content': [{'type': 'output_text', 'text': text}]}]}

                def inspect_feedback(history):
                    correction = json.loads(history[-2]['content'])['correction']
                    self.assertIsInstance(correction, dict)
                    self.assertEqual(correction['error'], error)
                    self.assertIn('native', correction['guidance'].lower())
                    self.assertNotIn('private-body-value', json.dumps(correction))
                    return {'action': 'finish'}

                report, _, _ = self.run_script([{'raw': raw}, inspect_feedback])
                self.assertEqual(report['candidate']['modified_paths'], [])


if __name__ == '__main__':
    unittest.main()
