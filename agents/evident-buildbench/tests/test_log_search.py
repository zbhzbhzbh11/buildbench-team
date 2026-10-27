import hashlib
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from src import debian_tools
from src import log_search as logs
from src.case_adapter import CaseContext
from src.controller import AutoRepairClient, specs


class LogSearch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / 'build.log'

    def write(self, text):
        raw = text.encode('utf-8') if isinstance(text, str) else text
        self.path.write_bytes(raw)
        return raw

    def test_middle_failure_omitted_by_summary_is_searchable(self):
        self.write('error: harmless setup\n' * 100 + 'passing\n' * 300 +
                   '--- FAIL: TestCreatePing (0.01s)\n' + 'passing\n' * 400)
        self.assertNotIn('TestCreatePing', debian_tools.log_excerpt(self.path)['excerpt'])
        result = logs.search_log(self.path, '--- FAIL:', 1)
        self.assertEqual(result['matched_lines'], [401])
        self.assertEqual(result['selected_ranges'], [[399, 403]])
        self.assertIn('401: --- FAIL: TestCreatePing (0.01s)', result['excerpt'])
        exact = debian_tools.log_excerpt(self.path, start=399, end=403)
        self.assertEqual(result['excerpt'], exact['excerpt'])

    def test_query_is_case_insensitive_literal_not_regex(self):
        self.write('Error [x].* invalid\nerror xZZ\n')
        result = logs.search_log(self.path, 'error [X].*', 1)
        self.assertEqual(result['matched_lines'], [1])
        self.assertEqual(result['match_count'], 1)

    def test_pagination_covers_all_matches_with_bounded_json(self):
        self.write(''.join('--- FAIL: Test' + str(i) + 'x' * 700 + '\ncontext\n' for i in range(70)))
        found = []
        start = 1
        for _ in range(71):
            result = logs.search_log(self.path, '--- FAIL:', start)
            self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 16000)
            self.assertLessEqual(len(result['matched_lines']), 50)
            self.assertTrue(result['scan_complete'])
            self.assertEqual(result['matches_omitted'], result['match_count'] - len(result['matched_lines']))
            found.extend(result['matched_lines'])
            if result['next_start'] is None:
                break
            self.assertGreater(result['next_start'], result['matched_lines'][-1])
            start = result['next_start']
        else:
            self.fail('search cursor never completed')
        self.assertEqual(found, list(range(1, 140, 2)))

    def test_empty_result_reports_completed_query_not_missing_log(self):
        raw = self.write('normal\nerror: another failure\n')
        result = logs.search_log(self.path, 'unknown test', 1)
        self.assertEqual(result['matched_lines'], [])
        self.assertEqual(result['match_count'], 0)
        self.assertEqual(result['searched_range'], [1, 2])
        self.assertTrue(result['scan_complete'])
        self.assertIsNone(result['next_start'])
        self.assertFalse(result['truncated'])
        self.assertEqual(result['sha256'], hashlib.sha256(raw).hexdigest())

    def test_dense_matches_have_explicit_hit_limit_and_continuation(self):
        self.write('FAIL\n' * 120)
        result = logs.search_log(self.path, 'FAIL', 1)
        self.assertEqual(result['matched_lines'], list(range(1, 51)))
        self.assertEqual(result['match_count'], 120)
        self.assertEqual(result['matches_omitted'], 70)
        self.assertEqual(result['next_start'], 51)
        self.assertTrue(result['truncated'])

    def test_start_limits_results_to_requested_suffix(self):
        self.write('FAIL first\nnormal\nFAIL second\n')
        result = logs.search_log(self.path, 'FAIL', 2)
        self.assertEqual(result['matched_lines'], [3])
        self.assertEqual(result['match_count'], 1)
        self.assertEqual(result['searched_range'], [2, 3])

    def test_long_line_preview_keeps_interior_match_and_exact_log_remains(self):
        raw = self.write('a' * 5000 + 'NEEDLE' + 'b' * 5000 + '\n')
        result = logs.search_log(self.path, 'needle', 1)
        self.assertEqual(result['matched_lines'], [1])
        self.assertIn('NEEDLE', result['excerpt'])
        self.assertEqual(result['truncated_lines'], [1])
        self.assertTrue(result['truncated'])
        self.assertLessEqual(len(result['excerpt']), 850)
        self.assertEqual(debian_tools.log_excerpt(self.path, 1, 1)['excerpt'], '1: ' + raw[:-1].decode())
        self.assertEqual(self.path.read_bytes(), raw)

    def test_streaming_matches_original_line_and_byte_identity(self):
        raw = self.write(b'normal\r\n--- FAIL: first\r\xe4\xb8\xad\xe6\x96\x87\xe2\x80\xa8FAIL\xff tail')
        with patch.object(pathlib.Path, 'read_bytes', side_effect=AssertionError('whole-file read')):
            with patch.object(debian_tools, 'LOG_READ_CHUNK', 7):
                result = logs.search_log(self.path, 'FAIL', 1)
        self.assertEqual(result['matched_lines'], [2, 4])
        self.assertEqual(result['total_lines'], 4)
        self.assertEqual(result['sha256'], hashlib.sha256(raw).hexdigest())
        self.assertIn('4: FAIL\ufffd tail', result['excerpt'])

    def test_log_changed_during_scan_is_rejected(self):
        self.write('FAIL first\n')
        original = logs._log_lines

        def mutate(stream, sha):
            yield from original(stream, sha)
            with self.path.open('ab') as output:
                output.write(b'changed\n')

        with patch.object(logs, '_log_lines', mutate):
            with self.assertRaisesRegex(ValueError, 'log_changed_during_read'):
                logs.search_log(self.path, 'FAIL', 1)

    def test_invalid_queries_and_ranges_are_rejected(self):
        self.write('FAIL\n')
        for query in ('', '  ', 'x\ny', 'x' * 257, None):
            with self.subTest(query=query):
                with self.assertRaisesRegex(ValueError, 'invalid_log_query'):
                    logs.search_log(self.path, query, 1)
        for start in (0, -1, True, '1', 3):
            with self.subTest(start=start):
                with self.assertRaisesRegex(ValueError, 'invalid_log_search_start'):
                    logs.search_log(self.path, 'FAIL', start)

    def test_empty_log_is_searchable(self):
        self.write(b'')
        result = logs.search_log(self.path, 'FAIL', 1)
        self.assertEqual(result['total_lines'], 0)
        self.assertEqual(result['searched_range'], [])
        self.assertEqual(result['matched_lines'], [])

    def test_too_small_response_budget_fails_explicitly(self):
        self.write('FAIL\n')
        with patch.object(logs, 'LOG_SEARCH_CHARS', 100):
            with self.assertRaisesRegex(ValueError, 'log_search_response_too_small'):
                logs.search_log(self.path, 'FAIL', 1)

    def test_oversized_physical_line_has_explicit_error(self):
        self.write('x' * 100 + '\nFAIL\n')
        with patch.object(debian_tools, 'LOG_MAX_LINE_CHARS', 64):
            with self.assertRaisesRegex(ValueError, 'log_line_too_long'):
                logs.search_log(self.path, 'FAIL', 1)


