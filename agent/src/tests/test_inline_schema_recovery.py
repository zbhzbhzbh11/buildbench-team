"""Native inline-schema retry integration; temporary ledgers, no HTTP or builds."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from src.budget import CaseBudget
from src.common import digest
from src.context_manager import ContextManager
from src.repair_workflow import RepairWorkflow
from src.source_tools import SourceTools
from src.tests import test_runtime as runtime_fixture


SCOPE = ['record_diagnosis', 'apply_edits', 'finish']
PATH = 'input/probe.txt'
SOURCE = b'before\n'
LOG = b'probe.txt:1: error: migration label before is obsolete; use after. Synthetic communication only, no build.\n'
FIXTURE = Path(__file__).parent / 'fixtures/inline-schema-rejection-actions.json'


class InlineSchemaRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.actions = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.file.unlink()
        self.fixture.file = self.fixture.root / 'work/repo' / PATH
        self.fixture.file.write_bytes(SOURCE)
        (self.fixture.root / 'input/initial-build.log').write_bytes(LOG)
        self.observations = []
        self.transaction_calls = 0

    def bad_inline(self):
        return deepcopy(self.actions[1][0])

    def legal_inline(self):
        action = self.bad_inline()
        action['diagnosis']['candidate_plan']['risks'] = 'Target build remains unverified; preserve all other source content.'
        return action

    def finish(self):
        return {'action': 'finish', 'message': 'Candidate status reported; target build remains unverified.'}

    def run_native(self, script, *, max_attempts=8, budget=None, native_chat=False, history_byte_limit=None, before_rebuild=None):
        original_rebuild = ContextManager.rebuild
        original_observe = RepairWorkflow.observe
        original_apply = SourceTools.apply_edits

        def observe(workflow, decision, receipt, novelty, attempt, counts, context):
            original_observe(workflow, decision, receipt, novelty, attempt, counts, context)
            self.observations.append({'action': decision['action'], 'attempt': attempt,
                'receipt': deepcopy(receipt), 'pending_recovery': sorted(workflow.pending_recovery),
                'edit_failures': deepcopy(workflow.edit_failures),
                'active_diagnosis': deepcopy(workflow.active_diagnosis),
                'plan': deepcopy(workflow.plan)})

        def apply(tools, edits):
            self.transaction_calls += 1
            return original_apply(tools, edits)

        def rebuild(c,level,b):
            if before_rebuild is not None:
                before_rebuild(c)
            return original_rebuild(c,2,{**b,'context_history_byte_limit':history_byte_limit} if history_byte_limit is not None else b)
        with patch.object(ContextManager, 'rebuild', rebuild), \
             patch.object(RepairWorkflow, 'observe', observe), \
             patch.object(SourceTools, 'apply_edits', apply), \
             patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('No network in offline regression')):
            report, provider, ledger = self.fixture.run_script(script, protocol_profile='deepseek',
                native_chat=native_chat, max_attempts=max_attempts, max_output=4096,
                case_budget_override=budget or CaseBudget(max_calls=max_attempts))
        self.assertEqual(ledger.summary()['attempts'], len(provider.bodies))
        self.assertEqual(report['target_validation'], 'not_run')
        return report, provider, ledger

    @staticmethod
    def request(provider, index):
        body = json.loads(provider.bodies[index])
        items = body['input'] if 'input' in body else body['messages'][1:]
        facts = json.loads(next(item['content'] for item in items if item.get('role') == 'user'))
        tools = [item.get('name') or item['function']['name'] for item in body['tools']]
        return tools, facts

    def receipts(self):
        audit = json.loads((self.fixture.output / 'history.json').read_text(encoding='utf-8'))
        calls = [item['call_id'] for item in audit if item.get('type') == 'function_call']
        outputs = [item for item in audit if item.get('type') == 'function_call_output']
        self.assertCountEqual(calls, [item['call_id'] for item in outputs])
        return [json.loads(item['output']) for item in outputs]

    def assert_correction_scope(self, provider, index):
        tools, facts = self.request(provider, index)
        self.assertEqual(tools, SCOPE)
        self.assertEqual(facts['budget']['allowed_tools'], tools)
        self.assertEqual(facts['initial']['available_tools'], tools)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], tools)
        self.assertEqual(facts['budget']['request_scope_reason'], 'diagnosis_schema_correction')
        correction = facts['repair_workflow']['schema_correction']
        self.assertEqual(correction['field'], 'diagnosis.candidate_plan.risks')
        self.assertEqual(correction['expected_type'], 'string')
        self.assertEqual(correction['constraints'], {'maxLength': 4000})
        self.assertFalse(correction['rejected_gaps_registered'])
        self.assertEqual(facts['repair_workflow']['gaps'], [])
        self.assertEqual(facts['sources'][PATH]['model_visible_ranges'], [[0, len(SOURCE)]])
        self.assertIn('before', json.dumps(facts['sources'][PATH]))
        return facts

    def test_bad_inline_schema_never_accepts_diagnosis_mutates_or_adds_recovery(self):
        report, _, _ = self.run_native([self.actions[0], self.bad_inline(), self.finish()], max_attempts=6)
        refused = self.receipts()[2]
        self.assertFalse(refused['ok'])
        self.assertEqual(refused['error_code'], 'invalid_tool_parameters')
        self.assertEqual(refused['field'], 'diagnosis.candidate_plan.risks')
        self.assertEqual(refused['schema_correction']['expected_type'], 'string')
        self.assertFalse(refused['schema_correction']['rejected_gaps_registered'])
        self.assertEqual(self.transaction_calls, 0)
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertIsNone(report['workflow']['first_effective_diagnosis'])
        self.assertIsNone(report['workflow']['first_candidate_plan'])
        observation = next(item for item in self.observations if item['action'] == 'apply_edits')
        self.assertIsNone(observation['active_diagnosis'])
        self.assertIsNone(observation['plan'])
        self.assertEqual(observation['pending_recovery'], [])

    def test_next_real_wire_and_context_have_three_tools_and_bad_reads_do_not_execute(self):
        report, provider, _ = self.run_native([
            self.actions[0], self.bad_inline(), self.actions[2], self.finish()], max_attempts=6)
        self.assert_correction_scope(provider, 2)
        for receipt in self.receipts()[3:5]:
            self.assertFalse(receipt['ok'])
            self.assertIn(receipt['error_code'], ('schema_retry_requires_diagnosis', 'tool_not_available_in_request'))
        self.assertEqual(report['progress'][2]['new_source_chars'], 0)
        self.assertEqual(report['progress'][2]['new_log_lines'], 0)
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(self.transaction_calls, 0)

    def test_record_correction_then_edit_and_independent_finish_succeeds(self):
        valid = self.legal_inline()
        report, provider, _ = self.run_native([self.actions[0], self.bad_inline(),
            {'action': 'record_diagnosis', 'diagnosis': valid['diagnosis']},
            {'action': 'apply_edits', 'edits': valid['edits']}, self.finish()], max_attempts=7)
        self.assert_correction_scope(provider, 2)
        self.assertTrue(all(item['ok'] for item in self.receipts()[3:]))
        self.assertEqual(self.fixture.file.read_bytes(), b'after\n')
        self.assertEqual(self.transaction_calls, 1)
        self.assertEqual(report['workflow']['first_applied']['attempt'], 4)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(report['candidate']['verification_status'], 'unverified')
        self.assertEqual(self.observations[-1]['pending_recovery'], [])

    def test_legal_inline_retry_succeeds_without_an_extra_read(self):
        report, provider, _ = self.run_native([
            self.actions[0], self.bad_inline(), self.legal_inline(), self.finish()], max_attempts=6)
        self.assert_correction_scope(provider, 2)
        self.assertTrue(self.receipts()[3]['ok'])
        self.assertEqual(self.fixture.file.read_bytes(), b'after\n')
        self.assertEqual(self.transaction_calls, 1)
        self.assertEqual(report['workflow']['first_applied']['attempt'], 3)
        self.assertEqual(report['termination']['kind'], 'model_finished')

    def assert_prior_recovery_preserved(self, kind):
        first = self.legal_inline()
        if kind == 'stale':
            first['edits'][0]['expected_sha256'] = '0' * 64
        elif kind == 'mismatch':
            first['edits'][0]['old_text'] = 'not-present-in-current-source'
        subsequent = deepcopy(first)
        subsequent['diagnosis']['candidate_plan']['risks'] = ['Still invalid type']
        publish = SourceTools._publish

        def interrupted(tools, directory, entry, side):
            if kind == 'transaction' and side == 'after':
                raise OSError('Synthetic publication interruption')
            return publish(tools, directory, entry, side)

        with patch.object(SourceTools, '_publish', interrupted):
            _, provider, _ = self.run_native([
                self.actions[0], first, subsequent, self.finish()], max_attempts=7)
        before, after = [item for item in self.observations if item['action'] == 'apply_edits']
        self.assertFalse(before['receipt']['ok'])
        self.assertEqual(after['receipt']['field'], 'diagnosis.candidate_plan.risks')
        self.assertEqual(before['pending_recovery'], [PATH])
        self.assertEqual(after['pending_recovery'], before['pending_recovery'])
        self.assertEqual(set(after['edit_failures']), set(before['edit_failures']))
        old_state = next(iter(before['edit_failures'].values()))
        new_state = next(iter(after['edit_failures'].values()))
        self.assertGreaterEqual(new_state['attempts'], old_state['attempts'])
        self.assertGreaterEqual(new_state['submissions'], old_state['submissions'])
        self.assertLessEqual(new_state['remaining_corrections'], old_state['remaining_corrections'])
        self.assertNotEqual(self.request(provider, 2)[0], SCOPE)
        self.assertIn('read_file', self.request(provider, 2)[0])
        if kind == 'transaction':
            self.assertEqual(before['receipt']['error_code'], 'edit_transaction_failed')
            self.assertTrue(old_state['transaction_rejection'])
            self.assertEqual(new_state['transaction_rejection'], old_state['transaction_rejection'])
            self.assertFalse(new_state['previous_rejection_removed'])
            journals = list((self.fixture.output / 'source-state').rglob('journal.json'))
            self.assertTrue(journals)
            self.assertTrue(all(json.loads(p.read_text(encoding='utf-8'))['status'] == 'rolled_back' for p in journals))
            self.assertEqual(self.transaction_calls, 1)
        else:
            self.assertEqual(self.transaction_calls, 0)
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)

    def test_transaction_latch_and_counter_survive_later_schema_refusal(self):
        self.assert_prior_recovery_preserved('transaction')

    def test_stale_hash_recovery_survives_later_schema_refusal(self):
        self.assert_prior_recovery_preserved('stale')

    def test_exact_match_recovery_survives_later_schema_refusal(self):
        self.assert_prior_recovery_preserved('mismatch')

    def test_omitted_observed_range_keeps_necessary_source_read_available(self):
        source = SOURCE + b'/* filler */\n' * 800
        self.fixture.file.write_bytes(source)
        action = self.bad_inline()
        action['edits'][0]['expected_sha256'] = digest(source)
        action['diagnosis']['source_evidence'][0].update(sha256=digest(source), end_offset=8192)
        action['diagnosis']['candidate_plan']['changes'][0]['sha256'] = digest(source)
        read = {'action': 'read_file', 'path': PATH, 'offset': 0, 'limit': 8192}
        losses=[]
        def missing_body(context):
            if not losses and PATH in context.sources:
                losses.append(runtime_fixture.evict_model_original(context,PATH,0,8192))
        # Evict actual cached/model-history body bytes; a byte ceiling alone
        # must not remove a protected first source observation.
        report, provider, _ = self.run_native([read, action, read, self.finish()], max_attempts=6,history_byte_limit=5000,before_rebuild=missing_body)
        runtime_fixture.save_body_loss_evidence(self._testMethodName,provider,report,losses)
        self.assertEqual(len(losses),1)
        self.assertEqual(losses[0]['before']['observed_ranges'],[[0,8192]])
        self.assertEqual(losses[0]['after']['sha256'],digest(source))
        tools, facts = self.request(provider, 2)
        self.assertEqual(facts['sources'][PATH]['fragments'],[])
        self.assertEqual(facts['sources'][PATH]['observed_ranges'],[[0,8192]])
        self.assertIn('read_file', tools)
        self.assertNotEqual(facts['sources'][PATH]['model_visible_ranges'], [[0, 8192]])
        self.assertFalse(any(a<=0 and b>=8192 for a,b in facts['sources'][PATH]['model_visible_ranges']))
        self.assertNotIn(source[:8192].decode(),json.dumps(provider.histories[2]))
        self.assertTrue(self.receipts()[2]['ok'])
        self.assertEqual(self.receipts()[2]['content'],source[:8192].decode())
        self.assertEqual(self.receipts()[2]['sha256'],digest(source))
        self.assertEqual(self.receipts()[2]['offset'],0)
        self.assertEqual(report['progress'][2]['new_source_chars'],0)
        self.assertEqual(report['workflow']['rehydration_reads'], 1)
        self.assertEqual(self.transaction_calls, 0)
        self.assertEqual(self.fixture.file.read_bytes(), source)

    def test_changed_version_keeps_current_source_read_available(self):
        changed = b'before7\n'

        def reject_after_external_change(history):
            self.fixture.file.write_bytes(changed)
            return self.bad_inline()

        report, provider, _ = self.run_native([self.actions[0], reject_after_external_change,
            {'action': 'read_file', 'path': PATH}, self.finish()], max_attempts=6)
        self.assertIn('read_file', self.request(provider, 2)[0])
        self.assertTrue(self.receipts()[3]['ok'])
        self.assertEqual(report['source_versions'][PATH], digest(changed))
        self.assertGreater(report['progress'][2]['new_source_chars'], 0)
        self.assertEqual(self.transaction_calls, 0)

    def test_last_call_defers_inline_schema_and_exposes_only_finish(self):
        report, provider, _ = self.run_native([
            self.actions[0], self.bad_inline(), self.finish()], max_attempts=3)
        tools, facts = self.request(provider, 2)
        self.assertEqual(tools, ['finish'])
        self.assertEqual(facts['budget']['allowed_tools'], tools)
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], tools)
        self.assertEqual(facts['budget']['finalize_reason'], 'last_call')
        self.assertTrue(facts['repair_workflow']['schema_correction']['deferred_until_resumed'])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(self.transaction_calls, 0)

    def test_actual_usage_token_pressure_defers_schema_with_calls_still_available(self):
        envelope = runtime_fixture.RuntimeTests.native_envelope('responses', 2, self.bad_inline(), '')
        envelope['usage'] = {'input_tokens': 60000, 'output_tokens': 20}
        report, provider, _ = self.run_native([
            self.actions[0], {'raw_envelope': envelope}, self.finish()], max_attempts=8)
        tools, facts = self.request(provider, 2)
        self.assertEqual(tools, ['finish'])
        self.assertEqual(facts['budget']['allowed_tools'], tools)
        self.assertEqual(facts['budget']['finalize_reason'], 'token_capacity')
        self.assertGreater(facts['budget']['remaining_calls'], 1)
        self.assertTrue(facts['repair_workflow']['schema_correction']['deferred_until_resumed'])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(self.transaction_calls, 0)

    def test_original_six_batches_reveal_scope_without_making_bad_reads_succeed(self):
        report, provider, ledger = self.run_native(deepcopy(self.actions), max_attempts=6)
        for index in (2, 3, 4):
            self.assert_correction_scope(provider, index)
        self.assertTrue(all(not item['ok'] for item in self.receipts()[3:-1]))
        self.assertTrue(all(item['new_source_chars'] == item['new_log_lines'] == 0 for item in report['progress'][2:5]))
        self.assertEqual(self.request(provider, 5)[0], ['finish'])
        self.assertEqual(ledger.summary()['attempts'], 6)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(self.transaction_calls, 0)


if __name__ == '__main__':
    unittest.main()
