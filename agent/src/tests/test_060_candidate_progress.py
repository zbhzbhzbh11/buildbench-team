"""Drive the real direct controller through first-candidate and edit recovery paths."""
import json
import unittest
from unittest.mock import patch

from src.tests import test_direct_controller as fixture


class CandidateProgressTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def read(self, path='input/value.c', **args):
        return {'action': 'read_file', 'path': path, **args}

    def tools_in(self, provider, index):
        return {row['name'] for row in json.loads(provider.bodies[index])['tools']}

    def side_files(self):
        reads = []
        for index in range(3):
            name = f'notes-{index}.txt'
            (self.root/'work/repo/input'/name).write_text('Unrelated note '+str(index))
            reads.append(self.read('input/'+name))
        return reads

    @patch('src.direct_controller.FOCUS_AFTER_REQUESTS', 3, create=True)
    def test_distinct_background_reads_cannot_keep_general_search_open(self):
        report, provider, _ = self.run_script([
            *self.side_files(), {'action': 'list_files'}, self.read(), self.edit(), {'action': 'finish'}],
            direct_delivery=True, tokens=300000)
        self.assertNotIn('list_files', self.tools_in(provider, 3))
        self.assertEqual(report['tool_results'][3].get('error_code'), 'candidate_phase_tool_unavailable')
        self.assertEqual(self.tools_in(provider, 5), {'apply_edits', 'record_hypothesis', 'finish'})
        self.assertTrue(report['delivery_eligibility']['eligible'])
        self.assertEqual(report['candidate_progress']['first_legal_edit_request'], 6)

    @patch('src.direct_controller.FOCUS_AFTER_REQUESTS', 3, create=True)
    def test_fresh_focused_observation_can_justify_another_probe_window(self):
        (self.root/'work/repo/input/contract.h').write_text('#define EXPECTED_VALUE 2\n')
        def replan(history):
            output = [json.loads(row['output']) for row in history if row.get('type')=='function_call_output']
            return {'action': 'record_hypothesis', 'status': 'investigating',
                    'claim': 'The implementation may disagree with its declared contract.',
                    'explanation': 'The latest read shows the current initializer.',
                    'support_ids': next(row['evidence_ids'] for row in reversed(output)
                                        if row.get('path')=='input/value.c'),
                    'next_probe': 'Read the header that defines the expected value.'}
        report, provider, _ = self.run_script([
            *self.side_files(), self.read(), self.read(), replan,
            self.read('input/contract.h'), self.edit(), {'action': 'finish'}],
            direct_delivery=True, tokens=300000)
        self.assertNotIn('read_file', self.tools_in(provider, 5))
        self.assertIn('read_file', self.tools_in(provider, 6))
        self.assertEqual(report['candidate_progress']['evidence_renewals'], 1)
        self.assertTrue(report['delivery_eligibility']['eligible'])

    @patch('src.direct_controller.FOCUS_AFTER_REQUESTS', 3, create=True)
    def test_rewording_without_new_evidence_cannot_reopen_reading(self):
        report, provider, _ = self.run_script([
            *self.side_files(), self.read(), self.read(),
            {'action': 'record_hypothesis', 'status': 'investigating', 'claim': 'A possible cause.',
             'explanation': 'Check more files.', 'next_probe': 'Read elsewhere.'},
            {'action': 'finish'}], direct_delivery=True, tokens=300000)
        self.assertEqual(self.tools_in(provider, 6), {'apply_edits', 'finish'})
        self.assertFalse(report['delivery_eligibility']['eligible'])

    def test_stale_edit_requires_the_rejected_path_before_retry(self):
        (self.root/'work/repo/input/other.txt').write_text('Unrelated text')
        report, provider, _ = self.run_script([
            self.read(), self.edit(version='a'*64), self.read('input/other.txt'),
            self.read(), self.edit(), {'action': 'finish'}],
            direct_delivery=True, tokens=300000)
        self.assertEqual(report['tool_results'][1].get('error_code'), 'source_edit_stale_version')
        self.assertEqual(report['tool_results'][2].get('error_code'), 'edit_recovery_target_mismatch')
        self.assertNotIn('list_files', self.tools_in(provider, 2))
        self.assertEqual(self.tools_in(provider, 4), {'apply_edits', 'finish'})
        self.assertEqual(report['candidate_progress']['recoveries_resolved'], 1)
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_unobserved_edit_has_exact_read_recovery_and_keeps_edit_guard(self):
        report, provider, _ = self.run_script([
            self.read(limit=1), self.edit(), self.read(offset=4), self.edit(), {'action': 'finish'}],
            direct_delivery=True, tokens=300000)
        refused = report['tool_results'][1]
        self.assertEqual(refused['error_code'], 'source_edit_range_unobserved')
        self.assertEqual(refused['recovery']['arguments']['offset'], 4)
        self.assertNotIn('apply_edits', self.tools_in(provider, 2))
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_invalid_edit_parameters_get_a_correction_request(self):
        malformed = self.edit()
        del malformed['edits'][0]['reason']
        report, provider, _ = self.run_script([
            self.read(), malformed, self.edit(), {'action': 'finish'}],
            direct_delivery=True, tokens=300000)
        self.assertEqual(self.tools_in(provider, 2), {'apply_edits', 'finish'})
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_policy_recovery_uses_independent_evidence_before_revised_edit(self):
        path = 'input/Makefile'
        (self.root/'work/repo'/path).write_bytes(b'CFLAGS = -O2\n')
        (self.root/'work/repo/input/compiler-info.txt').write_text('Compiler supports -fPIC for shared objects.')
        edit = {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': path,
                 'old_text': '-O2', 'new_text': '-O2 -fPIC',
                 'reason': 'Build shared objects using the target compiler PIC option.'}]}
        report, provider, _ = self.run_script([
            self.read(path), edit, self.read('input/compiler-info.txt'), edit,
            self.read(path), {'action': 'finish'}], direct_delivery=True, tokens=300000)
        self.assertEqual(report['tool_results'][1]['error_code'], 'build_option_evidence_required')
        self.assertNotIn('list_files', self.tools_in(provider, 2))
        self.assertEqual(self.tools_in(provider, 3), {'apply_edits', 'finish'})
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_alternating_refusals_cannot_restart_an_exhausted_recovery(self):
        from src.candidate_progress import CandidateProgress, RECOVERY_REQUESTS

        state = CandidateProgress()
        codes = ('invalid_edit_parameters', 'source_edit_line_endings')
        for attempt in range(1, RECOVERY_REQUESTS + 3):
            phase, _ = state.scope(100, False)
            state.observe(phase, ['apply_edits'], [{'ok': False, 'error_code': codes[attempt % 2]}],
                          [], attempt, False)
        self.assertEqual(state.recoveries_started, 1)
        self.assertEqual(state.recovery_requests, RECOVERY_REQUESTS)
        self.assertEqual(state.scope(100, False)[0], 'candidate_decision')

    def test_full_replacement_recovery_can_read_more_than_one_page(self):
        original = '/*' + 'x'*9500 + '*/\nint value = 1;\n'
        self.file.write_bytes(original.encode())
        replace = {'action': 'apply_edits', 'edits': [{'kind': 'replace', 'path': 'input/value.c',
                   'content': original.replace('value = 1', 'value = 2'),
                   'reason': 'Update the observed initializer.'}]}
        report, provider, _ = self.run_script([
            self.read(limit=1), replace, self.read(offset=1, limit=4096),
            self.read(offset=4097, limit=6000), replace, {'action': 'finish'}],
            direct_delivery=True, tokens=300000)
        self.assertEqual(report['tool_results'][1]['error_code'], 'source_edit_full_read_required')
        self.assertIn('read_file', self.tools_in(provider, 3))
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_newly_cited_observations_do_not_extend_probe_windows_indefinitely(self):
        from src.candidate_progress import CandidateProgress

        state = CandidateProgress(threshold=0)
        for window in range(4):
            evidence = f'actual-{window}'
            for _ in range(2):
                phase, _ = state.scope(100, False)
                self.assertEqual(phase, 'candidate_probe')
                state.observe(phase, ['read_file'], [{'ok': True}], [evidence], 0, False)
            phase, tools = state.scope(100, False)
            if window == 3:
                self.assertEqual(tools, ['apply_edits', 'finish'])
                break
            self.assertIn('record_hypothesis', tools)
            state.observe(phase, ['record_hypothesis'], [{'ok': True, 'support_ids': [evidence],
                          'next_probe': 'Check the other declaration.'}], [], 0, False)

    def test_changing_recovery_page_hint_cannot_reset_the_episode_limit(self):
        from src.candidate_progress import CandidateProgress, RECOVERY_REQUESTS

        state = CandidateProgress()
        refusal = {'ok': False, 'error_code': 'source_edit_range_unobserved', 'sha256': 'a'*64,
                   'recovery': {'tool': 'read_file', 'arguments': {'path': 'input/value.c', 'offset': 4}}}
        state.observe('normal', ['apply_edits'], [refusal], [], 1, False)
        for request in range(RECOVERY_REQUESTS):
            state.observe('edit_recovery_read', ['read_file'], [{'ok': False}], [], request+2, False)
        refusal['recovery']['arguments']['offset'] = 8
        state.observe('candidate_decision', ['apply_edits'], [refusal], [], RECOVERY_REQUESTS+2, False)
        self.assertEqual(state.recoveries_started, 1)
        self.assertIsNone(state.recovery)
