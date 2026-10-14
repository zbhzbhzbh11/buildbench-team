"""Replay native semantic refusals through level-2 requests without HTTP/builds."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from src.budget import CaseBudget
from src.common import digest
from src.source_tools import SourceTools
from src.tests import test_inline_schema_recovery as schema_helpers


FIXTURE = Path(__file__).parent / 'fixtures/semantic-diagnosis-rejection-actions.json'
PATH = 'input/probe.txt'
SOURCE = b'before\n'
SCOPE = ['record_diagnosis', 'apply_edits', 'finish']


class SemanticDiagnosisRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.native = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.harness = schema_helpers.InlineSchemaRecoveryTests(methodName='runTest')
        self.harness.setUp()
        self.addCleanup(self.harness.doCleanups)

    def action(self, batch, index=0):
        call = [item for item in self.native[batch]['raw_envelope']['output']
                if item['type'] == 'function_call'][index]
        return {'action': call['name'], **json.loads(call['arguments'])}

    def read(self):
        return [self.action(0, 0), self.action(0, 1)]

    def valid_inline(self):
        edit = self.action(2)
        edit['diagnosis'] = self.action(1)['diagnosis']
        return edit

    def finish(self):
        return {'action': 'finish', 'message': 'Candidate state reported; target remains unverified.'}

    def run_native(self, script, **options):
        return self.harness.run_native(script, **options)

    def request(self, provider, index):
        return self.harness.request(provider, index)

    def receipts(self):
        return self.harness.receipts()

    def edit_observations(self):
        return [item for item in self.harness.observations if item['action'] == 'apply_edits']

    def assert_correction_scope(self, provider, index, field='diagnosis.next_action'):
        tools, facts = self.request(provider, index)
        self.assertEqual(tools, SCOPE)
        self.assertEqual(facts['budget']['allowed_tools'], SCOPE)
        self.assertEqual(facts['initial']['available_tools'], SCOPE)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], SCOPE)
        self.assertEqual(facts['budget']['request_scope_reason'], 'diagnosis_schema_correction')
        self.assertEqual(facts['repair_workflow']['schema_correction']['field'], field)
        self.assertFalse(facts['repair_workflow']['schema_correction']['rejected_gaps_registered'])
        self.assertEqual(facts['sources'][PATH]['model_visible_ranges'], [[0, 7]])
        self.assertEqual(facts['repair_workflow']['gaps'], [])
        return facts

    def test_saved_semantic_refusal_never_commits_diagnosis_source_or_recovery(self):
        report, _, _ = self.run_native([self.native[0], self.native[1], self.native[2],
                                      self.finish()], max_attempts=6)
        refused = self.receipts()[3]
        self.assertFalse(refused['ok'])
        self.assertEqual(refused['error_code'], 'inline_edit_requires_candidate_decision')
        self.assertEqual(refused['field'], 'diagnosis.next_action')
        self.assertEqual(refused.get('allowed_values'), ['candidate'])
        self.assertEqual(refused['schema_correction'].get('allowed_values'), ['candidate'])
        self.assertEqual(self.harness.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(self.harness.transaction_calls, 0)
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(len(report['diagnosis']), 2)  # Initial placeholder and accepted candidate only.
        observation = self.edit_observations()[0]
        self.assertEqual(observation['pending_recovery'], [])
        state = next(iter(observation['edit_failures'].values()))
        self.assertEqual(state['attempts'], 1)
        self.assertEqual(state['submissions'], 1)

    def test_semantic_refusal_without_prior_plan_narrows_actual_wire_and_blocks_duplicate_read(self):
        report, provider, _ = self.run_native([self.read(), self.native[2], self.native[3],
                                             self.finish()], max_attempts=6)
        self.assert_correction_scope(provider, 2)
        self.assertTrue(all(not item['ok'] for item in self.receipts()[3:5]))
        self.assertEqual(report['progress'][2]['new_source_chars'], 0)
        self.assertEqual(report['progress'][2]['new_log_lines'], 0)
        self.assertEqual(self.harness.fixture.file.read_bytes(), SOURCE)

    def test_legal_inline_correction_edits_and_finishes_independently(self):
        report, provider, _ = self.run_native([self.read(), self.native[2], self.valid_inline(),
                                             self.finish()], max_attempts=6)
        self.assert_correction_scope(provider, 2)
        self.assertTrue(self.receipts()[3]['ok'])
        self.assertEqual(self.harness.fixture.file.read_bytes(), b'after\n')
        self.assertEqual(self.harness.transaction_calls, 1)
        self.assertEqual(report['workflow']['first_applied']['attempt'], 3)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(report['candidate']['verification_status'], 'unverified')
        last = json.loads(provider.bodies[-1])
        self.assertNotIn('apply_edits', [x.get('name') for x in last['input']])
        self.assertTrue(self.receipts()[-1]['finished'])
        journals = list((self.harness.fixture.output / 'source-state').rglob('journal.json'))
        self.assertEqual(len(journals), 1)
        self.assertEqual(json.loads(journals[0].read_text(encoding='utf-8'))['status'], 'committed')

    def test_record_correction_then_edit_finishes(self):
        report, provider, _ = self.run_native([self.read(), self.native[2], self.action(1),
            {'action': 'apply_edits', 'edits': self.valid_inline()['edits']}, self.finish()], max_attempts=7)
        self.assert_correction_scope(provider, 2)
        self.assertEqual(self.harness.fixture.file.read_bytes(), b'after\n')
        self.assertEqual(self.harness.transaction_calls, 1)
        self.assertTrue(all(item['ok'] for item in self.receipts()[3:]))
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def test_candidate_plan_mismatch_is_semantic_not_source_recovery(self):
        action = self.valid_inline()
        action['diagnosis']['candidate_plan']['changes'][0]['path'] = 'input/unrelated.txt'
        action['diagnosis']['candidate_plan']['changes'][0]['kind'] = 'create'
        for key in ('old_text', 'sha256'):
            action['diagnosis']['candidate_plan']['changes'][0].pop(key)
        _, provider, _ = self.run_native([self.read(), action, self.finish()], max_attempts=6)
        self.assertEqual(self.receipts()[2]['error_code'], 'edit_does_not_match_candidate_plan')
        self.assertEqual(self.edit_observations()[0]['pending_recovery'], [])
        self.assert_correction_scope(provider, 2, 'diagnosis.candidate_plan.changes')
        self.assertEqual(self.harness.transaction_calls, 0)

    def test_missing_candidate_plan_is_semantic_not_source_recovery(self):
        action = self.valid_inline()
        action['diagnosis'].pop('candidate_plan')
        _, provider, _ = self.run_native([self.read(), action, self.finish()], max_attempts=6)
        self.assertEqual(self.receipts()[2]['error_code'], 'candidate_plan_required')
        self.assertEqual(self.edit_observations()[0]['pending_recovery'], [])
        self.assert_correction_scope(provider, 2, 'diagnosis.candidate_plan')

    def assert_prior_recovery(self, kind):
        first = self.valid_inline()
        if kind == 'stale':
            first['edits'][0]['expected_sha256'] = '0' * 64
        elif kind == 'mismatch':
            first['edits'][0]['old_text'] = 'absent from actual source'
        publish = SourceTools._publish

        def interrupted(tools, directory, entry, side):
            if kind == 'transaction' and side == 'after':
                raise OSError('Synthetic publication interruption')
            return publish(tools, directory, entry, side)

        subsequent = self.action(2)
        with patch.object(SourceTools, '_publish', interrupted):
            _, provider, _ = self.run_native([self.read(), first, subsequent,
                                              self.action(1), self.finish()], max_attempts=8)
        before, after = self.edit_observations()
        self.assertEqual(before['pending_recovery'], [PATH])
        self.assertEqual(after['pending_recovery'], before['pending_recovery'])
        self.assertEqual(after['receipt']['error_code'], 'inline_edit_requires_candidate_decision')
        key, old_state = next(iter(before['edit_failures'].items()))
        new_state = after['edit_failures'][key]
        self.assertGreaterEqual(new_state['attempts'], old_state['attempts'])
        self.assertGreaterEqual(new_state['submissions'], old_state['submissions'])
        self.assertLessEqual(new_state['remaining_corrections'], old_state['remaining_corrections'])
        self.assertEqual(sum(s['submissions'] for s in after['edit_failures'].values()), 2)
        self.assertIn('read_file', self.request(provider, 3)[0])
        self.assertIn('read_file', self.request(provider, 4)[0])  # New diagnosis cannot clear recovery.
        self.assertEqual(self.harness.observations[-2]['pending_recovery'], [PATH])
        if kind == 'transaction':
            self.assertEqual(before['receipt']['error_code'], 'edit_transaction_failed')
            self.assertEqual(new_state['transaction_rejection'], old_state['transaction_rejection'])
            self.assertFalse(new_state['previous_rejection_removed'])
        self.assertEqual(self.harness.fixture.file.read_bytes(), SOURCE)

    def test_transaction_latch_survives_semantic_refusal_and_new_diagnosis(self):
        self.assert_prior_recovery('transaction')

    def test_stale_hash_recovery_survives_semantic_refusal_and_new_diagnosis(self):
        self.assert_prior_recovery('stale')

    def test_original_mismatch_recovery_survives_semantic_refusal_and_new_diagnosis(self):
        self.assert_prior_recovery('mismatch')

    def test_candidate_original_invisible_remains_real_source_recovery(self):
        # The real failure names line1. Its protected causal window must not be
        # mistaken for an omitted edit original. Place this observed original
        # beyond that window so the missing-original guard is actually exercised.
        prefix = b'/* unrelated prefix */\n' * 200
        source = prefix + SOURCE + b'\n' + b'/* filler */\n' * 800
        self.assertGreater(len(prefix),2048)
        self.assertLess(len(prefix)+len(SOURCE),8192)
        self.harness.fixture.file.write_bytes(source)
        action = self.valid_inline()
        action['edits'][0]['expected_sha256'] = digest(source)
        action['diagnosis']['source_evidence'][0].update(sha256=digest(source), end_offset=8192)
        action['diagnosis']['candidate_plan']['changes'][0]['sha256'] = digest(source)
        read = {'action': 'read_file', 'path': PATH, 'offset': 0, 'limit': 8192}
        losses=[]
        def missing_body(context):
            if not losses and PATH in context.sources:
                losses.append(schema_helpers.runtime_fixture.evict_model_original(context,PATH,0,8192))
        # Establish genuine private body loss; metadata and initial raw receipt
        # cannot supply source text absent from the actual serialized request.
        report, provider, _ = self.run_native([read, action, read, self.finish()], max_attempts=6,history_byte_limit=5000,before_rebuild=missing_body)
        schema_helpers.runtime_fixture.save_body_loss_evidence(self._testMethodName,provider,report,losses)
        self.assertEqual(len(losses),1)
        self.assertEqual(losses[0]['before']['observed_ranges'],[[0,8192]])
        self.assertEqual(losses[0]['after']['sha256'],digest(source))
        _,facts = self.request(provider,1)
        self.assertEqual(facts['sources'][PATH]['sha256'],digest(source))
        self.assertFalse(any(a<=0 and b>=8192 for a,b in facts['sources'][PATH]['model_visible_ranges']))
        self.assertNotIn('before',json.dumps(facts['sources'][PATH]['fragments']))
        refused = self.edit_observations()[0]['receipt']
        self.assertFalse(refused['ok'])
        self.assertIsNot(refused.get('source_recovery_required'),False)
        self.assertEqual(self.edit_observations()[0]['pending_recovery'], [PATH])
        self.assertIn('read_file', self.request(provider, 2)[0])
        self.assertTrue(self.receipts()[2]['ok'])
        self.assertEqual(self.receipts()[2]['content'],source[:8192].decode())
        self.assertEqual(self.receipts()[2]['sha256'],digest(source))
        self.assertEqual(self.receipts()[2]['offset'],0)
        self.assertEqual(report['progress'][2]['new_source_chars'],0)
        self.assertEqual(report['workflow']['rehydration_reads'],1)
        self.assertTrue(self.receipts()[3]['finished'])
        self.assertEqual(self.harness.transaction_calls, 0)
        self.assertEqual(self.harness.fixture.file.read_bytes(), source)

    def test_last_request_finish_only_overrides_semantic_correction(self):
        report, provider, _ = self.run_native([self.read(), self.native[2], self.finish()], max_attempts=3)
        tools, facts = self.request(provider, 2)
        self.assertEqual(tools, ['finish'])
        self.assertEqual(facts['budget']['finalize_reason'], 'last_call')
        self.assertIn('schema_correction', facts['repair_workflow'])
        self.assertTrue(facts['repair_workflow']['schema_correction']['deferred_until_resumed'])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(self.harness.transaction_calls, 0)

    def test_token_pressure_finish_only_overrides_semantic_correction(self):
        bad = deepcopy(self.native[2])
        bad['raw_envelope']['usage'] = {'input_tokens': 60000, 'output_tokens': 20}
        report, provider, _ = self.run_native([self.read(), bad, self.finish()], max_attempts=8)
        tools, facts = self.request(provider, 2)
        self.assertEqual(tools, ['finish'])
        self.assertEqual(facts['budget']['finalize_reason'], 'token_capacity')
        self.assertGreater(facts['budget']['remaining_calls'], 1)
        self.assertIn('schema_correction', facts['repair_workflow'])
        self.assertTrue(facts['repair_workflow']['schema_correction']['deferred_until_resumed'])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(self.harness.transaction_calls, 0)

    def test_six_saved_batches_validate_scope_without_making_old_reads_succeed(self):
        report, provider, ledger = self.run_native(deepcopy(self.native), max_attempts=6)
        self.assert_correction_scope(provider, 3)
        self.assertTrue(all(not item['ok'] for item in self.receipts()[4:6]))
        self.assertEqual(self.request(provider, 5)[0], ['finish'])
        self.assertEqual(ledger.summary()['attempts'], 6)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(self.harness.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(self.harness.transaction_calls, 0)

    def test_record_correction_edit_finish_fit_with_saved_real_usage(self):
        # Original requests 1..3 charged 7556, 9172 and 8969 tokens. Preserve
        # the complete saved usage pressure; later actions are corrected test
        # actions with the same historical token charges, not paid replays.
        counts = [(7454, 102), (8536, 636), (8530, 439),
                  (8639, 85), (5385, 628), (5154, 438)]
        script = deepcopy(self.native[:3])
        from src.tests import test_runtime
        for index, action in enumerate([self.action(1),
                {'action': 'apply_edits', 'edits': self.valid_inline()['edits']},
                self.finish()], start=3):
            script.append({'raw_envelope': test_runtime.RuntimeTests.native_envelope(
                'responses', index + 100, action, 'Only the declared native action is authoritative.')})
        for step, (prompt, completion) in zip(script, counts):
            step['raw_envelope']['usage'] = {'input_tokens': prompt, 'output_tokens': completion}
        report, provider, _ = self.run_native(script, max_attempts=6)
        self.assert_correction_scope(provider, 3)
        self.assertEqual(self.request(provider, 4)[0], SCOPE)
        self.assertEqual(self.request(provider, 5)[0], ['finish'])
        self.assertEqual(self.harness.fixture.file.read_bytes(), b'after\n')
        self.assertEqual(self.harness.transaction_calls, 1)
        self.assertEqual(report['case_budget']['known_actual_tokens'], 46026)
        self.assertEqual(report['termination']['kind'], 'model_finished')


if __name__ == '__main__':
    unittest.main()