class ControllerLogSearch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        for name in ('input', 'work/repo', 'output'):
            (root / name).mkdir(parents=True)
        (root / 'input/case.json').write_text(json.dumps({'case_id': 'log-case', 'platform': {
            'source_arch': 'aarch64', 'target_arch': 'x86_64'}}))
        (root / 'input/initial-build.log').write_bytes(b'passing\n--- FAIL: TestCreatePing\n')
        (root / 'work/repo/README').write_bytes(b'unchanged\n')
        self.context = CaseContext.load(root)

    def test_registered_tool_searches_log_outside_source_tree(self):
        client = AutoRepairClient(self.context, None, knowledge_enabled=False)
        result = client.dispatch('search_log', json.dumps({'query': 'FAIL', 'start': 1}))
        self.assertEqual(result['matched_lines'], [2])
        schema = next(tool for tool in specs() if tool['name'] == 'search_log')['parameters']
        self.assertEqual(schema['properties'], {'query': {'type': 'string'}, 'start': {'type': 'integer'}})
        self.assertFalse(schema['additionalProperties'])

    def test_caller_cannot_inject_a_path_or_boolean_start(self):
        client = AutoRepairClient(self.context, None, knowledge_enabled=False)
        for args in ({'query': 'FAIL', 'start': 1, 'path': '../secret'}, {'query': 'FAIL', 'start': True}):
            result = client.dispatch('search_log', json.dumps(args))
            self.assertFalse(result['success'])
            self.assertEqual(result['error'], 'invalid_arguments')

    def test_search_uses_latest_feedback_log(self):
        client = AutoRepairClient(self.context, None, knowledge_enabled=False)
        fresh = self.context.log.with_name('fresh.log')
        fresh.write_bytes(b'error: fresh failure\n')
        client.state.update_feedback({'candidate_hash': client.initial_hash, 'status': 'build_failed',
                                     'log_path': str(fresh)}, client.initial_hash)
        result = client.dispatch('search_log', json.dumps({'query': 'fresh', 'start': 1}))
        self.assertEqual(result['matched_lines'], [1])
        self.assertEqual(result['sha256'], hashlib.sha256(b'error: fresh failure\n').hexdigest())

    def test_unavailable_initial_summary_still_allows_search(self):
        with patch('src.controller.log_excerpt', side_effect=ValueError('summary unavailable')):
            client = AutoRepairClient(self.context, None, knowledge_enabled=False)
        self.assertTrue(client.state.feedback['excerpt']['summary_unavailable'])
        result = client.dispatch('search_log', json.dumps({'query': 'TestCreatePing', 'start': 1}))
        self.assertEqual(result['matched_lines'], [2])

    def test_search_then_exact_read_survives_full_controller_loop(self):
        class Sequence:
            def __init__(self):
                self.requests = []

            def request(self, items, tools, stage, force=None):
                self.requests.append(json.loads(json.dumps(items)))
                name, args = [('search_log', {'query': 'FAIL', 'start': 1}),
                              ('read_log', {'start': 1, 'end': 2}),
                              ('finish', {'summary': 'failure localized; repair unverified'})][len(self.requests) - 1]
                return {'status': 'completed', 'output': [{'type': 'function_call', 'call_id': str(len(self.requests)),
                        'name': name, 'arguments': json.dumps(args)}]}

        provider = Sequence()
        result = AutoRepairClient(self.context, provider, max_rounds=5, knowledge_enabled=False,
                                  delivery_policy='after_delivery').run()
        search = json.loads(provider.requests[1][-1]['output'])
        exact = json.loads(provider.requests[2][-1]['output'])
        self.assertEqual(search['matched_lines'], [2])
        self.assertEqual(exact['excerpt'], '1: passing\n2: --- FAIL: TestCreatePing')
        self.assertEqual(search['sha256'], exact['sha256'])
        self.assertEqual(result['candidate_status'], 'unchanged')
        self.assertEqual(result['build_attempts'], 0)


if __name__ == '__main__':
    unittest.main()
