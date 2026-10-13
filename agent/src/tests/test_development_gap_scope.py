"""Accepted gap scope through native parsing, controller, compaction and wire."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from src.common import AgentError, digest
from src.controller import SYSTEM
from src.request_planner import RequestPlanner
from src.tests import test_development_first_source_workflow as first_fixture
from src.tests.test_repair_workflow import diagnosis, gap, PATH, HASH


CALLER = 'input/caller.c'
CALLER_BYTES = b'int caller = 1;\n'


class DevelopmentGapScopeTests(unittest.TestCase):
    def setUp(self):
        self.harness = first_fixture.DevelopmentFirstSourceWorkflowTests(methodName='runTest')
        self.harness.setUp()
        self.addCleanup(self.harness.doCleanups)
        self.harness._testMethodName = self._testMethodName
        self.fixture = self.harness.fixture
        (self.fixture.file.parent / 'caller.c').write_bytes(CALLER_BYTES)

    @staticmethod
    def read(gap_id='G1', **changes):
        return {'action': 'read_file', 'path': CALLER, 'offset': 0, 'limit': 100,
            'evidence': {'gap_id': gap_id, 'reason': 'Check the accepted caller discriminator'}, **changes}

    @staticmethod
    def discovery():
        return diagnosis('fill_gap', [gap(path=CALLER)])

    @staticmethod
    def resolved_candidate():
        data = diagnosis('candidate', [gap('answered', path=CALLER)])
        data['source_evidence'].append({'path': CALLER, 'sha256': digest(CALLER_BYTES)})
        return data

    @staticmethod
    def finish():
        return {'action': 'finish', 'message': 'Candidate and unresolved target build reported honestly.'}

    def run_native(self, steps, **options):
        return self.harness.run_native(steps, **options)

    def assert_scope(self, provider, index, names=None, *, reason='gap_evidence'):
        tools, facts = self.harness.request(provider, index)
        expected = names or ['read_file', 'record_diagnosis', 'finish']
        self.assertEqual(tools, expected, 'An accepted gap needs a bounded actual wire tool union.')
        self.assertEqual(facts['budget']['allowed_tools'], expected)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], expected)
        self.assertEqual(facts['budget']['request_scope_reason'], reason)
        self.assertNotIn('first_source_execution', facts['repair_workflow'])
        self.assertNotIn('omit evidence', facts['budget']['recommendation'])
        self.assertEqual(provider.bodies[index], provider.prepare(
            SYSTEM,
            provider.histories[index], provider.output_limits[index], allowed_tools=tuple(expected)))

    def test_real_gap_read_revision_candidate_edit_and_independent_finish_on_both_native_protocols(self):
        for native_chat in (False, True):
            if native_chat:
                self.setUp()
            with self.subTest(native_chat=native_chat):
                report, provider, ledger = self.run_native([
                    {'action': 'read_file', 'path': PATH},
                    {'action': 'record_diagnosis', 'diagnosis': self.discovery()},
                    self.read('invented'), self.read(),
                    {'action': 'record_diagnosis', 'diagnosis': self.resolved_candidate()},
                    self.fixture.edit, self.finish()], native_chat=native_chat, max_attempts=7)
                self.assert_scope(provider, 2)
                self.assert_scope(provider, 3)
                receipts = self.harness.receipts()
                self.assertEqual(receipts[2]['error_code'], 'active_gap_required')
                self.assertTrue(receipts[3]['ok'])
                self.assertEqual(receipts[3]['content'], CALLER_BYTES.decode())
                self.assertIn('G1', report['progress'][3]['workflow']['gap_observations'])
                self.assertEqual(report['progress'][2]['new_source_chars'], 0)
                self.assertEqual(report['progress'][3]['new_source_chars'], len(CALLER_BYTES))
                self.assertEqual(self.fixture.file.read_bytes(), b'int value = 2;\n')
                self.assertEqual(self.harness.transactions, 1)
                self.assertEqual(ledger.summary()['attempts'], 7)
                self.assertEqual(report['termination']['kind'], 'model_finished')
                self.assertEqual(report['candidate']['verification_status'], 'unverified')
                self.assertEqual(self.harness.request(provider, 6)[0], ['finish'])

    def test_multiple_gap_tools_are_a_union_and_read_only_batch_stays_legal(self):
        data = self.discovery()
        log_gap = deepcopy(gap())
        log_gap.update(id='G2', target={'tool': 'read_log_window', 'start': 2, 'count': 1})
        duplicate_tool = deepcopy(gap(path=PATH))
        duplicate_tool['id'] = 'G3'
        data['gaps'].extend([log_gap, duplicate_tool])
        report, provider, _ = self.run_native([
            {'action': 'read_file', 'path': PATH}, {'action': 'record_diagnosis', 'diagnosis': data},
            [self.read(), {'action': 'read_log_window', 'start': 2, 'count': 1,
                'evidence': {'gap_id': 'G2', 'reason': 'Check the accepted log discriminator'}}],
            self.finish()], max_attempts=4)
        self.assert_scope(provider, 2, ['read_file', 'read_log_window', 'record_diagnosis', 'finish'])
        self.assertTrue(all(item['ok'] for item in self.harness.receipts()[2:4]))
        self.assertEqual(set(report['workflow']['gap_observations']), {'G1', 'G2'})
        self.assertEqual(self.harness.transactions, 0)

    def test_missing_or_mismatched_gap_binding_never_reads_source(self):
        bare = self.read()
        bare.pop('evidence')
        report, provider, _ = self.run_native([
            {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': self.discovery()},
            bare, self.read(limit=99), self.read('invented'), self.read(), self.finish()], max_attempts=7)
        receipts = self.harness.receipts()
        self.assertEqual([item.get('error_code') for item in receipts[2:5]],
            ['active_gap_required', 'evidence_action_does_not_match_gap_target', 'active_gap_required'])
        self.assertTrue(receipts[5]['ok'])
        self.assertTrue(all(item['new_source_chars'] == 0 for item in report['progress'][2:5]))
        self.assertEqual(report['workflow']['open_gap_ids'], ['G1'])
        self.assert_scope(provider, 5)

    def test_gap_scope_keeps_two_round_limit_without_id_or_prose_refresh(self):
        restated = self.discovery()
        restated['gaps'][0]['id'] = 'G2'
        restated['hypothesis'] = 'Equivalent observed facts, differently worded.'
        contexts=[]
        planned=RequestPlanner.plan
        def capture(planner,provider,prompt,context,budget,ledger,**options):
            result=planned(planner,provider,prompt,context,budget,ledger,**options)
            contexts.append((deepcopy(context),deepcopy(options['workflow'])))
            return result
        with patch.object(RequestPlanner,'plan',capture):
            report, provider, _ = self.run_native([
                {'action': 'read_file', 'path': PATH},
                {'action': 'record_diagnosis', 'diagnosis': self.discovery()}, self.read(), self.read(),
                {'action': 'record_diagnosis', 'diagnosis': restated}, self.read('G2'), self.finish()], max_attempts=7)
        self.assert_scope(provider, 2)
        self.assert_scope(provider, 3, ['record_diagnosis','apply_edits','finish'],reason='gap_judgment_ready')
        self.assertEqual(self.harness.receipts()[3]['error_code'],'tool_not_available_in_request')
        # The refused duplicate did not consume a read round. Rewording the
        # accepted ID/prose keeps that exact counter; it cannot reset the cap.
        self.assertEqual(contexts[4][1].reads_since_diagnosis,1)
        self.assertEqual(contexts[5][1].reads_since_diagnosis,1)
        self.assert_scope(provider, 5)
        self.assertTrue(self.harness.receipts()[5]['ok'])
        context,workflow=contexts[6]
        self.assertEqual(workflow.reads_since_diagnosis,2)
        with self.assertRaisesRegex(AgentError,'gap_evidence_requires_judgment_update'):
            workflow.guard(self.read('G2'),context)
        self.assertEqual(report['workflow']['open_gap_ids'], ['G2'])
        self.assertEqual(report['progress'][4]['reasoning_progress'], 0)
        self.assertEqual(self.harness.transactions,0)
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(self.fixture.file.read_bytes(),b'int value = 1;\n')

    def test_transaction_pending_recovery_restores_reads_and_cannot_clear_latch(self):
        edit = {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': PATH,
            'expected_sha256': HASH, 'old_text': 'value = 1', 'new_text': 'value = 2',
            'reason': 'Observed local interface value'}]}
        report, provider, _ = self.run_native([
            {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': diagnosis()}, edit,
            {'action': 'record_diagnosis', 'diagnosis': self.discovery()}, self.read(), edit,
            {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': self.discovery()}, edit, self.finish()],
            transaction_failure=True, max_attempts=10)
        self.assertEqual(self.harness.transactions, 2)
        self.assertEqual(self.harness.receipts()[8]['error_code'], 'edit_correction_limit')
        self.assertEqual(self.harness.observations[8]['pending_recovery'], [PATH])
        for index in (4, 5, 6, 7, 8):
            tools, facts = self.harness.request(provider, index)
            self.assertIn('read_file', tools)
            self.assertNotEqual(facts['budget'].get('request_scope_reason'), 'gap_evidence')
        self.assertTrue(next(iter(report['workflow']['edit_failures'].values()))['transaction_rejection'])
        self.assertFalse(report['candidate']['modified_paths'])

    def test_changed_source_recovery_is_not_hidden_by_new_accepted_gap(self):
        changed = b'int value = 3;\n'
        old_edit = {'action': 'apply_edits', 'diagnosis': diagnosis(), 'edits': [{'kind': 'edit',
            'path': PATH, 'expected_sha256': HASH, 'old_text': 'value = 1', 'new_text': 'value = 2',
            'reason': 'Observed prior interface value'}]}
        def mutate(history):
            self.fixture.file.write_bytes(changed)
            return old_edit
        current = self.discovery()
        current['source_evidence'][0]['sha256'] = digest(changed)
        report, provider, _ = self.run_native([
            {'action': 'read_file', 'path': PATH}, mutate,
            {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': current}, self.read(), self.finish()], max_attempts=6)
        self.assertFalse(self.harness.receipts()[1]['ok'])
        self.assertTrue(self.harness.receipts()[2]['ok'])
        tools, facts = self.harness.request(provider, 4)
        self.assertIn('read_file', tools)
        self.assertNotEqual(facts['budget'].get('request_scope_reason'), 'gap_evidence')
        self.assertEqual(self.harness.observations[4]['pending_recovery'], [PATH])
        self.assertEqual(self.harness.transactions, 0)
        self.assertEqual(self.fixture.file.read_bytes(), changed)
        self.assertEqual(report['candidate']['verification_status'], 'unverified')

    def test_current_visible_schema_correction_keeps_original_three_tools(self):
        bad = diagnosis()
        bad['candidate_plan']['risks'] = []
        _, provider, _ = self.run_native([
            {'action': 'read_file', 'path': PATH}, {'action': 'record_diagnosis', 'diagnosis': bad},
            {'action': 'record_diagnosis', 'diagnosis': diagnosis()}, self.fixture.edit, self.finish()], max_attempts=5)
        tools, facts = self.harness.request(provider, 2)
        self.assertEqual(tools, ['record_diagnosis', 'apply_edits', 'finish'])
        self.assertEqual(facts['budget']['request_scope_reason'], 'diagnosis_schema_correction')
        self.assertEqual(self.harness.transactions, 1)

    def test_hidden_edit_refusal_does_not_invent_source_recovery_and_reopen_tools(self):
        report, provider, _ = self.run_native([
            {'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': self.discovery()}, self.fixture.edit,
            self.read(), {'action': 'record_diagnosis', 'diagnosis': self.resolved_candidate()},
            self.fixture.edit, self.finish()], max_attempts=7)
        self.assertEqual(self.harness.receipts()[2]['error_code'], 'tool_not_available_in_request')
        refusal = self.harness.receipts()[2]
        self.assertIs(refusal['source_recovery_required'], False)
        self.assertEqual(refusal['request_scope_reason'], 'gap_evidence')
        for required in ('exact', 'evidence', 'gap_id'):
            self.assertIn(required, refusal['suggested_next_action'])
        self.assertNotIn('apply_edits', refusal['suggested_next_action'])
        self.assertEqual(self.harness.observations[2]['pending_recovery'], [])
        self.assert_scope(provider, 3)
        self.assertEqual(self.harness.transactions, 1)
        self.assertEqual(report['workflow']['first_applied']['attempt'], 6)

    def test_unseen_original_keeps_its_actual_recovery_range_with_an_accepted_gap(self):
        source = b'int value = 1;\n' + b'x' * 10000 + b'int needed = 1;\n'
        self.fixture.file.write_bytes(source)
        version = digest(source)
        candidate = diagnosis()
        candidate['source_evidence'][0]['sha256'] = version
        candidate['candidate_plan']['changes'][0].update(sha256=version, old_text='int needed = 1;')
        edit = {'action': 'apply_edits', 'diagnosis': candidate, 'edits': [{'kind': 'edit', 'path': PATH,
            'expected_sha256': version, 'old_text': 'needed = 1', 'new_text': 'needed = 2',
            'reason': 'Local interface value requires current original text'}]}
        accepted = self.discovery()
        accepted['source_evidence'][0]['sha256'] = version
        report, provider, _ = self.run_native([
            {'action': 'read_file', 'path': PATH}, edit,
            {'action': 'record_diagnosis', 'diagnosis': accepted},
            {'action': 'read_file', 'path': PATH, 'offset': 10015, 'limit': 16},
            self.read(), self.finish()], max_attempts=6)
        self.assertFalse(self.harness.receipts()[1]['ok'])
        self.assertEqual(self.harness.observations[1]['pending_recovery'], [PATH])
        tools, facts = self.harness.request(provider, 3)
        self.assertIn('read_file', tools)
        self.assertNotEqual(facts['budget'].get('request_scope_reason'), 'gap_evidence')
        self.assertTrue(self.harness.receipts()[3]['ok'])
        self.assertEqual(self.harness.receipts()[3]['content'], 'int needed = 1;\n')
        self.assertEqual(self.harness.observations[4]['pending_recovery'], [PATH])
        self.assertEqual(self.harness.transactions, 0)
        self.assertFalse(report['candidate']['modified_paths'])


if __name__ == '__main__': unittest.main()
