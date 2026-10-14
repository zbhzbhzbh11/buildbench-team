"""Portable native source-citation correction; temporary ledgers, no HTTP/builds."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from src.common import AgentError, digest
from src.context_manager import ContextManager
from src.repair_workflow import RepairWorkflow
from src.source_tools import SourceTools
from src.tests import test_runtime as runtime_fixture


PATH = 'input/module/selection.c'
SOURCE = b'int value = 1;\n'
HASH = digest(SOURCE)
SCOPE = ['record_diagnosis', 'apply_edits', 'finish']


def judgment(*, wrong_path=False, next_action='candidate'):
    citations = [{'path': PATH, 'sha256': HASH, 'offset': 0, 'end_offset': 4},
        {'path': PATH, 'sha256': HASH, 'offset': 4, 'end_offset': len(SOURCE)},
        {'path': 'input/module/module/selection.c' if wrong_path else PATH,
            'sha256': HASH, 'offset': 0, 'end_offset': len(SOURCE)}]
    data = {'stage': 'compile', 'log_lines': [1],
        'hypothesis': 'The observed declaration selects the obsolete interface.',
        'supporting_evidence': ['Log line 1 reports the unsupported declaration.'],
        'opposing_evidence': [], 'missing_information': ['Independent target verification.'],
        'next_step': 'Use a current source citation and a justified local change.',
        'source_evidence': citations, 'hypothesis_status': 'supported',
        'next_action': next_action, 'gaps': []}
    if next_action == 'candidate':
        data['candidate_plan'] = {'changes': [{'path': PATH, 'sha256': HASH,
            'old_text': 'value = 1', 'mechanism': 'The observed value selects the obsolete interface.'}],
            'behavior_change': 'Select the supported interface.',
            'expected_effect': 'Avoid the reported declaration mismatch.',
            'risks': 'Preserve the declaration and all other source; build unverified.',
            'unresolved': ['Independent target verification.']}
    if next_action == 'fill_gap':
        data['gaps'] = [{'id': 'CHECK_DECLARATION', 'question': 'Does the caller use this declaration?',
            'target': {'tool': 'read_file', 'path': PATH, 'offset': 0, 'limit': len(SOURCE)},
            'expected_discriminator': 'The current caller identifies the selected interface.', 'status': 'open'}]
    return data


def inline(*, wrong_path=False):
    return {'action': 'apply_edits', 'diagnosis': judgment(wrong_path=wrong_path),
        'edits': [{'kind': 'edit', 'path': PATH, 'expected_sha256': HASH,
            'old_text': 'value = 1', 'new_text': 'value = 2', 'reason': 'Use the observed supported value.'}]}


class DiagnosisSourceCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runtime_fixture.RuntimeTests('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.file.unlink()
        self.fixture.file = self.fixture.root / 'work/repo' / PATH
        self.fixture.file.parent.mkdir(parents=True)
        self.fixture.file.write_bytes(SOURCE)
        (self.fixture.root / 'input/initial-build.log').write_text(
            'module/selection.c:1: error: unsupported declaration value\n', encoding='utf-8')
        self.observations = []
        self.transactions = 0

    def run_native(self, script, *, native_chat=False, max_attempts=8, byte_limit=None, before_rebuild=None):
        rebuild, observe, apply = ContextManager.rebuild, RepairWorkflow.observe, SourceTools.apply_edits

        def level2(context, level, budget):
            if before_rebuild is not None:
                before_rebuild(context)
            if byte_limit is not None:
                limit = byte_limit(context) if callable(byte_limit) else byte_limit
                budget = {**budget, 'context_history_byte_limit': limit}
            return rebuild(context, 2, budget)

        def watched_observe(workflow, decision, receipt, novelty, attempt, budget, context):
            observe(workflow, decision, receipt, novelty, attempt, budget, context)
            self.observations.append({'action': decision['action'], 'receipt': deepcopy(receipt),
                'pending_recovery': sorted(workflow.pending_recovery),
                'edit_failures': deepcopy(workflow.edit_failures), 'gaps': deepcopy(workflow.gaps),
                'active_diagnosis': workflow.active_diagnosis, 'plan': deepcopy(workflow.plan)})

        def watched_apply(tools, edits):
            self.transactions += 1
            return apply(tools, edits)

        with patch.object(ContextManager, 'rebuild', level2), \
             patch.object(RepairWorkflow, 'observe', watched_observe), \
             patch.object(SourceTools, 'apply_edits', watched_apply), \
             patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('No network in regression')):
            report, provider, ledger = self.fixture.run_script(script, protocol_profile='deepseek',
                native_chat=native_chat, max_attempts=max_attempts, max_output=4096)
        self.assertEqual(report['target_validation'], 'not_run')
        self.assertEqual(ledger.summary()['attempts'], len(provider.bodies))
        return report, provider, ledger

    def receipts(self):
        history = json.loads((self.fixture.output / 'history.json').read_text(encoding='utf-8'))
        calls, outputs, result = [], [], []
        for item in history:
            if item.get('type') == 'function_call':
                calls.append(item['call_id'])
            elif item.get('type') == 'function_call_output':
                outputs.append(item['call_id'])
                result.append(json.loads(item['output']))
            for call in item.get('tool_calls', []):
                calls.append(call['id'])
            if item.get('role') == 'tool':
                outputs.append(item['tool_call_id'])
                result.append(json.loads(item['content']))
        self.assertCountEqual(calls, outputs)
        self.assertEqual(len(outputs), len(set(outputs)))
        return result

    @staticmethod
    def request(provider, index):
        body = json.loads(provider.bodies[index])
        history = body.get('input', body.get('messages', [])[1:])
        facts = json.loads(next(x['content'] for x in history if x.get('role') == 'user'))
        tools = [x.get('name') or x['function']['name'] for x in body['tools']]
        return tools, facts

    def assert_path_correction(self, receipt):
        self.assertFalse(receipt['ok'])
        self.assertEqual(receipt['field'], 'diagnosis.source_evidence[2].path')
        self.assertEqual(receipt['error_code'], 'source_reference_not_current_model_visible')
        self.assertFalse(receipt['source_recovery_required'])
        candidates = receipt['source_reference_candidates']
        self.assertEqual(candidates, [{'path': PATH, 'sha256': HASH,
            'model_visible_ranges': [[0, len(SOURCE)]]}])
        self.assertNotIn('corrected_arguments', receipt)
        self.assertNotIn('input/module/module/selection.c', json.dumps(receipt))

    def assert_no_rejected_state(self, observation):
        self.assertEqual(observation['pending_recovery'], [])
        self.assertEqual(observation['gaps'], [])
        self.assertIsNone(observation['active_diagnosis'])
        self.assertIsNone(observation['plan'])

    def test_wrong_third_path_has_bounded_current_correction_without_registering_gap(self):
        for native_chat in (False, True):
            with self.subTest(native_chat=native_chat):
                if native_chat:
                    self.setUp()
                report, provider, _ = self.run_native([{'action': 'read_file', 'path': PATH},
                    {'action': 'record_diagnosis', 'diagnosis': judgment(wrong_path=True, next_action='fill_gap')},
                    {'action': 'finish', 'message': 'Rejected citation; no candidate, target unverified.'}],
                    native_chat=native_chat)
                self.assert_path_correction(self.receipts()[1])
                self.assert_no_rejected_state(self.observations[1])
                tools, facts = self.request(provider, 2)
                self.assertEqual(tools, SCOPE)
                self.assertEqual(facts['budget']['allowed_tools'], SCOPE)
                self.assertEqual(facts['repair_workflow']['expected_next_actions'], SCOPE)
                self.assertEqual(len(report['diagnosis']), 1)
                self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
                self.assertEqual(self.transactions, 0)

    def test_legal_inline_correction_edits_then_finishes_independently(self):
        report, provider, _ = self.run_native([{'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': judgment(wrong_path=True)},
            inline(), {'action': 'finish', 'message': 'Applied candidate; target unverified.'}])
        self.assert_path_correction(self.receipts()[1])
        self.assert_no_rejected_state(self.observations[1])
        self.assertEqual(self.request(provider, 2)[0], SCOPE)
        self.assertTrue(self.receipts()[2]['ok'])
        self.assertTrue(self.receipts()[3]['finished'])
        self.assertEqual(self.transactions, 1)
        self.assertEqual(self.fixture.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(report['candidate']['modified_paths'], [PATH])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        journals = list((self.fixture.output / 'source-state').rglob('journal.json'))
        self.assertEqual(len(journals), 1)
        self.assertEqual(json.loads(journals[0].read_text())['status'], 'committed')

    def test_wrong_inline_citation_never_starts_transaction_or_source_recovery(self):
        report, _, _ = self.run_native([{'action': 'read_file', 'path': PATH}, inline(wrong_path=True),
            {'action': 'finish', 'message': 'Rejected citation; target unverified.'}])
        self.assert_path_correction(self.receipts()[1])
        self.assert_no_rejected_state(self.observations[1])
        self.assertEqual(self.transactions, 0)
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(len(report['diagnosis']), 1)

    def test_corrected_source_does_not_supply_a_missing_candidate_plan(self):
        no_plan = judgment()
        no_plan.pop('candidate_plan')
        report, _, _ = self.run_native([{'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': judgment(wrong_path=True)},
            {'action': 'record_diagnosis', 'diagnosis': no_plan},
            {'action': 'finish', 'message': 'Missing candidate plan; target unverified.'}])
        self.assert_path_correction(self.receipts()[1])
        self.assertEqual(self.receipts()[2]['error_code'], 'candidate_plan_required')
        self.assertEqual(self.receipts()[2]['field'], 'diagnosis.candidate_plan')
        self.assertEqual(len(report['diagnosis']), 1)
        self.assertEqual(self.transactions, 0)
        self.assertEqual(report['workflow']['pending_recovery'], [])

    def test_unobserved_same_hash_path_is_not_offered_as_a_correction(self):
        unseen = self.fixture.file.parent / 'unseen.c'
        unseen.write_bytes(SOURCE)
        report, _, _ = self.run_native([{'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': judgment(wrong_path=True)},
            {'action': 'finish', 'message': 'Rejected citation; target unverified.'}])
        self.assert_path_correction(self.receipts()[1])
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(self.transactions, 0)

    def test_changed_hash_reports_exact_version_field_and_keeps_current_source_read(self):
        changed = b'int value = 3;\n'

        def change_then_reject(history):
            self.fixture.file.write_bytes(changed)
            return {'action': 'record_diagnosis', 'diagnosis': judgment()}

        report, provider, _ = self.run_native([{'action': 'read_file', 'path': PATH},
            change_then_reject, {'action': 'read_file', 'path': PATH},
            {'action': 'finish', 'message': 'Current source refreshed; target unverified.'}])
        refused = self.receipts()[1]
        self.assertFalse(refused['ok'])
        self.assertEqual(refused['field'], 'diagnosis.source_evidence[0].sha256')
        self.assertEqual(refused['diagnosis_correction']['kind'], 'source_version')
        self.assertFalse(refused['diagnosis_correction']['reuse_visible_evidence'])
        self.assertEqual(refused['source_reference_candidates'], [])
        self.assertEqual(self.observations[1]['pending_recovery'], [])
        self.assertIn('read_file', self.request(provider, 2)[0])
        self.assertTrue(self.receipts()[2]['ok'])
        self.assertEqual(self.receipts()[2]['sha256'], digest(changed))
        self.assertEqual(self.transactions, 0)
        self.assertIsNone(report['workflow']['first_applied'])
        # The injected external disk change is a real net difference, not an
        # Agent transaction. Its source identity must not be hidden or reset.
        self.assertEqual(report['candidate']['modified_paths'], [PATH])
        self.assertEqual(self.fixture.file.read_bytes(), changed)

    def test_compressed_original_range_is_not_mislabeled_as_a_path_correction(self):
        source = b'/* observed filler */\n' * 600 + SOURCE
        self.fixture.file.write_bytes(source)
        data = judgment(next_action='fill_gap')
        data['source_evidence'] = [{'path': PATH, 'sha256': digest(source),
            'offset': 0, 'end_offset': len(source)}]
        losses=[]
        def missing_body(context):
            if not losses and PATH in context.sources:
                losses.append(runtime_fixture.evict_model_original(context,PATH,128,len(source)))
        report, provider, _ = self.run_native([{'action': 'read_file', 'path': PATH, 'limit': 65536},
            {'action': 'record_diagnosis', 'diagnosis': data},
            {'action': 'read_file', 'path': PATH, 'offset': 0, 'limit': 128},
            {'action': 'finish', 'message': 'Missing original range; target unverified.'}], byte_limit=6000,before_rebuild=missing_body)
        runtime_fixture.save_body_loss_evidence(self._testMethodName,provider,report,losses)
        self.assertEqual(len(losses),1)
        self.assertEqual(losses[0]['before']['observed_ranges'],[[0,len(source)]])
        self.assertEqual(losses[0]['after']['sha256'],digest(source))
        self.assertEqual(''.join(piece['content'] for piece in self.request(provider,1)[1]['sources'][PATH]['fragments']),source[:128].decode())
        self.assertEqual(self.request(provider,1)[1]['sources'][PATH]['model_visible_ranges'],[[0,128]])
        self.assertNotIn(source.decode(),json.dumps(provider.histories[1]))
        self.assertTrue(self.receipts()[2]['ok'])
        self.assertEqual(self.receipts()[2]['content'],source[:128].decode())
        self.assertEqual(report['progress'][2]['new_source_chars'],0)
        refused = self.receipts()[1]
        self.assertFalse(refused['ok'])
        self.assertEqual(refused['error_code'], 'source_reference_range_not_model_visible')
        self.assertEqual(refused['field'], 'diagnosis.source_evidence[0].offset')
        self.assertEqual(refused['diagnosis_correction']['kind'], 'source_range')
        self.assertFalse(refused['diagnosis_correction']['reuse_visible_evidence'])
        self.assertIn('read_file', self.request(provider, 2)[0])
        self.assertEqual(self.observations[1]['pending_recovery'], [])
        self.assertEqual(len(report['diagnosis']), 1)
        self.assertEqual(self.fixture.file.read_bytes(), source)
        self.assertEqual(self.transactions, 0)

    def test_prior_transaction_latch_survives_a_later_diagnosis_path_refusal(self):
        publish = SourceTools._publish

        def interrupted(tools, directory, entry, side):
            if side == 'after':
                raise OSError('Synthetic publication interruption')
            return publish(tools, directory, entry, side)

        with patch.object(SourceTools, '_publish', interrupted):
            report, provider, _ = self.run_native([{'action': 'read_file', 'path': PATH}, inline(),
                {'action': 'record_diagnosis', 'diagnosis': judgment(wrong_path=True)},
                {'action': 'record_diagnosis', 'diagnosis': judgment(next_action='finish')},
                {'action': 'finish', 'message': 'Transaction rejected; target unverified.'}])
        self.assertEqual(self.receipts()[1]['error_code'], 'edit_transaction_failed')
        self.assert_path_correction(self.receipts()[2])
        before, after = self.observations[1:3]
        self.assertEqual(before['pending_recovery'], [PATH])
        self.assertEqual(after['pending_recovery'], [PATH])
        self.assertEqual(before['edit_failures'], after['edit_failures'])
        latch = next(iter(after['edit_failures'].values()))['transaction_rejection']
        self.assertTrue(latch)
        self.assertEqual(self.observations[3]['pending_recovery'], [PATH])
        self.assertEqual(report['workflow']['pending_recovery'], [PATH])
        self.assertEqual(next(iter(report['workflow']['edit_failures'].values()))['transaction_rejection'], latch)
        self.assertIn('read_file', self.request(provider, 3)[0])
        self.assertEqual(self.transactions, 1)
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
        journals = list((self.fixture.output / 'source-state').rglob('journal.json'))
        self.assertEqual(len(journals), 1)
        self.assertEqual(json.loads(journals[0].read_text())['status'], 'rolled_back')

    def test_stale_edit_hash_recovery_survives_a_later_path_correction(self):
        stale = inline()
        stale['edits'][0]['expected_sha256'] = '0' * 64
        report, provider, _ = self.run_native([{'action': 'read_file', 'path': PATH}, stale,
            {'action': 'record_diagnosis', 'diagnosis': judgment(wrong_path=True)},
            {'action': 'read_file', 'path': PATH},
            {'action': 'finish', 'message': 'Source recovery retained; target unverified.'}])
        self.assertEqual(self.receipts()[1]['error_code'], 'stale_source')
        self.assert_path_correction(self.receipts()[2])
        before, after = self.observations[1:3]
        self.assertEqual(before['pending_recovery'], [PATH])
        self.assertEqual(after['pending_recovery'], [PATH])
        self.assertEqual(before['edit_failures'], after['edit_failures'])
        self.assertIn('read_file', self.request(provider, 3)[0])
        self.assertTrue(self.receipts()[3]['ok'])
        self.assertEqual(self.transactions, 0)
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)
        self.assertEqual(report['candidate']['modified_paths'], [])

    def test_last_request_preserves_unresolved_correction_and_is_finish_only(self):
        report, provider, _ = self.run_native([{'action': 'read_file', 'path': PATH},
            {'action': 'record_diagnosis', 'diagnosis': judgment(wrong_path=True)},
            {'action': 'finish', 'message': 'Unresolved source citation; target unverified.'}], max_attempts=3)
        self.assert_path_correction(self.receipts()[1])
        tools, facts = self.request(provider, 2)
        self.assertEqual(tools, ['finish'])
        self.assertEqual(facts['budget']['allowed_tools'], ['finish'])
        self.assertEqual(facts['repair_workflow']['expected_next_actions'], ['finish'])
        self.assertEqual(facts['repair_workflow']['diagnosis_correction']['field'],
            'diagnosis.source_evidence[2].path')
        self.assertTrue(facts['repair_workflow']['diagnosis_correction']['deferred_until_resumed'])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(self.transactions, 0)
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)

    def test_rejected_source_citation_keeps_its_already_visible_numbered_log_original(self):
        log = ['observed comparison ' + 'q' * 300 for _ in range(96)]
        log[0] = 'module/selection.c:1: error: unsupported declaration value'
        log[59] = 'current comparison: the declared interface selection is one'
        (self.fixture.root / 'input/initial-build.log').write_text('\n'.join(log) + '\n', encoding='utf-8')
        wrong = judgment(wrong_path=True)
        wrong['log_lines'] = [1, 60]
        correct = judgment(next_action='finish')
        correct['log_lines'] = [1, 60]
        report, provider, _ = self.run_native([
            [{'action': 'read_file', 'path': PATH}, {'action': 'read_log_window', 'start': 40, 'count': 30}],
            {'action': 'record_diagnosis', 'diagnosis': wrong},
            {'action': 'record_diagnosis', 'diagnosis': correct},
            {'action': 'finish', 'message': 'Corrected observed citations; target unverified.'}],
            byte_limit=lambda context: 30000 if len(context.groups) < 2 else 6000)
        self.assert_path_correction(self.receipts()[2])
        correction = self.receipts()[2]['diagnosis_correction']
        self.assertEqual(correction.get('required_log_lines'), [1, 60])
        self.assertEqual(correction.get('omitted_required_log_lines'), 0)
        tools, facts = self.request(provider, 2)
        self.assertEqual(tools, SCOPE)
        original_logs = ''.join(x['text'] for x in facts['initial']['log_windows'])
        self.assertIn('60: current comparison: the declared interface selection is one', original_logs)
        self.assertTrue(self.receipts()[3]['ok'])
        self.assertTrue(self.receipts()[4]['finished'])
        self.assertEqual(report['diagnosis'][-1]['log_lines'], [1, 60])
        self.assertEqual(self.transactions, 0)
        self.assertEqual(self.fixture.file.read_bytes(), SOURCE)

    def test_more_than_one_hundred_visible_log_references_never_claim_complete_correction(self):
        text = ''.join(f'{number}: observed comparison\n' for number in range(1, 111))
        context = ContextManager({'log_windows': [{'line_start': 1, 'text': text}]}, 'offline-log', {}, {})
        context._source(PATH, HASH, 0, SOURCE.decode(), len(SOURCE))
        context.sync({PATH: HASH})
        context.visible = {PATH: [{'offset': 0, 'end_offset': len(SOURCE), 'content': SOURCE.decode()}]}
        context.visible_log_lines = set(range(1, 111))
        data = judgment(wrong_path=True)
        data['log_lines'] = list(range(1, 101))
        data['supporting_evidence'] = [f'Log line {number}: UNTRUSTED_CITATION' for number in range(101, 111)]
        with self.assertRaises(AgentError) as raised:
            context.require_visible_diagnosis(data)
        correction = raised.exception.refusal['diagnosis_correction']
        self.assertEqual(correction['required_log_lines'], list(range(1, 101)))
        self.assertEqual(correction['omitted_required_log_lines'], 10)
        self.assertFalse(correction['reuse_visible_evidence'])
        self.assertNotIn('UNTRUSTED_CITATION', json.dumps(raised.exception.refusal))
        self.assertEqual(context.diagnosis, {})
        self.assertEqual(context.workflow, {})


if __name__ == '__main__':
    unittest.main()
