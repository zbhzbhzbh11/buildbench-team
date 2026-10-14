"""Literal initial-log retrieval, bounded evidence and native execution guards."""
import json
import unittest

from src import direct_controller
from src.common import AgentError, digest
from src.providers import Provider
from src.tests import test_direct_controller as direct_tests


class DirectLogSearchTests(unittest.TestCase):
    setUp = direct_tests.DirectTests.setUp
    run_script = direct_tests.DirectTests.run_script
    edit = direct_tests.DirectTests.edit

    def log(self, text):
        path = self.root / 'input/initial-build.log'
        path.write_bytes(text.encode('utf-8'))
        return path

    def search(self, query, **args):
        self.assertTrue(hasattr(direct_controller, '_search_log'), 'Initial-log search is not implemented')
        return direct_controller._search_log(self.root / 'input/initial-build.log', query, **args)

    def test_literal_hits_have_exact_context_hash_and_resumable_match_pagination(self):
        path = self.log('before\ncompile[v1]\nafter\ncompilev1\ncompile[v1]\nlast\n')
        first = self.search('compile[v1]', limit=1, context=1)
        self.assertEqual(first['sha256'], digest(path.read_bytes()))
        self.assertEqual([hit['line'] for hit in first['matches']], [2])
        self.assertEqual([(line['line'], line['text']) for line in first['lines']],
                         [(1, 'before'), (2, 'compile[v1]'), (3, 'after')])
        self.assertEqual(first['next_start'], 5)
        self.assertTrue(first['truncated'])
        second = self.search('compile[v1]', start=first['next_start'], limit=1, context=1)
        self.assertEqual([hit['line'] for hit in second['matches']], [5])
        self.assertEqual([line['line'] for line in second['lines']], [4, 5, 6])
        self.assertIsNone(second['next_start'])
        self.assertFalse(second['truncated'])

    def test_overlapping_context_is_returned_once_and_known_lines_keep_hit_positions(self):
        self.log('one\nhit a\nhit b\nfour\n')
        covered = {2}
        result = self.search('hit', context=1, covered=covered)
        self.assertEqual([hit['line'] for hit in result['matches']], [2, 3])
        self.assertEqual([line['line'] for line in result['lines']], [1, 3, 4])
        self.assertEqual(result['already_visible_lines'], [2])
        self.assertEqual(covered, {2}, 'Pure search must not grant observations to the caller')

    def test_unicode_long_line_matches_beyond_excerpt_without_granting_full_coverage(self):
        path = self.log('header\n' + '界' * 6000 + 'needle\nend\n')
        result = self.search('needle', context=0)
        self.assertEqual(result['matches'], [{'line': 2, 'offset': 6000}])
        self.assertEqual(result['sha256'], digest(path.read_bytes()))
        self.assertTrue(result['lines'][0]['truncated'])
        self.assertNotIn('\ufffd', result['lines'][0]['text'])
        self.assertTrue(result['truncated'])
        self.assertIsNone(result['next_start'])
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 16000)

    def test_output_cap_keeps_an_omitted_match_available_on_next_page(self):
        self.log(''.join('needle ' + '\t' * 1500 + '\n' for _ in range(30)))
        result = self.search('needle', limit=20, context=3)
        self.assertTrue(result['matches'])
        self.assertLess(len(result['matches']), 20, 'The fixture must hit the total output cap, not only the match limit')
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 16000)
        self.assertTrue(result['truncated'])
        self.assertGreater(result['next_start'], result['matches'][-1]['line'])
        following = self.search('needle', start=result['next_start'], context=0)
        self.assertEqual(following['matches'][0]['line'], result['next_start'])

    def test_total_output_cap_does_not_grant_observation_of_unreturned_context(self):
        text = ''.join('context ' + 'x' * 180 + '\n' for _ in range(3))
        self.log(''.join(text + 'needle-' + str(index) + '\n' + text for index in range(1, 25)))
        report, _, _ = self.run_script([
            {'action': 'search_log', 'query': 'needle-', 'limit': 20, 'context': 3},
            {'action': 'search_log', 'query': 'needle-20', 'context': 3}, {'action': 'finish'}])
        first, last = report['tool_results'][:2]
        self.assertTrue(first['ok'])
        self.assertLess(len(first['matches']), 20)
        self.assertTrue(first['truncated'])
        self.assertEqual(last['matches'], [{'line': 137, 'offset': 0}])
        self.assertEqual([line['line'] for line in last['lines']], list(range(134, 141)))
        self.assertEqual(last['already_visible_lines'], [])

    def test_illegal_parameters_are_rejected_by_helper_and_real_provider_schema(self):
        self.assertTrue(hasattr(direct_controller, '_search_log'), 'Initial-log search is not implemented')
        provider = Provider('https://api.deepseek.com', 'synthetic-secret', 'synthetic-model',
            provider_id='deepseek', protocol='responses', mode='native', parameters={},
            tool_specs=direct_controller.specs())
        bad = [{'query': ''}, {'query': 'x' * 257}, {'query': None}, {'query': 'x', 'start': 0},
               {'query': 'x', 'start': True}, {'query': 'x', 'limit': 0}, {'query': 'x', 'limit': 21},
               {'query': 'x', 'context': -1}, {'query': 'x', 'context': 4}, {'query': 'x', 'limit': 1.5}]
        for args in bad:
            with self.subTest(args=args):
                with self.assertRaises(AgentError):
                    self.search(**args)
                with self.assertRaises(ValueError):
                    provider.validate_action('search_log', args)
        with self.assertRaises(ValueError):
            provider.validate_action('search_log', {'query': 'x', 'path': 'output/target-build.log'})

    def test_native_read_batch_can_search_initial_log_but_never_later_build_output(self):
        initial = self.log('error: original failure\n' + 'context\n' * 70 + 'compile variant-z\n')
        later = self.root / 'output/target-build.log'
        later.write_text('later-only-marker\n', encoding='utf-8')
        before = initial.read_bytes(), self.file.read_bytes(), later.read_bytes()
        report, provider, _ = self.run_script([
            [{'action': 'read_file', 'path': 'input/value.c'},
             {'action': 'search_log', 'query': 'compile variant-z', 'context': 0}],
            {'action': 'search_log', 'query': 'later-only-marker'}, {'action': 'finish'}])
        self.assertTrue(report['tool_results'][1]['ok'])
        self.assertEqual(report['tool_results'][1]['matches'], [{'line': 72, 'offset': 0}])
        self.assertEqual(report['tool_results'][2]['matches'], [])
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(before, (initial.read_bytes(), self.file.read_bytes(), later.read_bytes()))
        payload = json.loads(provider.bodies[-1])['input']
        self.assertCountEqual([item['call_id'] for item in payload if item.get('type') == 'function_call'],
            [item['call_id'] for item in payload if item.get('type') == 'function_call_output'])

    def test_search_mixed_with_mutation_remains_fully_rejected(self):
        report, _, _ = self.run_script([{'action': 'read_file', 'path': 'input/value.c'},
            [{'action': 'search_log', 'query': 'error'}, self.edit()], {'action': 'finish'}])
        self.assertEqual([item['error'] for item in report['tool_results'][1:3]],
                         ['conflicting_tool_batch', 'conflicting_tool_batch'])
        self.assertEqual(self.file.read_bytes(), b'int value = 1;\n')

    def test_repeated_search_and_windows_reuse_only_fully_displayed_lines(self):
        self.log('error: original failure\n' + 'context\n' * 70 + 'unique compiler command\nafter\n')
        report, _, _ = self.run_script([
            {'action': 'search_log', 'query': 'unique compiler command', 'context': 1},
            {'action': 'search_log', 'query': 'unique compiler command', 'context': 1},
            {'action': 'read_log_window', 'start': 71, 'count': 3}, {'action': 'finish'}])
        first, second, third = report['tool_results'][:3]
        self.assertTrue(first['ok'])
        self.assertEqual(second['matches'], [{'line': 72, 'offset': 0}])
        self.assertEqual(second['lines'], [])
        self.assertEqual(second['already_visible_lines'], [71, 72, 73])
        self.assertEqual(third['text'], '')
        self.assertEqual(third['already_visible_lines'], [71, 72, 73])

    def test_initial_and_requested_truncated_windows_do_not_hide_a_later_long_line_search(self):
        self.log('error: ' + '界' * 6000 + 'needle\n')
        report, _, _ = self.run_script([
            {'action': 'read_log_window', 'start': 1, 'count': 1},
            {'action': 'search_log', 'query': 'needle', 'context': 0},
            {'action': 'search_log', 'query': 'needle', 'context': 0}, {'action': 'finish'}])
        for receipt in report['tool_results'][1:3]:
            self.assertTrue(receipt['ok'])
            self.assertEqual(receipt['matches'], [{'line': 1, 'offset': 6007}])
            self.assertTrue(receipt['lines'][0]['truncated'])
            self.assertEqual(receipt['already_visible_lines'], [])


if __name__ == '__main__':
    unittest.main()
